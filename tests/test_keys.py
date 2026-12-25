import io
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from controller import Controller
import remote
import builder
import model


class AppKeyTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.db = self.dir / 'live.db'
        self.inventory = dict(builder="", hosts={}, sources={})
        self.ctrl = Controller(self.db, self.inventory)
        self.addCleanup(lambda:self.ctrl.db.close())
        for ns in ['org','other']:
            self.send(action='namespace',name=ns,ns=ns)
        self.form = dict(ns="org",key="order",name="订单",repo="git@github.com:example/order.git",
                         kind="image",credential="@app",branch="main",port=8080,path="/health")

    def send(self,**data):
        return self.ctrl.request(dict(rev=self.ctrl.read()["rev"],**data))

    def test_real_key_create_restart_and_edit(self):
        info = self.send(action="sourceKey",**self.form)
        self.assertEqual(info,self.send(action="sourceKey",**self.form))
        self.assertEqual(set(info),{"publicKey","fingerprint","keyCreatedAt"})
        keydir = self.ctrl.keys.directory('org','order')
        key=keydir/"id_ed25519"
        self.assertEqual(key.stat().st_mode & 0o777,0o600)
        self.assertEqual(keydir.stat().st_mode & 0o777,0o700)
        self.assertTrue(info["publicKey"].startswith("ssh-ed25519 "))
        aid = self.send(action="app",publicKey="untrusted",**self.form)["id"]
        self.ctrl.db.close()
        self.ctrl = Controller(self.db,self.inventory)
        self.send(action="source",app=aid,**dict(self.form,branch="fix"))
        state = self.ctrl.view()
        self.assertEqual(state["apps"][0]["src"]["publicKey"],info["publicKey"])
        self.assertEqual(state["apps"][0]["src"]["branch"],"fix")
        self.assertNotIn("PRIVATE KEY",json.dumps(state))
        with self.assertRaises(ValueError):
            self.send(action="source",app=aid,**dict(self.form,credential="not-app"))
        key.rename(self.dir/"unavailable")
        with self.assertRaises(ValueError):
            self.send(action="sourceKey",app=aid,**self.form)
        self.assertFalse(key.exists())

    def test_identity_and_github_scope(self):
        with self.assertRaises(ValueError):
            self.send(action="sourceKey",**dict(self.form,repo="git@other.example:owner/app.git"))
        with self.assertRaises(ValueError):
            self.send(action="sourceKey",**dict(self.form,key="../invalid"))
        a=self.send(action="sourceKey",**self.form)
        b=self.send(action="sourceKey",**dict(self.form,ns="other"))
        c=self.send(action="sourceKey",**dict(self.form,key="other"))
        self.assertEqual(len({k['fingerprint'] for k in [a,b,c]}),3)
        self.send(action='app',**self.form)
        for config in (self.inventory, {"sources": {}, "hosts": {}}):
            state = self.ctrl.read()
            self.assertIn("本机", remote.build_location(config))
            model.prepare(state,dict(action='build',ns='org',app=state['apps'][0]['id']),config)
            self.assertEqual(state["jobs"][0]["version"],"1.0.1")
            self.assertEqual(state["jobs"][0]["targets"],[])

    def test_automatic_binding_and_explicit_refill(self):
        form = dict(self.form)
        del form["credential"]
        aid = self.send(action="app", **form)["id"]
        original = self.ctrl.view()["apps"][0]
        self.assertTrue(original["canRefill"])
        self.assertEqual(original["src"]["credential"], "@app")
        fp = original["src"]["fingerprint"]
        with self.assertRaises(ValueError):
            self.send(action="app", **form)
        with self.assertRaises(ValueError):
            self.send(action="refillApp", app=aid, fingerprint="wrong", **form)
        self.assertEqual(original, self.ctrl.view()["apps"][0])
        updated = dict(form, name="新名称", branch="dev", port=9090, fingerprint=fp)
        self.assertEqual(self.send(action="refillApp", app=aid, **updated)["id"], aid)
        app, = self.ctrl.view()["apps"]
        self.assertEqual(app["name"], "新名称")
        self.assertEqual(app["port"], 9090)
        self.assertEqual(app["src"]["publicKey"],original["src"]["publicKey"])
        self.send(action="config",app=aid,ns="org",values={"LOG_LEVEL":"WARN"})
        self.assertFalse(self.ctrl.view()["apps"][0]["canRefill"])
        with self.assertRaises(ValueError):
            self.send(action="refillApp",app=aid, **form)

    def test_draft_check_is_read_only_and_requires_exact_branch_and_identity(self):
        before = self.ctrl.read()
        meta = self.send(action="sourceKey", **self.form)
        data = dict(self.form, action="sourceCheck",fingerprint=meta["fingerprint"])
        original = subprocess.run
        def run(cmd, **kwargs):
            if cmd[0] != "git":
                return original(cmd, **kwargs)
            self.assertEqual(cmd, ["git","ls-remote","--exit-code","--refs","--",
                                   self.form["repo"],"refs/heads/main"])
            self.assertIn("/org/order/id_ed25519",kwargs["env"]["GIT_SSH_COMMAND"])
            self.assertIn("IdentitiesOnly=yes",kwargs["env"]["GIT_SSH_COMMAND"])
            self.assertIn("StrictHostKeyChecking=yes",kwargs["env"]["GIT_SSH_COMMAND"])
            if code is None:
                raise subprocess.TimeoutExpired(cmd, 18)
            return subprocess.CompletedProcess(cmd,code,stdout,stderr)
        with patch("subprocess.run",side_effect=run):
            with self.assertRaises(ValueError):
                self.send(**dict(data, fingerprint="wrong"))
            with self.assertRaises(ValueError):
                self.send(**dict(data, repo="git@invalid.example:example/order.git"))
            with self.assertRaises(ValueError):
                self.send(**dict(data, branch="../other"))
            for code, stdout, stderr, expected in [
                (128,"","Permission denied (publickey).","pending"),
                (128,"","ERROR: Repository not found.","repository"),
                (128,"","Host key verification failed.","host"),
                (128,"","connection refused","network"),
                (None,"","","network"),
                (2,"","","branch"),
                (0,"b"*40+"\trefs/heads/main-extra\n","","unknown"),
                (0,"a"*40+"\trefs/heads/main\n","","ready")]:
                out = self.send(**data)
                self.assertEqual(out["state"], expected)
                self.assertEqual(out.get("commit"), "a"*40 if expected=="ready" else None)
                self.assertTrue(set(out) <= {"state","commit"})
        self.assertEqual(self.ctrl.read(), before)

    def test_checkout_uses_app_identity_and_no_secret_on_builder(self):
        self.send(action='sourceKey',**self.form)
        self.send(action='app',**self.form)
        src = self.ctrl.read()['apps'][0]['src']
        self.inventory['builder']='ci-linux'
        original = subprocess.run
        def run(cmd,**kwargs):
            if cmd[0]=='git':
                self.assertIn('/org/order/id_ed25519',kwargs["env"]["GIT_SSH_COMMAND"])
                self.assertIn('StrictHostKeyChecking=yes',kwargs["env"]["GIT_SSH_COMMAND"])
                if cmd[1]=='archive':
                    kwargs["stdout"].write(b'example-sources')
                result={'clone':b'', 'symbolic-ref':b'main','rev-parse':b'a'*40,'archive':b''}
                return subprocess.CompletedProcess(cmd,0,result[cmd[1]])
            if cmd[0]=='ssh':
                self.assertNotIn('id_ed25519',cmd[-1])
                self.assertNotIn(src['publicKey'],cmd[-1])
                self.assertNotIn(src['repo'],cmd[-1])
                self.assertEqual(kwargs["stdin"].read(),b'example-sources')
                data=dict(commit="a"*40,size=5,image="sha256:"+"1"*64)
                kwargs["stdout"].write(json.dumps(data).encode()+b'\nimage')
                return subprocess.CompletedProcess(cmd,0,b'',b'')
            return original(cmd,**kwargs)
        with patch("remote.STORE",self.dir),patch("remote.package",return_value="ok"),patch("subprocess.run",side_effect=run):
            self.assertEqual(remote.build(self.inventory,'org',src,self.ctrl.keys,"order"),'ok')
