import copy
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
import zipfile

import builder
import cloud
from controller import Controller
import demo
import model as m
import package_release as pkg
import remote
import runner


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        self.ctrl = Controller(":memory:")
        self.addCleanup(self.ctrl.db.close)
        s = self.ctrl.read()
        self.a = s["apps"][0]
        self.prod = [h["id"] for h in s["hosts"][:3]]
        self.test = [h["id"] for h in s["hosts"][3:5]]

    def run_action(self, action, env="test", hosts=None, **kwargs):
        data = dict(app=self.a["id"], ns="trade", action=action, env=env, hosts=hosts or [], **kwargs)
        with self.ctrl.write() as s:
            out = m.prepare(s, data, None)
        if out.get("job"):
            with patch("controller.time.sleep"):
                self.ctrl.execute(out["job"])
        return self.ctrl.read()

    def new_application(self):
        with self.ctrl.write() as s:
            aid = m.register(s,"app",dict(ns="trade",key="fresh",name="Fresh",port=8091,
                path="/health",**self.a["src"]),None)
            for env, hosts in (("test",self.test),("prod",self.prod)):
                m.change_servers(s,m.one(s["apps"],aid),env,hosts,True)
        self.a = m.one(self.ctrl.read()["apps"], aid)

    def current_app(self):
        return m.one(self.ctrl.view()["apps"],self.a["id"])

    def test_build_promote_rollback(self):
        s = self.run_action("buildDeploy", hosts=self.test)
        a = s["apps"][0]
        self.assertEqual(a["latest"], "1.2.4")
        self.assertTrue(m.one(a["versions"], "1.2.3", "v")["expired"])
        s = self.run_action("promote", "prod", self.prod, version="1.2.4")
        major, candidate = s["apps"][0]["versions"][:2]
        self.assertEqual((major["v"], major["digest"]), ("1.3", candidate["digest"]))
        self.assertNotIn("retainUntil", major)
        self.assertEqual(self.current_app()["next"]["test"],"1.3.1")
        s = self.run_action("buildDeploy",hosts=self.test)
        self.assertEqual(s["apps"][0]["latest"],"1.3.1")
        with self.assertRaises(ValueError):
            self.run_action("promote","prod",self.prod,version="1.2.4")
        s = self.run_action("rollback","prod",self.prod[:1])
        self.assertEqual([m.instance(s, self.a["id"], h)["v"] for h in self.prod],
                         ["1.2", "1.3", "1.3"])
        self.assertEqual(self.current_app()["cursor"],"1.3")

    def test_default_numbering_and_milestone(self):
        self.new_application()
        self.assertEqual(self.current_app()["cursor"],"1.0")
        for v in ("1.0.1","1.0.2","1.0.3"):
            self.run_action("buildDeploy",hosts=self.test)
            self.assertEqual(self.current_app()["latest"],v)
            self.assertEqual(self.current_app()["artifacts"],[])
        for n in range(1,4):
            self.run_action("promote","prod",self.prod)
            a = self.current_app()
            self.assertEqual(a["cursor"],f"1.{n}")
            self.assertEqual(a["artifacts"][0]["digest"],m.version(a,a["latest"])["digest"])
            self.run_action("buildDeploy",hosts=self.test)
            self.assertEqual(self.current_app()["latest"], f"1.{n}.1")
        self.run_action("promote","prod",self.prod,milestone=True)
        self.assertEqual(self.current_app()["cursor"],"2.0")
        self.run_action("buildDeploy",hosts=self.test)
        a=self.current_app()
        self.assertEqual(a["latest"],"2.0.1")
        self.assertEqual([b["v"] for b in a["artifacts"]],["2.0","1.3","1.2","1.1"])
        self.assertTrue(a["artifacts"][0]["milestone"])
        self.assertEqual(a["next"],dict(test="2.0.2",normal="2.1",milestone="3.0"))
        self.assertEqual(self.ctrl.view()["apps"][0]["cursor"],"1.2")

    def test_direct_release_then_start_testing(self):
        self.new_application()
        a=self.current_app()
        self.assertTrue(a["directRelease"])
        s=self.run_action("buildProd","prod",self.prod)
        a=self.current_app()
        self.assertIsNone(a["latest"])
        self.assertEqual((a["cursor"],a["next"]["test"]),("1.1","1.1.1"))
        self.assertEqual(a["artifacts"][0]["v"],"1.1")
        self.assertTrue(a["artifacts"][0]["direct"])
        self.assertEqual(set(s["jobs"][0]["steps"].values()),{"success"})
        self.run_action("buildProd","prod",self.prod,milestone=True)
        self.assertEqual(self.current_app()["cursor"],"2.0")
        self.run_action("buildDeploy",hosts=self.test)
        self.assertEqual(self.current_app()["latest"],"2.0.1")
        self.assertFalse(self.current_app()["directRelease"])
        with self.assertRaises(ValueError):
            self.run_action("buildProd","prod",self.prod)

    def test_reject_manual_overrides_and_invalid_milestone(self):
        for args in [dict(release="9.9"),dict(base="1.1"),dict(milestone="false"),dict(milestone=1)]:
            with self.assertRaises(ValueError):
                self.run_action("promote","prod",self.prod,**args)
        with self.assertRaises(ValueError):
            self.run_action("build",base="V1.2")
        with self.assertRaises(ValueError):
            self.run_action("buildDeploy",hosts=self.test,milestone=True)

    def test_legacy_numbers_upgrade_and_restart(self):
        with self.ctrl.write() as s:
            a=s["apps"][0]
            a.pop("cursor")
            a.pop("artifacts")
            for b in a["versions"]:
                b["v"]="V"+b["v"]
                if "source" in b:
                    b["source"]="V"+b["source"]
            a["latest"]="V1.2.3"
            a["live"]="V1.2"
            for i in s["instances"]:
                if i["app"]==a["id"]:
                    i["observed"]=i["v"]="V"+i["v"]
                    if i.get("previous"):
                        i["previous"]["v"]="V"+i["previous"]["v"]
            for j in s["jobs"]:
                if j["app"]==a["id"]:
                    j["version"]="V"+j["version"]
                    for t in j["targets"]:
                        t["v"]="V"+t["v"]
        with tempfile.TemporaryDirectory() as tmp:
            db=Path(tmp)/"test.db"
            c=Controller(db)
            c.save(self.ctrl.read())
            c.db.close()
            c=Controller(db)
            a=c.view()["apps"][0]
            self.assertEqual(a["cursor"],"1.2")
            self.assertEqual([b["v"] for b in a["artifacts"]],["V1.2","V1.1"])
            self.assertEqual(a["next"]["test"],"1.2.4")
            self.assertEqual(a["next"]["normal"],"1.3")
            c.db.close()

    def test_different_config_recovery(self):
        self.run_action("config","prod", values={"LOG_LEVEL":"WARN"})
        self.run_action("restart","prod",self.prod)
        s = self.run_action("rollback","prod",self.prod)
        self.assertEqual(m.instance(s, self.a["id"], self.prod[0])["c"], "C2")
        self.assertEqual(s["apps"][0]["configs"]["prod"][-1]["c"], "C3")
        self.assertEqual(len(s["apps"][0]["configs"]["test"]), 2)
        with self.assertRaises(ValueError):
            self.run_action("config",values={"API_TOKEN":"secret"})

    def test_partial_test_rollout_cannot_promote(self):
        self.run_action("buildDeploy", hosts=self.test[:1])
        with self.assertRaises(ValueError):
            self.run_action("promote","prod",self.prod,version="1.2.4")
        self.assertFalse(any(b["v"]=="1.3" for b in self.ctrl.read()["apps"][0]["versions"]))

    def test_stale_health_and_invalid_targets(self):
        with self.ctrl.write() as s:
            m.instance(s,self.a["id"],self.test[0])["checked"]=0
        self.assertEqual(m.instance(self.ctrl.view(),self.a["id"],self.test[0])["health"],"unknown")
        with self.assertRaises(ValueError):
            self.run_action("promote","prod",self.prod,version="1.2.3")
        with self.assertRaises(ValueError):
            self.run_action("deploy","test",self.prod,version="1.2.3")
        with self.assertRaises(ValueError):
            self.run_action("deploy","prod",self.prod,version="1.2.3")
        with self.assertRaises(ValueError):
            self.ctrl.request(dict(rev=-1,action="host"))
        with self.assertRaises(ValueError):
            m.prepare(self.ctrl.read(),dict(ns="ops",action="build",app=self.a["id"],base="1.10"),None)

    def test_failure_stops_batch(self):
        self.ctrl.demo=False
        self.ctrl.gc=lambda:None
        with patch("remote.invoke", return_value=dict(ok=False, recovery="restored", error="readiness")):
            s=self.run_action("deploy","prod",self.prod,version="1.1")
        self.assertEqual([t["status"] for t in s["jobs"][0]["targets"]],["failed","skipped","skipped"])
        self.assertEqual(m.instance(s,self.a["id"],self.prod[0])["v"],"1.2")

    def test_build_failure_keeps_candidate(self):
        self.ctrl.demo=False
        self.ctrl.gc=lambda:None
        with patch("remote.build", side_effect=ValueError("maven-verify")):
            s=self.run_action("buildDeploy", hosts=self.test)
        self.assertEqual(s["apps"][0]["latest"],"1.2.3")
        self.assertEqual(s["jobs"][0]["status"],"failed")

    def test_busy_and_interrupted(self):
        with self.ctrl.write() as s:
            data=dict(ns="trade",action="build",app=self.a["id"])
            m.prepare(s,data,None)
            with self.assertRaises(ValueError):
                m.prepare(s,data,None)
        with tempfile.TemporaryDirectory() as tmp:
            db=Path(tmp)/"test.db"
            c=Controller(db)
            c.save(self.ctrl.read())
            c.db.close()
            c=Controller(db)
            self.assertEqual(c.read()["jobs"][0]["status"],"unknown")
            c.db.close()

    def test_retention_only_deletes_unprotected_content(self):
        s=self.ctrl.read()
        b=s["apps"][0]["versions"][-1]
        for i in s["instances"]:
            i["previous"]=None
        with tempfile.TemporaryDirectory() as tmp:
            store=Path(tmp)
            protected=store/b["ref"]
            unreferenced=store/("0"*64+".jar")
            protected.touch()
            unreferenced.touch()
            b["retainUntil"] = 1
            pkg.collect(s,store)
            self.assertTrue(protected.exists())
            self.assertTrue(unreferenced.exists())  # unknown files must survive a catalog restore
            for n in range(3,8):
                s["apps"][0]["versions"].insert(0, dict(b,v=f"1.{n}",source=f"1.{n}.1",ref=str(n)*64+".jar"))
            pkg.collect(s,store)
            self.assertFalse(protected.exists())
            self.assertTrue(unreferenced.exists())

    def test_keep_five_and_restore_matching_configuration(self):
        for n in range(3,14):
            self.run_action("config","prod",values={"N":str(n)})
            self.run_action("buildDeploy",hosts=self.test)
            self.run_action("promote","prod",self.prod)
        a=self.current_app()
        self.assertEqual(a["window"],[f"1.{n}" for n in range(13,7,-1)])
        self.assertEqual(len([v for v in a["versions"] if pkg.production(v)]),6)
        self.assertEqual([v["v"] for v in a["artifacts"]],[f"1.{n}" for n in range(13,3,-1)])
        self.assertEqual(a["next"]["normal"],"1.14")
        inst=m.instance(self.ctrl.view(),a["id"],self.prod[0])
        self.assertEqual(len(inst["rollbacks"]),5)
        with self.assertRaises(ValueError):
            self.run_action("rollback","prod",self.prod,version="1.7")
        with self.assertRaises(ValueError):
            self.run_action("deploy","prod",self.prod,version="1.7")
        s=self.run_action("rollback","prod",self.prod,version="1.8")
        for h in self.prod:
            i=m.instance(s,a["id"],h)
            self.assertEqual((i["v"],i["c"]),("1.8","C8"))
        self.run_action("deploy","prod",self.prod,version="1.9")
        self.assertEqual(a["artifacts"],self.current_app()["artifacts"])
        self.run_action("buildDeploy",hosts=self.test)
        self.assertEqual(self.current_app()["latest"],"1.13.1")

    def test_only_verified_prod_counts_and_successful_retry(self):
        self.ctrl.demo=False
        with patch("controller.STORE",None), patch("remote.invoke",return_value=dict(ok=False,recovery="restored")):
            self.run_action("promote","prod",self.prod)
        self.ctrl.demo=True
        a=self.current_app()
        self.assertEqual(a["cursor"],"1.2")
        self.assertEqual(len(a["artifacts"]),2)
        self.assertEqual(a["pending"],[])
        self.run_action("promote","prod",self.prod)
        self.assertEqual(self.current_app()["cursor"],"1.3")
        self.assertEqual(len(self.current_app()["artifacts"]),3)

    def test_unknown_first_host_freezes_number_until_retried(self):
        self.ctrl.demo=False
        with patch("controller.STORE",None), patch("remote.invoke",return_value=dict(ok=False)):
            self.run_action("promote","prod",self.prod,milestone=True)
        self.ctrl.demo=True
        a=self.current_app()
        self.assertEqual(a["cursor"],"1.2")
        self.assertEqual(len(a["artifacts"]),2)
        self.assertEqual(a["pending"],["2.0"])
        with self.assertRaises(ValueError):
            self.run_action("promote","prod",self.prod)
        self.run_action("deploy","prod",self.prod,version="2.0")
        self.assertEqual(self.current_app()["cursor"],"2.0")
        self.assertEqual(len(self.current_app()["artifacts"]),3)

    def test_partial_rollout_commits_once_and_resumes_same_artifact(self):
        def invoke(inv, host, task, progress):
            if host["id"] == self.prod[1]:
                return dict(ok=False, recovery="restored")
            plan = task["plan"]
            return dict(ok=True, report=demo.report(plan["version"],plan["config"],plan))
        with patch.object(self.ctrl,"demo",False), patch("controller.STORE",None), \
                patch("remote.invoke",side_effect=invoke):
            s=self.run_action("promote","prod",self.prod,milestone=True)
        a=self.current_app()
        self.assertEqual([t["status"] for t in s["jobs"][0]["targets"]],["success","failed","skipped"])
        self.assertEqual(a["cursor"],"2.0")
        self.assertEqual(a["artifacts"][0]["v"],"2.0")
        self.assertEqual(a["next"]["test"],"2.0.1")
        self.run_action("deploy","prod",self.prod[1:],version="2.0")
        self.assertEqual(self.current_app()["artifacts"],a["artifacts"])
        with self.assertRaises(ValueError):
            self.run_action("promote","prod",self.prod)

    def test_direct_build_failure_does_not_publish_or_advance(self):
        self.new_application()
        with patch.object(self.ctrl,"demo",False), patch("controller.STORE",None), \
                patch("remote.build",side_effect=ValueError("build failed")), patch("remote.invoke") as send:
            self.run_action("buildProd","prod",self.prod,milestone=True)
            send.assert_not_called()
        a=self.current_app()
        self.assertEqual((a["cursor"],a["artifacts"],a["pending"]),("1.0",[],[]))
        self.assertEqual(a["next"]["normal"],"1.1")

    def test_serial_verification_and_progress(self):
        calls=[]
        def invoke(inv,h,task,progress):
            calls.append(h["id"])
            job=self.ctrl.read()["jobs"][0]
            index=len(calls)-1
            self.assertTrue(all(t["status"]=="success" for t in job["targets"][:index]))
            self.assertTrue(all(t["status"]=="queued" for t in job["targets"][index+1:]))
            self.assertEqual(job["targets"][index]["steps"]["upload"],"running")
            for step in ["deploy","start","verify"]:
                progress(step)
            p=task["plan"]
            report=demo.report(p["version"],p["config"],p)
            if index==1:
                report["observed"]="V9.9"
            return dict(ok=True,report=report)
        self.ctrl.demo=False
        self.ctrl.gc=lambda:None
        with patch("remote.invoke",side_effect=invoke):
            s=self.run_action("deploy","prod",self.prod,version="1.1")
        self.assertEqual(calls,self.prod[:2])
        targets=s["jobs"][0]["targets"]
        self.assertEqual([t["status"] for t in targets],["success","unknown","skipped"])
        self.assertEqual(targets[1]["steps"]["verify"],"unknown")
        self.assertEqual(set(targets[2]["steps"].values()),{"skipped"})

    def test_in_use_and_shared_artifacts_survive_window(self):
        s=self.ctrl.read()
        app=s["apps"][0]
        inst=m.instance(s,app["id"],self.prod[0])
        for n in range(3,11):
            app["versions"].insert(0,dict(m.simulate(app["src"],str(n)),v=f"1.{n}",source=f"1.{n}.1"))
        app["live"]="1.10"
        release=m.version(app,"1.1")
        other=s["apps"][1]["versions"][0]
        other["ref"]=release["ref"]
        s["jobs"].insert(0,dict(action="deploy",app=app["id"],env="prod",status="unknown",
                                  targets=[dict(status="unknown",v="1.3",host=self.prod[0])]))
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/release["ref"]
            path.touch()
            pkg.collect(s,Path(d))
            self.assertTrue(path.exists())
            self.assertEqual(inst["v"],m.version(app,"1.2")["v"])
            self.assertEqual(m.version(app,"1.3")["v"],"1.3")
            with self.assertRaises(ValueError):
                m.target(s,app,"prod",self.prod[0],"deploy","1.3")
            self.assertFalse(inst["previous"])


