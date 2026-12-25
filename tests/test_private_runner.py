import hashlib
import io
import json
import os
from pathlib import Path
import stat
import socket
import subprocess
from concurrent.futures import ThreadPoolExecutor
import sys
import tempfile
import unittest
from unittest.mock import patch

import remote
import runner


class PrivateDeployTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.addCleanup(os.umask, os.umask(0o077))
        self.private = {"DATABASE_PASSWORD": 'fake-credential "$#= \\ \'测试!`'}
        self.artifact = bytes(range(256)) * 8500
        self.plan = dict(namespace="demo", app="api", env="prod", port=8080, path="/health",
                         kind="jar", version="1.2", config="C2", values={"LOG_LEVEL":"INFO"},
                         digest=hashlib.sha256(self.artifact).hexdigest(), image="", ref="app.jar")
        self.host = dict(ns="demo", env="prod", name="prod-node", address="127.0.0.1")
        self.inventory = dict(hosts={"prod-node": dict(namespace="demo", env="prod", address="127.0.0.1")})
        self.task = dict(action="deploy", plan=dict(self.plan, expected=None))

    def test_private_validation_and_framing(self):
        self.assertEqual(runner.validate_private(self.private), self.private)
        self.assertEqual(runner.validate_private({"A":"字" * 1365 + "a"})["A"][-1],"a")
        for key in ("CS_CONFIG","SERVER_PORT","PATH","HOME","LD_DEBUG","DYLD_INSERT_LIBRARIES",
                    "JAVA_OPTS","BASH_ENV","NODE_OPTIONS","A"*65,"KEY=V","lower"):
            with self.assertRaises(ValueError):
                runner.validate_private({key:"ignored"})
        for value in (42, None, "trailing ", " leading", "foo\nBAR=value", "text\x00", "text\r",
                      "abc\u2028a", "abc\ud800", "字" * 1366):
            with self.assertRaises(ValueError):
                runner.validate_private({"VALUE":value})
        with self.assertRaises(ValueError):
            runner.validate_private({"K"+str(n):"a"*4096 for n in range(12)})
        for data in [b"", b"{}\n", b'{"A": "wrong"}', b'{"KEY":"\x81"}\n',
                     b'{not-json}\n', b'x'*50000 + b'\n', b'{"A":"a\\nb"}\n']:
            with self.assertRaisesRegex(ValueError,"Invalid private configuration frame"):
                runner.read_private(io.BytesIO(data))
        wire = io.BytesIO(json.dumps(self.private, ensure_ascii=False).encode()+b"\n"+self.artifact)
        self.assertEqual(runner.read_private(wire),self.private)
        self.assertEqual(wire.read(),self.artifact)

    def test_reject_monitor_and_ambiguous_keys(self):
        with patch("remote.ssh") as ssh:
            with self.assertRaises(ValueError):
                remote.invoke(self.inventory, self.host, dict(action="monitor", plans=[]), private=self.private)
            with self.assertRaises(ValueError):
                remote.invoke(self.inventory, self.host, self.task, private={"LOG_LEVEL":"ambiguous"})
            ssh.assert_not_called()

    def test_controller_host_uses_only_its_own_socket(self):
        host = dict(self.host, id="local", monitorOnly=True)
        inventory = dict(hosts={}, controllerHost=host["id"])
        with patch.dict(os.environ, CLOUDSHIP_DEPLOY_SOCKET=""):
            with self.assertRaisesRegex(ValueError, "部署服务"):
                remote.deployment_socket(inventory, host)
        address = str(self.home / "app.sock")
        (self.home / "app.jar").write_bytes(self.artifact)
        task = dict(action="deploy", plan=dict(self.plan, env="test", expected=None))
        def worker():
            conn, _ = listener.accept()
            with conn:
                code = ("import runner, sys; runner.HOME=runner.Path(sys.argv[1]); "
                        "runner.command=lambda *a,**kw: ''; runner.time.sleep=lambda n:None; "
                        "runner.probe=lambda p:dict(health='up'); runner.local_worker()")
                return subprocess.run([sys.executable, "-B", "-c", code, str(self.home)],
                                      stdin=conn, stdout=conn, timeout=12, stderr=subprocess.PIPE)
        with socket.socket(socket.AF_UNIX) as listener, ThreadPoolExecutor(1) as pool, \
                patch.dict(os.environ, CLOUDSHIP_DEPLOY_SOCKET=address), \
                patch("remote.ssh",side_effect=AssertionError), patch("remote.STORE",self.home):
            listener.bind(address)
            listener.listen(1)
            listener.settimeout(10)
            with self.assertRaisesRegex(ValueError, "清单"):
                remote.deployment_socket(inventory, dict(host, id="other"))
            with self.assertRaisesRegex(ValueError, "空间"):
                remote.invoke(inventory, dict(host, ns="other"), task)
            result = pool.submit(worker)
            updates = []
            response = remote.invoke(inventory, host, task, updates.append, self.private)
            self.assertEqual(result.result().returncode, 0, result.result().stderr)
            self.assertEqual(updates, ["deploy", "start", "verify"])
            self.assertTrue(response["ok"])
            self.assertNotIn("fake-credential", json.dumps(response))
        current = self.home / runner.name(task["plan"]) / "current"
        self.assertEqual((current / "app.jar").read_bytes(), self.artifact)
        self.assertIn("CS_ENV=test", (current / "app.env").read_text())
        self.assertIn("fake-credential", (current / "app.env").read_text())
        self.assertFalse((self.home / runner.name(self.plan)).exists())

    def test_generated_program_reads_private_stdin_then_artifact(self):
        # Run the exact generated runner locally with systemd and the health endpoint stubbed.
        def local_ssh(alias, program):
            self.assertNotIn("fake-credential",program)
            self.assertNotIn("DATABASE_PASSWORD",program)
            self.assertNotIn("LONG_TEXT",program)
            prelude = ("\nHOME = Path(" + repr(str(self.home)) + ")\n"
                       "command = lambda *args, **kwargs: ''\n"
                       "probe = lambda p: {'health':'up'}\n"
                       "time.sleep = lambda seconds: None\n")
            return [sys.executable,"-I","-B","-c",program.replace("\nrun(json.loads(",prelude+"run(json.loads(")]
        (self.home/"app.jar").write_bytes(self.artifact)
        private = dict(self.private, **{"K"+str(i):"a"*4096 for i in range(10)})
        self.task["plan"]["values"].update({"LONG_TEXT"+str(i):"中文'" * 575 for i in range(11)})
        updates = []
        with patch("remote.ssh",side_effect=local_ssh), patch("remote.STORE",self.home):
            result = remote.invoke(self.inventory,self.host,self.task,updates.append,private)
        self.assertTrue(result["ok"])
        self.assertEqual(updates,["deploy","start","verify"])
        self.assertNotIn("fake-credential",json.dumps(result))
        installed = self.home / runner.name(self.plan) / "current"
        self.assertEqual((installed/"app.jar").read_bytes(),self.artifact)
        self.assertEqual(json.loads((installed/"plan.json").read_text()),
                         dict(self.plan, values=self.task["plan"]["values"]))
        self.assertEqual(stat.S_IMODE((installed/"app.env").stat().st_mode),0o600)
        self.assertIn("DATABASE_PASSWORD=", (installed/"app.env").read_text())
        # A normal-only release after a secret revision carries both large plans.
        old = json.loads((installed/"plan.json").read_text())
        new = dict(old,config="C3",expected=old)
        with patch("remote.ssh",side_effect=local_ssh), patch("remote.STORE",self.home):
            result = remote.invoke(self.inventory,self.host,dict(action="deploy",plan=new))
        self.assertTrue(result["ok"])
        self.assertNotIn("DATABASE_PASSWORD=", (installed/"app.env").read_text())
        self.assertIn("CS_CONFIG=C3", (installed/"app.env").read_text())

    def test_service_and_docker_receive_the_same_logical_values(self):
        with patch("runner.command") as execute, \
                patch("runner.import_image",return_value="sha256:"+"a"*64), \
                patch("runner.probe",return_value=dict(health="up")), patch("runner.time.sleep"):
            for kind in ("jar","war","image"):
                payload = '{"标题":"演示 空格 $5"}'
                plan = dict(self.plan,kind=kind,values={"LOG_LEVEL":"INFO","LABEL":payload})
                folder = runner.stage(self.home,plan,io.BytesIO(self.artifact),private=self.private)
                self.assertEqual(stat.S_IMODE(folder.stat().st_mode),0o700)
                self.assertEqual(stat.S_IMODE((folder/"app.env").stat().st_mode),0o600)
                lines = (folder/"app.env").read_text(encoding="utf-8").splitlines()
                self.assertIn("LOG_LEVEL=INFO",lines)
                self.assertIn("CS_CONFIG=C2",lines)
                self.assertEqual(len(lines),9)
                self.assertIn("CS_CONFIG_KEYS=DATABASE_PASSWORD,LABEL,LOG_LEVEL",lines)
                expected_label = payload if kind == "image" else r'"{\"标题\":\"演示 空格 \$5\"}"'
                self.assertIn("LABEL=" + expected_label,lines)
                if kind == "image":
                    self.assertIn("DATABASE_PASSWORD=" + self.private["DATABASE_PASSWORD"],lines)
                else:
                    expected = self.private["DATABASE_PASSWORD"]
                    for escaping in ('\\','"','$','`'):
                        expected = expected.replace(escaping,'\\'+escaping)
                    self.assertIn('DATABASE_PASSWORD="' + expected + '"',lines)
                runner.start(self.home,folder,plan)
                self.assertNotIn("fake-credential",str(execute.call_args_list))
                self.assertNotIn("fake-credential",(folder/"plan.json").read_text())

    def test_recovery_keeps_only_active_private_env(self):
        with patch("runner.HOME", self.home), patch("runner.command"), \
                patch("runner.time.sleep"), patch("runner.probe") as probe:
            probe.return_value = {"health":"up"}
            def deploy(plan,previous,private):
                return runner.apply(dict(plan,expected=previous),io.BytesIO(self.artifact),private=private)
            base = self.home / runner.name(self.plan)
            self.assertTrue(deploy(self.plan,None,self.private)["ok"])
            initial = (base/"current").resolve()
            next_plan = dict(self.plan,version="1.3",config="C3")
            next_private = {"DATABASE_PASSWORD":"only-for-1.3"}
            probe.side_effect = [{"health":"down"}]*30 + [{"health":"up"}]*2
            result = deploy(next_plan,self.plan,next_private)
            self.assertEqual(result["recovery"],"restored")
            self.assertNotIn("only-for-1.3",json.dumps(result))
            self.assertEqual((base/"current").resolve(),initial)
            self.assertIn("fake-credential",(initial/"app.env").read_text())
            self.assertEqual([p.resolve() for p in (base/"releases").glob("tmp*/app.env")],[initial/"app.env"])
            probe.side_effect = None
            self.assertTrue(deploy(next_plan,self.plan,next_private)["ok"])
            self.assertFalse((initial/"app.env").exists())
            self.assertTrue((initial/"plan.json").exists())
            self.assertIn("only-for-1.3",(base/"current"/"app.env").read_text())
            self.assertTrue(deploy(self.plan,next_plan,self.private)["ok"])
            self.assertIn("fake-credential",(base/"current"/"app.env").read_text())
            self.assertTrue(deploy(dict(self.plan,config="C4"),self.plan,None)["ok"])
            self.assertNotIn("DATABASE_PASSWORD",(base/"current"/"app.env").read_text())
            self.assertFalse(list((base/"releases").glob("tmp*/.private")))

    def test_accidental_secret_in_health_response_is_not_retained(self):
        with patch("runner.http.client.HTTPConnection") as connection:
            response = connection.return_value.getresponse.return_value
            response.status = 200
            secret = self.private["DATABASE_PASSWORD"]
            response.read.return_value = json.dumps(dict(status="UP", config=secret, digest=secret, version=secret))
            report = runner.probe(self.plan)
            self.assertEqual(report["health"],"drift")
            self.assertNotIn("fake-credential",json.dumps(report))

    def test_can_restore_test_release_under_symlinked_home(self):
        home_link = self.home/"linked"
        (self.home/"actual").mkdir()
        home_link.symlink_to(self.home/"actual",target_is_directory=True)
        with patch("runner.HOME",home_link), patch("runner.command"), patch("runner.time.sleep"), \
                patch("runner.probe") as probe:
            probe.return_value = {"health":"up"}
            plan = dict(self.plan,env="test",version="1.2.3")
            self.assertTrue(runner.apply(dict(plan,expected=None),io.BytesIO(self.artifact),private=self.private)["ok"])
            probe.side_effect = [{"health":"down"}]*30 + [{"health":"up"}]*2
            result = runner.apply(dict(plan,expected=plan,config="C3"),io.BytesIO(self.artifact))
            self.assertEqual(result["recovery"],"restored")
            self.assertIn("fake-credential",(home_link/runner.name(plan)/"current"/"app.env").read_text())
