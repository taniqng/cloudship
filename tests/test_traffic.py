"""Application inventory and request monitoring, without live cloud resources."""
import http.client
import importlib.util
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import cloud
from controller import Controller
import model as m
import runner
import traffic
import workflow


class Membership(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = Path(self.tmp.name)/"demo.db"
        self.ctrl = Controller(self.db)
        self.addCleanup(self.ctrl.db.close)
        self.app = self.ctrl.view()["apps"][0]
        self.spare = self.ctrl.view()["hosts"][-1]["id"]

    def add_host(self, name, address, ns="trade", env="test"):
        return self.ctrl.request(dict(action="host",rev=self.ctrl.read()["rev"],ns=ns,
                                      name=name,address=address,env=env))["id"]

    def change(self, ids, env="prod", remove=False, **extra):
        data = dict(action="removeAppServers" if remove else "addAppServers",rev=self.ctrl.read()["rev"],
                    ns="trade",app=self.app["id"],env=env,hosts=ids)
        return self.ctrl.request(dict(data,**extra))

    def test_migration_multi_add_remove_persist(self):
        self.assertEqual([len(self.app["servers"][e]) for e in ("prod","test")],[3,2])
        extra = self.add_host("extra","10.1.1.2",env="prod")
        before = self.ctrl.read()
        self.change([self.spare, extra])
        actual = self.ctrl.view()
        self.assertEqual(actual["apps"][0]["servers"]["prod"][-2:], [self.spare,extra])
        self.assertNotIn(extra,actual["apps"][1]["servers"]["prod"])
        for k in ("jobs","instances","hosts"):
            self.assertEqual(self.ctrl.read()[k],before[k])
        with self.assertRaisesRegex(ValueError,"数据已变化"):
            self.change([extra],remove=True,rev=before["rev"])
        with self.assertRaisesRegex(ValueError,"已有关联"):
            self.change([extra],env="test")
        with self.assertRaisesRegex(ValueError,"部署实例"):
            self.change(self.app["servers"]["prod"][:1],remove=True)
        self.change([extra],remove=True)
        self.change([extra],"test")
        self.ctrl.db.close()
        reopened = Controller(self.db)
        self.addCleanup(reopened.db.close)
        servers = reopened.view()["apps"][0]["servers"]
        self.assertIn(self.spare,servers["prod"])
        self.assertIn(extra,servers["test"])
        self.assertNotIn(extra,servers["prod"])

    def test_atomicity_and_namespace(self):
        foreign = self.add_host("foreign","10.1.1.2","ops")
        before = self.ctrl.read()
        for ids in ([],[self.spare,foreign],[self.spare,self.spare],[self.spare,"unknown"],None):
            with self.assertRaises(ValueError):
                self.change(ids)
        with self.assertRaises(ValueError):
            self.change([self.spare],ns="ops")
        self.assertEqual(before,self.ctrl.read())

    def test_move_only_changes_this_app_and_never_moves_instances(self):
        self.change([self.spare])
        before = self.ctrl.read()
        with self.assertRaisesRegex(ValueError, "部署实例"):
            self.change([self.spare,self.app["servers"]["prod"][0]], action="moveAppServers")
        self.assertEqual(self.ctrl.read(),before)
        self.change([self.spare], action="moveAppServers")
        after = self.ctrl.read()
        self.assertEqual(after["hosts"], before["hosts"])
        self.assertEqual(after["apps"][1:],before["apps"][1:])
        self.assertEqual(after["jobs"],before["jobs"])
        self.assertEqual(after["apps"][0]["servers"],dict(test=self.app["servers"]["test"]+[self.spare],
                                                          prod=self.app["servers"]["prod"]))
        with self.assertRaisesRegex(ValueError, "对应环境"):
            m.target(after,after["apps"][0],"prod",self.spare,"deploy","1.2")

    def test_host_without_environment_and_legacy_instances(self):
        state = self.ctrl.read()
        for i in state["instances"]:
            i.pop("env", None)
        self.assertEqual(m.app_servers(state,state["apps"][0]), self.app["servers"])
        data = dict(ns="trade", name="shared", address="10.2.3.4")
        inv = {"hosts":{"shared":dict(namespace="trade",address=data["address"])}}
        hid = m.register(state, "host", data, inv)
        self.assertTrue(cloud.eligible(m.one(state["hosts"],hid)))
        for env,app in zip(("test","prod"),state["apps"]):
            m.change_servers(state,app,env,[hid],True)
            m.target(state,app,env,hid,"buildDeploy" if env=="test" else "deploy","1.2")

    def test_local_monitor_includes_app_plans_with_the_instance_environment(self):
        with self.ctrl.write() as state:
            hid = self.app["servers"]["test"][0]
            host = m.one(state["hosts"],hid)
            host.update(env="prod",monitorOnly=True)
            for a in state["apps"]:
                a["configs"]["prod"] = a["configs"]["prod"][:1]
        with patch.object(self.ctrl, "demo", False), patch.object(self.ctrl, "inventory", {"controllerHost":hid}), \
                patch("runner.monitor", return_value=dict(cpu=1,memory=1,reports={})) as monitor:
            self.ctrl.refresh_host(host)
            self.assertIn(self.app["key"], [p["app"] for p in monitor.call_args.args[0]])

    def test_deployment_requires_membership_and_connectivity(self):
        extra = self.add_host("extra","10.1.1.2")
        targets = self.app["servers"]["test"]+[extra]
        state = self.ctrl.read()
        with self.assertRaisesRegex(ValueError,"添加到本应用"):
            workflow.test_hosts(state,state["apps"][0],targets)
        with self.assertRaisesRegex(ValueError,"添加到应用"):
            m.prepare(state,dict(ns="trade",app=self.app["id"],env="prod",action="deploy",
                                 version="1.2",hosts=[self.spare]),None)
        self.change([extra],"test")
        state = self.ctrl.read()
        workflow.test_hosts(state,state["apps"][0],targets)
        with self.ctrl.write() as state:
            m.one(state["hosts"],extra)["monitorOnly"] = True
        workflow.test_hosts(state,state["apps"][0],targets)
        m.one(state["hosts"],extra)["missing"] = True
        with self.assertRaisesRegex(ValueError,"不可部署"):
            workflow.test_hosts(state,state["apps"][0],targets)
        with self.ctrl.write() as state:
            state["jobs"].append(dict(app=self.app["id"],status="running",targets=[dict(host=extra)]))
        with self.assertRaisesRegex(ValueError,"进行中"):
            self.change([extra],"test",True)

    def test_public_address_is_distinct_from_ssh(self):
        account = dict(id="a",name="dev",ns="trade",profile="p",provider="aliyun",regions=["east"])
        item = dict(InstanceId="i-test",Status="Running",Cpu=4,Memory=8192,
                    PrivateIpAddresses=["10.1.0.8"],EipAddress={"IpAddress":"1.1.1.1"})
        with patch.object(cloud,"authorize"), patch.object(cloud,"query",return_value={"Instances":{"Instance":[item]}}):
            found = cloud.discover(account,{})
        with self.ctrl.write() as state:
            cloud.merge(state,account,found)
        hosts = self.ctrl.view()["hosts"]
        self.assertEqual(hosts[0]["publicAddress"],"")
        self.assertEqual([hosts[-1][k] for k in ("address","publicAddress","cloudCores","cloudRamGB")],
                         ["10.1.0.8","1.1.1.1",4,8])
        self.assertEqual(cloud.capacity(dict(CPU=8,Memory=32),"tencent"),dict(cloudCores=8,cloudRamGB=32))

    def test_refresh_keeps_counter_history_private_and_expires(self):
        state = self.ctrl.read()
        host = state["hosts"][0]
        inst = m.instance(state,self.app["id"],host["id"])
        for seconds,count in ((-60,300),(0,480)):
            report = dict(health="up",metrics=f"http_requests_total {count}")
            result = dict(cpu=50,memory=10,reports={"order-api":report})
            with patch("controller.remote.invoke",return_value=result),patch("controller.now",return_value=int(time.time())+seconds):
                self.ctrl.refresh_host(host)
        view = m.instance(self.ctrl.view(),self.app["id"],host["id"])
        self.assertNotIn("_series",view["stats"])
        self.assertEqual(view["stats"]["windows"]["1m"]["count"],180)
        with self.ctrl.write() as state:
            m.instance(state,inst["app"],host["id"])["checked"]=0
        self.assertEqual(m.instance(self.ctrl.view(),inst["app"],host["id"])["stats"],{})


class Traffic(unittest.TestCase):
    def example(self):
        path = Path(__file__).resolve().parents[1]/"examples/health-app/app.py"
        spec = importlib.util.spec_from_file_location("example_app",path)
        app = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(app)
        return app

    def test_end_to_end_prometheus_on_loopback(self):
        app = self.example()
        app.Handler.log_message = lambda *a: None
        server = app.HTTPServer(("127.0.0.1",0),app.Handler)
        self.addCleanup(server.server_close)
        thread = threading.Thread(target=server.serve_forever,daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        port = server.server_port
        plan = dict(port=port,path="/health",version="1.0.2",config="C1",digest="d"*64)
        with patch.dict(os.environ,CS_VERSION="1.0.2",CS_CONFIG="C1",CS_DIGEST="d"*64):
            conn = http.client.HTTPConnection("127.0.0.1",port,timeout=3)
            conn.request("GET","/?customer=private")
            self.assertEqual(conn.getresponse().status,200)
            conn.close()
            app.requests.record(time.monotonic(),1.25,"orders.list")
            report = runner.monitor_app(plan)
            self.assertEqual(report["health"],"up")
            self.assertNotIn("private",report["metrics"])
            data = traffic.collect(report,{},1000)
            for key in ("1m","5m","15m"):
                r = data["windows"][key]
                self.assertEqual((r["count"],r["slow"],r["maxMs"]),(2,1,1250))
                self.assertEqual(r["top"],[dict(method="GET",op="orders.list",ms=1250)])
            self.assertNotIn("metrics",runner.monitor_app(dict(plan,version="1.0.3")))
            with patch.object(app.requests,"exposition",return_value=b'http_requests_total{path="/private"} 10\nhttp_requests_total{path="/other"} 15\ncloudship_http_requests{window="5m",user="secret"} 50\n'):
                self.assertEqual(runner.monitor_app(plan)["metrics"],"http_requests_total 25.0")
            with patch.object(app.requests,"exposition",return_value=b"x"*524289):
                self.assertEqual(runner.monitor_app(plan)["health"],"up")
                self.assertEqual(runner.request_metrics(port),"")

    def test_expiration_and_slowest(self):
        stats = self.example().Requests()
        for n in range(6):
            stats.record(650,n+1,"api"+str(n))
        stats.record(951,0.004,"quick")
        stats.record(99,20,"old")
        report = dict(health="up",metrics=stats.exposition(1011).decode())
        windows = traffic.collect(report,{},1)["windows"]
        self.assertEqual(windows["1m"]["count"],0)
        self.assertEqual(windows["5m"]["minMs"],4)
        self.assertEqual(windows["15m"]["maxMs"],6000)
        self.assertEqual([e["op"] for e in windows["15m"]["top"]],["api5","api4","api3","api2","api1"])

    def test_counter_reset_gap_and_interpolation(self):
        name = "http_server_requests_seconds"
        def derive(t,count,seconds,previous,started=1):
            return traffic.derive({name+"_count":count,name+"_sum":seconds,
                                   "process_start_time_seconds":started},previous,t)
        first, history = derive(100,10,2,{})
        self.assertFalse(first)
        windows, history = derive(175,110,3,history)
        self.assertEqual(windows["1m"],dict(count=80,totalMs=800,source="counter"))
        for args in [(200,1,1,history),(300,200,6,history),(210,210,7,history,2)]:
            self.assertFalse(derive(*args)[0])

    def test_invalid_metrics_are_optional(self):
        for body in ("bad sample",'cloudship_http_requests{window="1m"} -1',
                     'cloudship_http_requests{window="5m"} 1\ncloudship_http_slow_requests{window="5m"} 3',
                     'cloudship_http_requests{window="1m"} 5\ncloudship_http_requests{window="1m"} 5'):
            self.assertEqual(traffic.collect(dict(health="up",stats={"uptime":70},metrics=body),{},5),{"uptime":70})