class CloudTests(unittest.TestCase):
    def setUp(self):
        self.s=m.fresh(True)
        self.s["namespaces"]=[dict(id="trade"),dict(id="other")]
        self.account=dict(id="a123",name="Example",provider="aliyun",ns="trade",
                          profile="selected",regions=["cn-hangzhou"])
        self.s["accounts"]=[self.account]
        self.inv={"cloud":{"aliyun":{"selected":"trade"},"tencent":{"selected":"trade"}}}

    def test_aliyun_paging_and_repeat_import(self):
        rows=[dict(InstanceId="i-01",InstanceName="A",Status="Running",
                   VpcAttributes=dict(PrivateIpAddress=dict(IpAddress=["10.0.1.2"])))]
        with patch("cloud.query",side_effect=[dict(Instances=dict(Instance=rows),NextToken="tok"),
                                              dict(Instances=dict(Instance=[]))]) as q:
            items=cloud.discover(self.account,self.inv)
            self.assertIn("tok",q.call_args.args[0])
        cloud.merge(self.s,self.account,items)
        cloud.merge(self.s,self.account,items)
        self.assertEqual(len(self.s["hosts"]),1)
        h=self.s["hosts"][0]
        self.assertFalse(cloud.eligible(h))
        cloud.register(self.s,dict(ns="trade",action="claim",id=h["id"],name="web",env="test"),None)
        self.assertTrue(cloud.eligible(h))
        cloud.merge(self.s,self.account,{("cn-hangzhou","i-01"):("A","10.1.0.5","Running")})
        self.assertFalse(cloud.eligible(h))
        self.assertEqual(h["address"],"10.0.1.2")
        cloud.merge(self.s,self.account,{})
        self.assertTrue(h["missing"])

    def test_tencent_paging(self):
        self.account["provider"]="tencent"
        page=lambda n:dict(TotalCount=2,InstanceSet=[dict(InstanceId="ins-"+n,InstanceState="RUNNING",
                                                         PrivateIpAddresses=["10.1.1."+n])])
        with patch("cloud.query",side_effect=[page("1"),{"Response":page("2")}]) as q:
            self.assertEqual(len(cloud.discover(self.account,self.inv)),2)
            args=q.call_args.args[0]
            self.assertEqual(args[args.index("--Offset")+1],"1")

    def test_domain_scope(self):
        payload=dict(action="domain",ns="other",name="api.example.com",aliyun="a123")
        with self.assertRaises(ValueError):
            cloud.register(self.s,payload,None)
        cloud.register(self.s,dict(payload,ns="trade"),None)
        self.assertEqual(self.s["domains"][0]["accounts"],{"aliyun":"a123"})


