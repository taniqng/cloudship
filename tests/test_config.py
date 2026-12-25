import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from controller import Controller
import model
import demo
import package_release


class ConfigTests(unittest.TestCase):
    def setUp(self):
        self.ctrl = Controller(":memory:")
        self.addCleanup(self.ctrl.db.close)
        self.aid = self.ctrl.read()["apps"][0]["id"]

    def app(self):
        return self.ctrl.read()["apps"][0]

    def request(self, action="config", env="test", **fields):
        return self.ctrl.request(dict(action=action, rev=self.ctrl.read()["rev"], ns="trade",
                                      app=self.aid, env=env, **fields))

    def read_private(self, c, env="test"):
        app = self.app()
        return self.ctrl.configs.load(app,env,model.one(app["configs"][env],c,"c"))

    def test_merge_restore_and_never_expose_private_values(self):
        secret = "fake-only-私密#=123"
        self.request(base="C2", private={"DB_PASSWORD":secret,"EMPTY":""})
        self.request(base="C3", values={"A":"X"})
        self.request(base="C4", private={"DB_PASSWORD":"replacement"}, removePrivate=["EMPTY"])
        self.request(base="C5", removePrivate=["DB_PASSWORD"])
        self.assertEqual(self.read_private("C6"), {})
        self.assertEqual(self.request("restoreConfig",base="C6",version="C4")["config"],"C7")
        rows = self.app()["configs"]
        self.assertEqual(rows["test"][-1]["restoredFrom"],"C4")
        self.assertEqual(rows["test"][-1]["values"],{"A":"X"})
        self.assertEqual(rows["test"][-1]["changed"],["DB_PASSWORD","EMPTY"])
        self.assertEqual(rows["prod"][-1]["c"],"C2")
        self.assertEqual(self.read_private("C7"),{"DB_PASSWORD":secret,"EMPTY":""})
        self.assertEqual(self.read_private("C5"),{"DB_PASSWORD":"replacement"})
        self.assertNotIn(secret,json.dumps(self.ctrl.view(), ensure_ascii=False))
        self.assertNotIn(secret,json.dumps(self.ctrl.read(), ensure_ascii=False))
        for blob, in self.ctrl.db.execute("select envelope from private_config"):
            self.assertNotIn(secret.encode(),blob)

    def test_envelope_binding_stale_writes_and_atomicity(self):
        self.request(base="C2",private={"A":"first"})
        with self.assertRaisesRegex(ValueError,"变化"):
            self.request(base="C2",private={"A":"stale"})
        with patch.object(self.ctrl,"save",side_effect=RuntimeError):
            with self.assertRaises(RuntimeError):
                self.request(base="C3",private={"A":"failed"})
        self.assertEqual(self.ctrl.db.execute("select count(*) from private_config").fetchone()[0],1)
        self.request(base="C3",private={"A":"second"})
        with self.ctrl.db:
            self.ctrl.db.execute("UPDATE private_config SET envelope=(select envelope from private_config "
                                 "where version='C3') WHERE version='C4'")
        with self.assertRaisesRegex(ValueError,"私密配置"):
            self.read_private("C4")

    def test_scope_validation_and_promoting_a_public_key(self):
        self.request(base="C2", private={"WORKERS":"changed"})
        self.assertNotIn("WORKERS", self.app()["configs"]["test"][-1]["values"])
        for bad in [dict(values={"WORKERS":"1"}),dict(values={"API_KEY":"x"}),
                    dict(private={"CS_ENV":"prod"}),dict(private={"HOME":"x"}),
                    dict(private={"A":"multi\nline"}),dict(removePrivate=["MISSING"]),
                    dict(private={"X"+str(n):"v" for n in range(100)})]:
            with self.assertRaises(ValueError):
                self.request(base="C3",**bad)
        with self.assertRaises(ValueError):
            self.request("restoreConfig","prod",base="C2",version="C3")
        self.assertEqual(self.app()["configs"]["test"][-1]["c"],"C3")

    def test_build_and_deploy_pin_different_snapshots_during_edit(self):
        self.request(base="C2", private={"DB_PASSWORD":"fake-original","BUILD_PUBLIC_PRIVATE":"fake-secret"},
                     values={"OTHER":"runtime", "BUILD_PUBLIC_BRAND":"public"})
        host = self.ctrl.read()["hosts"][3]["id"]
        with self.ctrl.write() as s:
            model.one(s["hosts"],host).update(env="prod", monitorOnly=True)
            jid=model.prepare(s,dict(ns="trade",app=self.aid,action="buildDeploy",env="test",hosts=[host]),None)["job"]
        self.request(base="C3",private={"DB_PASSWORD":"fake-change"},values={"OTHER":"new"})
        def build(inv,ns,src,keys,key,progress,**kw):
            self.assertEqual(kw,dict(config="C3",env="test",public_build={"BUILD_PUBLIC_BRAND":"public"}))
            progress("compile")
            progress("package")
            return model.simulate(src,"testjob")
        def invoke(inv,host,task,progress,private):
            self.assertEqual(private,{"DB_PASSWORD":"fake-original","BUILD_PUBLIC_PRIVATE":"fake-secret"})
            self.assertNotIn("fake-", json.dumps(task))
            self.assertEqual(task["plan"]["env"],"test")
            self.assertEqual(task["plan"]["expected"]["env"],"test")
            self.assertEqual(task["plan"]["values"]["OTHER"],"runtime")
            for step in ("deploy","start","verify"):
                progress(step)
            plan = task["plan"]
            return dict(ok=True,report=demo.report(plan["version"],plan["config"],plan))
        with patch.object(self.ctrl,"demo",False), patch("controller.STORE",None), \
                patch("remote.build",side_effect=build), patch("remote.invoke",side_effect=invoke):
            self.ctrl.execute(jid)
        job = self.ctrl.read()["jobs"][0]
        self.assertEqual(job["status"],"success",job["events"])
        self.assertEqual(job["config"],"C3")
        self.assertNotIn("fake-",json.dumps(job))
        self.assertEqual(package_release.artifact(self.app()["versions"][0])["buildConfig"],"C3")
        self.assertEqual(self.app()["configs"]["test"][-1]["c"],"C4")

    def test_live_key_absence_fails_closed_and_reopen_works(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, CREDENTIALS_DIRECTORY=folder), \
                patch("controller.STORE",Path(folder)):
            path=Path(folder)/"live.db"
            ctrl=Controller(path,{"hosts":{},"sources":{}})
            app=self.app()
            with ctrl.write() as state:
                state["apps"].append(app)
            data=dict(action="config",ns="trade",env="test",app=app["id"],base="C2",
                      rev=ctrl.read()["rev"],private={"DB_PASSWORD":"demo-live-secret"})
            with self.assertRaisesRegex(ValueError,"加密"):
                ctrl.request(data)
            key=Path(folder)/"app-config.key"
            key.write_bytes(os.urandom(32))
            key.chmod(0o644)
            with self.assertRaisesRegex(ValueError,"加密"):
                ctrl.request(data)
            key.chmod(0o400)
            ctrl.request(data)
            ctrl.db.close()
            self.assertNotIn(b"demo-live-secret",path.read_bytes())
            ctrl=Controller(path,{"hosts":{},"sources":{}})
            current=ctrl.read()["apps"][0]
            self.assertEqual(ctrl.configs.load(current,"test",current["configs"]["test"][-1]),data["private"])
            ctrl.db.close()

    def test_shared_secret_scopes_revert_and_legacy_history(self):
        with self.ctrl.write() as state:
            for a in state["apps"]:
                a["configs"].pop("common", None)
                for row in a["configs"]["test"]:
                    row.pop("ownKeys",None)
        self.request(env="common",base="C1",private={"CHATGPT_API_KEY":"common-fake"},
                     values={"WORKERS":"10","NEW":"0","LABEL":"中文 说明","FLAG":"false"})
        a=self.app()
        self.assertEqual(a["configs"]["common"][-1]["affected"],{"test":"C3","prod":"C3"})
        self.assertEqual(a["configs"]["test"][-1]["values"]["WORKERS"],"2")
        self.assertEqual(a["configs"]["prod"][-1]["values"]["WORKERS"],"8")
        self.assertEqual(self.read_private("C3","prod"),{"CHATGPT_API_KEY":"common-fake"})
        self.request(base="C3",private={"CHATGPT_API_KEY":"test-fake"})
        self.request(env="common",base="C2",private={"CHATGPT_API_KEY":"next-fake"})
        self.assertEqual(self.app()["configs"]["common"][-1]["affected"],{"prod":"C4"})
        self.assertEqual(self.read_private("C4"),{"CHATGPT_API_KEY":"test-fake"})
        self.assertEqual(self.read_private("C4","prod"),{"CHATGPT_API_KEY":"next-fake"})
        self.request(base="C4",removePrivate=["CHATGPT_API_KEY"])
        self.assertEqual(self.read_private("C5"),{"CHATGPT_API_KEY":"next-fake"})
        self.request("restoreConfig",env="common",base="C3",version="C2")
        self.assertEqual(self.read_private("C6"),{"CHATGPT_API_KEY":"common-fake"})
        self.request("restoreConfig",base="C6",version="C4")
        self.assertEqual(self.read_private("C7"),{"CHATGPT_API_KEY":"test-fake"})
        self.assertEqual(self.read_private("C5"),{"CHATGPT_API_KEY":"next-fake"})
        self.assertNotIn("-fake",json.dumps(self.ctrl.view()))
        self.assertNotIn("-fake",json.dumps(self.ctrl.read()))
        self.assertNotIn("NEW",self.app()["configs"]["test"][1]["values"])

    def test_equal_value_override_explicit_empty_and_scope_guard(self):
        self.request(env="common",base="C1",values={"A":"x","B":"nonempty"})
        self.request(base="C3",scopeOnly=True,values={"A":"x","B":""})
        self.request(env="common",base="C2",values={"A":"y","B":"new"})
        cfg=self.app()["configs"]["test"][-1]
        self.assertEqual(cfg["values"],{"A":"x","B":""})
        self.assertEqual(cfg["c"],"C4")
        with self.assertRaises(ValueError):
            self.request(base="C4",values={"A":"y"})
        self.request(base="C4",scopeOnly=True,values={})
        self.assertEqual(self.app()["configs"]["test"][-1]["values"],{"A":"y","B":"new"})
        self.request(base="C5",scopeOnly=True,values={"A":"y"})
        self.assertEqual(self.app()["configs"]["test"][-1]["ownKeys"],["A"])
        self.request("restoreConfig",base="C6",version="C5")
        self.assertEqual(self.app()["configs"]["test"][-1]["ownKeys"],[])
        with self.assertRaises(ValueError):
            self.request("build",env="common")

    def test_shared_write_is_atomic_across_environments(self):
        self.request(env="prod",base="C2",values={"K"+str(i):"x" for i in range(100)})
        before=self.ctrl.read()
        with self.assertRaisesRegex(ValueError,"100"):
            self.request(env="common",base="C1",private={"X":"example"})
        self.assertEqual(before,self.ctrl.read())
        self.assertEqual(self.ctrl.db.execute("select count(*) from private_config").fetchone()[0],0)
        for values in ({"KEY":"sk-fake-key-123456789"}, {"BUILD_PUBLIC_FLAG":"not allowed"},
                       {"CS_CONFIG_KEYS":"X"}, {"CHATGPT_API_KEY":"bad"}):
            with self.assertRaises(ValueError):
                self.request(env="common",base="C1",values=values)
        self.assertEqual(self.ctrl.read(),before)

    def test_hosted_plan_runner_and_project_union(self):
        import runner, cloudship_cli, hashlib, io
        self.request(env="common",base="C1",values={"EMPTY":"","ONLY_CLOUD":"false","BUILD_PUBLIC_A":"1"},
                     private={"CHATGPT_API_KEY":"managed","BUILD_PUBLIC_PRIVATE":"private-runtime"})
        self.request(base="C3",private={"CHATGPT_API_KEY":"override"})
        a=self.app()
        artifact=b"synthetic"
        a["versions"][0].update(digest=hashlib.sha256(artifact).hexdigest(), kind="image")
        fixture={}
        exec(cloudship_cli.ADAPTER,fixture)
        local={"CHATGPT_API_KEY":"local","MODEL":"retain","EMPTY":"default"}
        with tempfile.TemporaryDirectory() as tmp,patch.object(runner,"import_image",return_value="sha256:"+"1"*64):
            for env,stamp,expected in [("test","C4","override"),("prod","C3","managed"),("test","C2","local")]:
                plan=model.plan(a,env,dict(v=a["versions"][0]["v"],c=stamp))
                folder=runner.stage(Path(tmp),plan,io.BytesIO(artifact),private=self.read_private(stamp,env))
                injected=dict(line.split("=",1) for line in (folder/"app.env").read_text().splitlines())
                result=fixture["resolve_config"](local,injected)
                self.assertEqual(result["CHATGPT_API_KEY"],expected)
                self.assertEqual(result["MODEL"],"retain")
                self.assertNotIn("BUILD_PUBLIC_A",result)
                if stamp!="C2":
                    self.assertEqual(result["EMPTY"],"")
                    self.assertEqual(result["ONLY_CLOUD"],"false")
                    self.assertEqual(result["BUILD_PUBLIC_PRIVATE"],"private-runtime")
        self.assertEqual(fixture["resolve_config"](local,{}),local)
        self.assertEqual(local["CHATGPT_API_KEY"],"local")
        with self.assertRaises(ValueError):
            fixture["resolve_config"](local,{"CS_CONFIG_KEYS":"CHATGPT_API_KEY"})

