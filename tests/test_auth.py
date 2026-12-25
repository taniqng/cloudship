import http.client
import json
import tempfile
from pathlib import Path
import threading
import unittest
from http.server import ThreadingHTTPServer
from unittest.mock import Mock, patch
from auth import Admin, record
from server import Handler
from cloudship_cli import config_example_zip
from deploy.migrate_lc import migrate,IP
import model
import cloud


class NewSite(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        p=Path(self.tmp.name)/"admin.json"
        p.write_text(json.dumps(record("test-first-credential",True)))
        self.s=ThreadingHTTPServer(("127.0.0.1",0),Handler)
        self.s.admin=Admin(p)
        self.s.ctrl=Mock()
        self.s.ctrl.view.return_value={"demo":False}
        self.s.public_host="console.example.test"
        threading.Thread(target=self.s.serve_forever,daemon=True).start()
        self.addCleanup(self.s.server_close)
        self.addCleanup(self.s.shutdown)

    def request(self,path,post=None,cookie="",**hdr):
        conn=http.client.HTTPConnection("127.0.0.1",self.s.server_port,timeout=5)
        headers={"Host":self.s.public_host,"X-Forwarded-Proto":"https","Origin":"https://"+self.s.public_host,
                 "Content-Type":"application/json","X-Cloudship":"console","Cookie":cookie}
        headers.update(hdr)
        conn.request("POST" if post is not None else "GET",path,json.dumps(post) if post is not None else None,headers)
        r=conn.getresponse()
        self.etag=r.getheader("ETag")
        result=r.status,r.getheader("Set-Cookie",""),r.read()
        conn.close()
        return result

    def test_full_lifecycle(self):
        data=dict(user="admin",password="test-first-credential",new="new-private-password")
        self.assertEqual(self.request("/api/state")[0],401)
        self.assertEqual(self.request("/api/action",{})[0],401)
        self.assertEqual(self.request("/api/workflow",{"action":"team","ns":"trade"})[0],401)
        self.assertEqual(self.request("/api/workflow/source?run=1&ns=trade&app=1")[0],401)
        self.assertEqual(self.request("/api/script")[0],401)
        for path in ("/api/prompts", "/api/cli", "/api/cli/spec", "/api/cli/config-example", "/api/cli/config-kit"):
            self.assertEqual(self.request(path)[0],401)
        self.assertEqual(self.request("/api/login",data,Origin="http://another.invalid")[0],403)
        self.assertEqual(self.request("/api/login",data,**{"X-Forwarded-Proto":"http"})[0],403)
        r,header,_=self.request("/api/login",data)
        self.assertEqual(r,200)
        self.assertIn("HttpOnly",header)
        self.assertIn("Secure",header)
        self.assertIn("SameSite=Strict",header)
        self.assertTrue(header.startswith("__Host-cloudship="))
        token=header.split(";")[0]
        self.assertEqual(self.request("/api/login",data)[0],400)
        self.assertEqual(self.request("/api/state",cookie=token)[0],200)
        self.assertTrue(self.etag)
        conditional = {"If-None-Match":self.etag}
        self.assertEqual(self.request("/api/state",cookie=token,**conditional)[::2],(304,b""))
        body = {"action":"team","ns":"trade","actor":"fake"}
        self.assertEqual(self.request("/api/workflow",body,cookie=token,Origin="https://other.example")[0],403)
        self.s.ctrl.development.request.return_value = {"members":[]}
        self.assertEqual(self.request("/api/workflow",body,cookie=token)[0],200)
        self.s.ctrl.development.request.assert_called_once_with(body,"admin")
        self.s.ctrl.read.side_effect = AssertionError("the universal guide must not read app data")
        for path in ("/api/cli","/api/prompts","/api/cli/spec"):
            status,_,download = self.request(path,cookie=token)
            self.assertEqual(status,200)
            self.assertEqual(download, self.request(path+"?ns=other&app=sample&env=prod",cookie=token)[2])
            self.assertNotIn(b"sample",download)
        for query in ("", "?app=sample&env=prod"):
            status,_,kit = self.request("/api/cli/config-example"+query,cookie=token)
            self.assertEqual(status, 200)
            self.assertEqual(kit, config_example_zip())
        prompts=json.loads(self.request("/api/prompts",cookie=token)[2])
        self.assertEqual(set(prompts),{"auto","jar","war","image","config"})
        self.assertEqual(download,(prompts["auto"]+"\n").encode())
        self.s.ctrl.view.return_value={"demo":False,"rev":1}
        self.assertEqual(self.request("/api/state",cookie=token,**conditional)[0],200)
        self.assertEqual(self.request("/api/state",**conditional)[0],401)
        r,h,_=self.request("/api/password",dict(user="admin",password=data["new"],new="different-private-password"),token)
        self.assertEqual(r,200)
        self.assertEqual(self.request("/api/state",cookie=token)[0],401)
        current=h.split(";")[0]
        self.assertEqual(self.request("/api/logout",{},current)[0],200)
        self.assertEqual(self.request("/api/state",cookie=current)[0],401)
        self.s.ctrl.request.assert_not_called()


class Migration(unittest.TestCase):
    def test_import_and_resync(self):
        s=model.fresh(False)
        i={"hosts":{},"sources":{}}
        source={"config":{"region":"cn-hangzhou"},"servers":[{"id":"old","name":"原主机","host":IP,"password":"secret"}],
                "apps":[],"jobs":[],"domains":[]}
        items={("cn-beijing","aa"):("light",IP,"Running")}
        with patch("cloud.discover",return_value=items),patch("cloud.domains",return_value={"light-circle.cn":5}):
            migrate(source,s,i)
            with self.assertRaises(ValueError):
                migrate(source,s,i)
        a=s["accounts"][0]
        cloud.merge(s,a,items)
        cloud.merge_domains(s,a,{"light-circle.cn":6})
        self.assertEqual(s["namespaces"][0]["name"],"光和圆")
        self.assertEqual(s["hosts"][0]["account"],a["id"])
        self.assertEqual(s["domains"][0]["accounts"]["aliyun"],a["id"])
        self.assertTrue(s["hosts"][0]["monitorOnly"])
        self.assertEqual(len(s["hosts"]),1)
        self.assertEqual(len(s["domains"]),1)
        self.assertNotIn("secret",json.dumps(s))