class RunnerTests(unittest.TestCase):
    def test_progress_protocol_and_local_retention(self):
        script="""import json
for step in ['deploy','start','verify']:
    print(json.dumps(dict(step=step)),flush=True)
print(json.dumps(dict(ok=True)),flush=True)
"""
        updates=[]
        result=remote.deploy_stream([sys.executable,"-c",script],subprocess.DEVNULL,updates.append)
        self.assertTrue(result["ok"])
        self.assertEqual(updates,["deploy","start","verify"])
        with tempfile.TemporaryDirectory() as tmp:
            base=Path(tmp)
            for n in range(9):
                folder=base/"releases"/f"tmp{n}"
                folder.mkdir(parents=True)
                plan=dict(app="sample",namespace="one",env="prod",version=f"1.{n}")
                (folder/"plan.json").write_text(json.dumps(plan))
                os.utime(folder,(100+n,100+n))
            runner.prune_releases(base,folder,plan)
            self.assertEqual(sorted(x.name for x in folder.parent.iterdir()),[f"tmp{n}" for n in range(3,9)])
    def test_artifacts(self):
        with tempfile.TemporaryDirectory() as tmp:
            store=Path(tmp)
            for kind,name,content in [("war","WEB-INF/web.xml","<web-app/>"),
                                      ("jar","META-INF/MANIFEST.MF","Main-Class: com.example.App")]:
                path=store/("app."+kind)
                with zipfile.ZipFile(path,"w") as z:
                    z.writestr(name,content)
                sha=pkg.checksum(path)
                b=pkg.package(path,kind,{"commit":"e"*40},store)
                self.assertEqual(b["digest"],sha)
                self.assertTrue((store/b["ref"]).exists())

    def test_generated_script_and_recovery(self):
        s=demo.initial()
        a=s["apps"][-1]
        p=m.plan(a,"prod",dict(v="1.2",c="C2"))
        p["digest"]=hashlib.sha256(b"jar").hexdigest()
        task={"action":"deploy","plan":dict(p,expected=None)}
        compile(remote.script("runner.py","run",task),"<generated>","exec")
        with tempfile.TemporaryDirectory() as tmp, patch("runner.HOME",Path(tmp)), \
                patch("runner.command"),patch("runner.time.sleep"),patch("runner.probe") as probe:
            probe.return_value={"health":"up"}
            self.assertTrue(runner.apply(task["plan"],io.BytesIO(b"jar"))["ok"])
            probe.side_effect=[{"health":"down"}]*30+[{"health":"up"}]*2
            new=dict(p,expected=p,version="1.3")
            result=runner.apply(new,io.BytesIO(b"jar"))
            self.assertEqual(result["recovery"],"restored")
            current=Path(tmp)/runner.name(p)/"current"/"plan.json"
            self.assertEqual(json.loads(current.read_text())["version"],"1.2")
            with self.assertRaises(ValueError):
                runner.apply(new,io.BytesIO(b"corrupted"))
            self.assertEqual(json.loads(current.read_text()),p)

    def test_probe_matches_reported_build(self):
        data=dict(version="1.3",config="C3",digest="a"*64,status="UP",errors=0.2)
        with patch("runner.http.client.HTTPConnection") as connection:
            response=connection.return_value.getresponse.return_value
            response.status=200
            response.read.return_value=json.dumps(data)
            plan=dict(data,path="/health",port=8080)
            self.assertEqual(runner.probe(plan)["health"],"up")
            self.assertEqual(runner.probe(dict(plan,version="1.4"))["health"],"drift")
            response.status=503
            self.assertEqual(runner.probe(plan)["health"],"down")

    def test_build_branch_and_credential_scope(self):
        src=dict(repo="git@code.example.com:trade/shop.git",branch="release/1.1",kind="war",credential="read")
        inv={"sources":{"read":{"namespace":"trade","prefix":"git@code.example.com:trade/"}}}
        self.assertEqual(m.source(src,"trade",inv),src)
        for bad in [dict(src,branch="../main"),dict(src,repo="git@code.example.com:ops/shop.git")]:
            with self.assertRaises(ValueError):
                m.source(bad,"trade",inv)
        compile(remote.script("builder.py","run_build",src),"<build>","exec")
