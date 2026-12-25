import io
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
import unittest
from unittest.mock import patch

from controller import Controller
import middleware as mid
import model as m


class MiddlewareTests(unittest.TestCase):
    def setUp(self):
        self.c = Controller(":memory:")
        self.addCleanup(self.c.db.close)
        self.state = self.c.read()
        self.h = self.state["hosts"][0]
        self.req = dict(action="middlewareOperation", ns="trade", product="redis",
                        version="7.4.2", host=self.h["id"], operation="install")

    def submit(self, data):
        data = dict(data, rev=self.c.read()["rev"])
        with patch("controller.threading.Thread"):
            return self.c.request(data)["middleware"]

    def test_versions(self):
        raw = b"Tags: 12.2, 12\nTags: 8.4, latest, 8.4.3.1, 8.4.3, 8.4-beta"
        with patch("urllib.request.urlopen", side_effect=[OSError(),io.BytesIO(raw)]) as call:
            self.assertEqual(mid.versions("mysql",False)["latest"],"8.4.3.1")
            with self.assertRaises(ValueError):
                mid.versions("invalid",False)
            self.assertEqual(call.call_count,2)
        with patch("urllib.request.urlopen",side_effect=OSError()):
            with self.assertRaisesRegex(ValueError,"手动填写"):
                mid.versions("mysql",False)
        self.assertIn("latest", self.c.request(dict(action="middlewareVersions",product="redis")))

    def test_demo_and_exclusion(self):
        previous = self.state["middleware"]
        for changes in (dict(ns="ops"),dict(product="custom"),dict(version="7;id"),
                        dict(version="7.4-rc"),dict(path="/tmp"),dict(port=80),dict(image="foo")):
            with self.assertRaises(ValueError):
                self.submit(dict(self.req,**changes))
        mid_id = self.submit(self.req)
        with self.assertRaises(ValueError):
            self.submit(self.req)
        with self.assertRaises(ValueError):
            self.submit(dict(operation="check",action="middlewareOperation",id=previous[0]["id"],ns="trade"))
        with patch("middleware.time.sleep"),patch("middleware.local_messages") as local:
            for op,status in (("install","running"),("stop","stopped"),("check","stopped"),("start","running")):
                if op != "install":
                    self.submit(dict(action="middlewareOperation",id=mid_id,operation=op,ns="trade"))
                self.c.operate_middleware(mid_id)
                items = self.c.view()["middleware"]
                self.assertEqual(items[1:],previous)
                self.assertEqual(items[0]["status"],status)
                self.assertEqual(items[0]["path"],"/var/lib/cloudship-mid/redis")
                self.assertNotIn("operation",items[0])
            local.assert_not_called()
        with self.assertRaises(ValueError):
            self.submit(self.req)
        self.assertIn("启动中间件",self.c.view()["audit"][0]["action"])

    def test_separate_host_permissions(self):
        inv = dict(controllerHost=self.h["id"], hosts={})
        self.h["monitorOnly"] = True
        with patch.dict(os.environ, {"CLOUDSHIP_MIDDLEWARE_SOCKET":""}):
            with self.assertRaisesRegex(ValueError,"未单独授权"):
                mid.prepare(self.state,self.req,inv)
        with patch.dict(os.environ, {"CLOUDSHIP_MIDDLEWARE_SOCKET":"test.sock"}):
            self.assertEqual(mid.route(self.h,inv),"local")
            mid.prepare(self.state,self.req,inv)
            self.assertEqual(self.state["middleware"][0]["path"],"/var/lib/cloudship-mid/redis")
            with patch.dict(os.environ, {"CLOUDSHIP_DEPLOY_SOCKET":""}):
                with self.assertRaisesRegex(ValueError,"本机部署服务"):
                    mid.remote.deployment_socket(inv,self.h)
            with self.assertRaises(ValueError):
                mid.route(dict(self.h,id="someone-else"),inv)
            with self.assertRaises(ValueError):
                mid.route(dict(self.h,cloudState="Stopped"),inv)

    def test_ports_and_inventory(self):
        self.state["apps"][0]["port"] = 6379
        with self.assertRaisesRegex(ValueError,"端口"):
            mid.prepare(self.state,self.req,None)
        self.state["apps"][0]["port"] = 8080
        mid.prepare(self.state,self.req,None)
        self.state["apps"][0]["port"] = 6379
        with self.assertRaisesRegex(ValueError,"端口"):
            m.target(self.state,self.state["apps"][0],"prod",self.h["id"],"restart","")
        inv = dict(hosts={self.h["name"]:dict(namespace="trade",env="prod",address=self.h["address"])})
        self.assertEqual(mid.route(self.h,inv),"ssh")
        with self.assertRaises(ValueError):
            mid.route(dict(self.h,address="192.0.2.21"),inv)

    def test_worker_validation(self):
        raw=dict(product="mysql",version="8.4",id="abcd1234abcd",operation="start")
        for changes in (dict(version="8;echo"),dict(id="../file"),dict(operation="rm"),dict(port=22)):
            with self.assertRaises(ValueError):
                mid.arguments(dict(raw,**changes))

    def test_real_script_over_socket_and_ssh(self):
        with tempfile.TemporaryDirectory(dir="/tmp") as d:
            root=Path(d)
            worker=root/"middleware.py"
            worker.write_text(Path(mid.__file__).read_text())
            script=root/"middleware.sh"
            source=mid.SCRIPT.read_text()
            self.assertIn("root=/var/lib/cloudship-mid",source)
            script.write_text(source.replace("root=/var/lib/cloudship-mid",'root="$HOME/cloudship-mid"'))
            redirect=patch.object(mid,"SCRIPT",script)
            redirect.start()
            self.addCleanup(redirect.stop)
            for name,content in {
                "ssh": 'for cmd do :; done\nexec sh -c "$cmd"',
                "uname": 'if [ "$1" = -s ]; then echo "$TEST_OS"; else echo "$TEST_ARCH"; fi',
                "docker": """
echo "$@" >> "$HOME/calls"
case "$1" in
 context) echo unix:///var/run/docker.sock ;;
 info) echo linux ;;
 container)
   test -f "$HOME/owner" || exit 1
   case "$4" in
    *Id*) echo cid ;;
    *Labels*) cat "$HOME/owner" ;;
    *Image*) cat "$HOME/image" ;;
    *Status*) cat "$HOME/status" ;;
   esac ;;
 pull) true ;;
 create)
   for arg do
    case "$arg" in
     cn.light-circle.middleware=*) echo "${arg#*=}" > "$HOME/owner" ;;
     */library/*) echo "$arg" > "$HOME/image" ;;
    esac
   done
   echo cid ;;
 start) echo running > "$HOME/status" ;;
 stop) echo exited > "$HOME/status" ;;
 exec) case "$*" in *redis-cli*) echo PONG ;; *"SELECT 1"*) echo 1 ;; *) exit 1 ;; esac ;;
 *) exit 1 ;;
esac"""
            }.items():
                (root/name).write_text("#!/bin/sh\nset -eu\n"+content+"\n")
                (root/name).chmod(0o700)
            def serve(listener):
                conn,_=listener.accept()
                with conn:
                    subprocess.run([sys.executable,"-B",str(worker)],stdin=conn,stdout=conn,timeout=15,check=True)
            for key,version,volume,platform in (("redis","7.4","/data","amd64"),("mysql","8.4","/var/lib/mysql","arm64"),
                                              ("postgres","17.5","/var/lib/postgresql/data","amd64"),
                                              ("postgres","18.1","/var/lib/postgresql","arm64")):
                home=root/(key+version)
                home.mkdir()
                local=platform=="amd64"
                env=dict(HOME=str(home),PYTHONPATH=str(Path(mid.__file__).parent),PATH=d+":"+os.environ["PATH"],TEST_ARCH="x86_64" if local else "arm64",
                         TEST_OS="Linux" if local else "Darwin",CLOUDSHIP_MIDDLEWARE_SOCKET=str(home/"w.sock"))
                item=dict(product=key,version=version,id="abcdef123456",operation="install")
                with patch.dict(os.environ,env):
                    if local:
                        with socket.socket(socket.AF_UNIX) as listener,ThreadPoolExecutor(1) as pool:
                            listener.bind(env["CLOUDSHIP_MIDDLEWARE_SOCKET"])
                            listener.listen(1)
                            listener.settimeout(8)
                            proc=pool.submit(serve,listener)
                            lines=list(mid.messages("local",self.h,item))
                            proc.result()
                    else:
                        lines=list(mid.messages("ssh",self.h,item))
                    self.assertEqual(lines[-1],"lc:running",lines)
                    calls=(home/"calls").read_text()
                    self.assertIn("--platform linux/"+platform,calls)
                    self.assertIn("/cloudship-mid/"+key+"/data:"+volume+":Z",calls)
                    self.assertIn("-p 127.0.0.1:"+str(mid.CATALOG[key]["port"]),calls)
                    parent=home/"cloudship-mid"/key
                    password=(parent/"password").read_text().strip()
                    self.assertRegex(password,"^[a-f0-9]{48}$")
                    self.assertNotIn(password,calls+str(lines))
                    self.assertEqual(parent.stat().st_mode & 0o777,0o700)
                    if not local:
                        for op,out in (("stop","stopped"),("check","stopped"),("start","running")):
                            item["operation"]=op
                            self.assertEqual(list(mid.messages("ssh",self.h,item))[-1],"lc:"+out)
                        (home/"owner").write_text("unrelated")
                        item["operation"]="stop"
                        with self.assertRaises(ValueError):
                            list(mid.messages("ssh",self.h,item))
                        self.assertEqual((home/"status").read_text().strip(),"running")
                        (home/"owner").unlink()
                        item["operation"]="install"
                        with self.assertRaises(ValueError):
                            list(mid.messages("ssh",self.h,item))
                        self.assertEqual((parent/"password").read_text().strip(),password)
