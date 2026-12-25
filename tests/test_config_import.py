"""End-to-end config script and import checks with local Git and an in-memory console."""
from copy import deepcopy
import io
import json
import os
from pathlib import Path
import subprocess
import tarfile
import tempfile
import unittest
from unittest.mock import patch
import zipfile

import ai_engine as ai
from appkeys import KeyStore
import cloudship_cli as cli
import config_import as ci
from controller import Controller
from worker_link import pack


class ConfigImport(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name)
        self.ctrl = Controller(":memory:")
        self.addCleanup(self.ctrl.db.close)
        self.app = self.ctrl.read()["apps"][0]
        self.data = dict(ns=self.app["ns"], app=self.app["id"])
        self.files = {ci.CONFIG_SCRIPT_PATH: cli.CONFIG_SCRIPT.encode(),
                      ci.CONFIG_DATA_PATH: json.dumps(cli.CONFIG_EXAMPLE).encode()}

    def call(self, action="configImport", scope="test", **params):
        state = self.ctrl.read()
        current = state["apps"][0]["configs"].get(scope, [{"c":"C1"}])[-1]["c"]
        request = dict(self.data, action=action, rev=state["rev"], env=scope, base=current)
        return self.ctrl.request({**request, **params})

    def test_selective_save_and_same_scope_private_protection(self):
        self.call("config","common",values={"SHARED":"keep","CACHE_TTL":"10"})
        self.call("config",private={"DB_PASSWORD":"demo-protected"})
        before = self.ctrl.read()
        peek = self.call()
        self.assertEqual(self.ctrl.read(),before)
        self.assertEqual(peek["values"],{"CACHE_TTL":"30","LOG_LEVEL":"INFO"})
        self.assertNotIn("demo-protected",json.dumps(peek))
        self.call("saveConfigImport",preview=peek["preview"],keys=["CACHE_TTL"],
                  values={"NOT_PREVIEWED":"ignored"},private={"DB_PASSWORD":"ignored"})
        after = self.ctrl.read()
        app = after["apps"][0]
        result = app["configs"]["test"][-1]
        self.assertEqual(result["changed"],["CACHE_TTL"])
        self.assertIn("importSource",result)
        self.assertNotIn("SHARED",result["ownKeys"])
        self.assertEqual(result["values"]["LOG_LEVEL"],"DEBUG")
        self.assertEqual(result["values"]["CACHE_TTL"],"30")
        self.assertEqual(self.ctrl.configs.load(app,"test",result),{"DB_PASSWORD":"demo-protected"})
        self.assertEqual(before["apps"][0]["configs"]["prod"],app["configs"]["prod"])
        self.assertEqual(before["jobs"],after["jobs"])
        self.assertNotIn("demo-protected",json.dumps(after["audit"]))
        with self.assertRaises(ValueError):
            self.call("saveConfigImport",preview=peek["preview"],keys=["CACHE_TTL"])

    def test_invalid_scope_app_empty_and_expired_preview(self):
        for params in ({"ns":"ops"},{"env":"release"},{"app":"other"},{"base":"C5"}):
            with self.assertRaises(ValueError):
                self.call(**params)
        preview = self.call()["preview"]
        before = self.ctrl.read()
        for params in ({"env":"prod"},{"keys":[]},{"keys":["DB_PASSWORD"]},{"keys":["UNKNOWN"]},
                       {"keys":["CACHE_TTL"]*2},{"app":before["apps"][1]["id"]},{"ns":"ops"}):
            with self.assertRaises(ValueError):
                self.call("saveConfigImport",preview=preview,**{"keys":["CACHE_TTL"],**params})
        self.ctrl.imports.previews[preview]["expires"] = 0
        with self.assertRaises(ValueError):
            self.call("saveConfigImport",preview=preview,keys=["CACHE_TTL"])
        self.assertEqual(before,self.ctrl.read())

    def test_common_inheritance_and_secret_collision(self):
        self.call("config","common",private={"CACHE_TTL":"protected"})
        peek = self.call()
        self.assertNotIn("CACHE_TTL",peek["values"])
        self.assertEqual(peek["protected"],["CACHE_TTL"])
        common = self.call(scope="common")
        self.call("saveConfigImport","common",preview=common["preview"],keys=["HTTP_TIMEOUT_MS"])
        for scope in ("test","prod"):
            cur = self.ctrl.read()["apps"][0]["configs"][scope][-1]
            self.assertEqual(cur["values"]["HTTP_TIMEOUT_MS"],"5000")
            self.assertNotIn("HTTP_TIMEOUT_MS",cur["ownKeys"])

    def test_only_exact_adapter_can_run_and_no_scope_fallback(self):
        for body in (b"", b"print('other')", self.files[ci.CONFIG_SCRIPT_PATH]+b"\nexit()\n"):
            with patch("config_import.subprocess.run") as run, self.assertRaises(ValueError):
                ci._run({**self.files,ci.CONFIG_SCRIPT_PATH:body},"test")
            run.assert_not_called()
        wrong = subprocess.CompletedProcess([],0,stdout=b'{"scope":"prod","values":{},"privateKeys":[]}')
        with patch("config_import.subprocess.run",return_value=wrong) as run, self.assertRaises(ValueError):
            ci._run(self.files,"test")
        self.assertEqual(run.call_args.args[0][-2:],["scripts/cloudship-config","test"])
        self.assertEqual(run.call_args.kwargs["env"],{})
        with self.assertRaises(ValueError):
            ci._run({},"prod")
        with self.assertRaises(ValueError):
            ci._run(self.files,"../test")

    def test_no_secrets_malformed_or_duplicate_keys(self):
        for values in ({"DB_PASSWORD":"sensitive-example"},{"CS_ENV":"x"},{"X":123},{"X":"line\nbreak"},
                       {"LOG_LEVEL":"Bearer sensitive-example"},{"X":"v"*4097},{"URL":"https://u:sensitive-example@example.com"}):
            doc = deepcopy(cli.CONFIG_EXAMPLE)
            doc["test"]["values"] = values
            with self.assertRaises(ValueError) as error:
                ci._run({**self.files,ci.CONFIG_DATA_PATH:json.dumps(doc).encode()},"test")
            self.assertNotIn("sensitive-example",str(error.exception))
        for body in (b"[]", b"{", b'{"test":{}}',
                     self.files[ci.CONFIG_DATA_PATH].replace(b'"30"',b'"1","CACHE_TTL":"30"')):
            with self.assertRaises(ValueError):
                ci._run({**self.files,ci.CONFIG_DATA_PATH:body},"test")

    def test_archive_rejects_links_duplicates_and_oversized_files(self):
        for kind in ("link","duplicate","large"):
            buf = io.BytesIO()
            with tarfile.open(fileobj=buf,mode="w") as out:
                entry = tarfile.TarInfo(ci.CONFIG_SCRIPT_PATH)
                if kind == "link":
                    entry.type,entry.linkname = tarfile.SYMTYPE,"elsewhere"
                entry.size = ci.MAX_DATA+1 if kind=="large" else 1
                for _ in range(2 if kind=="duplicate" else 1):
                    out.addfile(entry,io.BytesIO(b" "*entry.size))
            buf.seek(0)
            with self.assertRaises(ValueError):
                ci._read_files(buf)

    def test_branch_and_ai_snapshot_sources_are_distinct(self):
        repo = self.path/"project"
        repo.mkdir()
        def git(*args):
            return subprocess.check_output(["git","-c","user.name=Test","-c","user.email=test@example.invalid",
                        "-c","commit.gpgsign=false",*args],cwd=repo,stderr=subprocess.STDOUT).decode().strip()
        git("init","-b","main")
        cli.init_config(repo,cli.CONFIG_EXAMPLE)
        (repo/"unrelated").write_text("ignored")
        git("add",".")
        git("commit","-m","test")
        head = git("rev-parse","HEAD")
        self.ctrl.demo = False
        self.ctrl.keys = KeyStore(self.path)
        src = dict(self.app["src"],repo=repo.as_uri(),credential="@app")
        with self.ctrl.write() as state:
            state["apps"][0]["src"] = src
        with patch.object(self.ctrl.keys,"git_env",return_value={"PATH":os.environ["PATH"]}):
            initial = self.call()
            self.assertEqual(initial["source"],"main · "+head[:10])
            doc = deepcopy(cli.CONFIG_EXAMPLE)
            doc["test"]["values"]["CACHE_TTL"] = "99"
            tree = self.path/"candidate"
            tree.mkdir()
            cli.init_config(tree,doc)
            dev = self.ctrl.development
            dev.directory = self.path/"arc"
            dev.directory.mkdir()
            archive = self.path/"test.tar"
            pack(tree,archive)
            digest = dev.store_archive(archive)
            with self.ctrl.db:
                self.ctrl.db.execute("""INSERT INTO flow_runs(id,app,ns,key,repo,branch,revision,created,updated,status,members)
                    VALUES('r1',?,?,?,?,?,1,1,1,'testing','[]')""",
                    (self.app["id"],self.app["ns"],self.app["key"],src["repo"],src["branch"]))
                self.ctrl.db.execute("INSERT INTO flow_sources VALUES('r1',1,?,?,?,NULL)",(head,digest,src["kind"]))
            self.assertEqual(self.call()["values"]["CACHE_TTL"],"99")
            self.assertEqual(self.call(scope="prod")["source"],initial["source"])
            with self.ctrl.db:
                self.ctrl.db.execute("UPDATE flow_runs SET status='failed',failedStage='deploying'")
            self.assertEqual(self.call()["values"]["CACHE_TTL"],"99")
            self.assertEqual(self.call(scope="prod")["source"],initial["source"])
            with self.ctrl.db:
                self.ctrl.db.execute("UPDATE flow_runs SET status='accepted',failedStage=''")
            self.assertIn("研发快照",self.call(scope="prod")["source"])
            with self.ctrl.db:
                self.ctrl.db.execute("UPDATE flow_runs SET status='cancelled'")
            git("rm",*ci.FILES)
            git("commit","-m","legacy project")
            with self.assertRaisesRegex(ValueError, "还没有 scripts/cloudship-config"):
                self.call()

    def test_ai_generation_and_blank_download(self):
        with zipfile.ZipFile(io.BytesIO(cli.config_example_zip(kit=True))) as kit:
            self.assertEqual(set(kit.namelist()),set(ci.FILES))
            kit.extractall(self.path)
        ai.generate_config(self.path,deepcopy(cli.CONFIG_EXAMPLE))
        newer = deepcopy(cli.CONFIG_EXAMPLE)
        newer["test"]["values"].update(CACHE_TTL="45",FEATURE="false")
        ai.generate_config(self.path,newer)
        files = {k:(self.path/k).read_bytes() for k in ci.FILES}
        self.assertEqual(ci._run(files,"test")["values"]["CACHE_TTL"],"30")
        self.assertEqual(ci._run(files,"test")["values"]["FEATURE"],"false")
        self.assertNotIn("FEATURE",ci._run(files,"prod")["values"])
        newer["prod"]["values"]["PASSWORD"]="NO"
        with self.assertRaises(ai.Rejected):
            ai.generate_config(self.path,newer)
        self.assertEqual(files[ci.CONFIG_DATA_PATH],(self.path/ci.CONFIG_DATA_PATH).read_bytes())
