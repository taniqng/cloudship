"""Engine protocol and filesystem tests. All CLI/model outputs are local fakes."""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import ai_engine as ai


class EngineTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.repo = self.base/"src"
        self.repo.mkdir()
        (self.repo/"main.py").write_text("def total(n):\n    return n\n")
        (self.repo/"tests").mkdir()
        (self.repo/"tests/test_base.py").write_text("def base(): pass")
        self.task = dict(status="planning", kind="image", app="app1", ns="trade",
                         members=[dict(role=r, engine=list(ai.BINARIES)[n % 3], name=r)
                                  for n, r in enumerate(ai.ROLES)],
                         issues=[dict(id=1, title="订单统计", expected="退单记为负数")],
                         docs=[dict(stage="product", version=2, text="产品最新版"),
                               dict(stage="tech", version=1, text="依照现有规则汇总"),
                               dict(stage="product", version=1, text="产品旧版")],
                         comments=[dict(stage="tech", text="请支持负数", pending=True)],
                         extraSecret="not-for-model")
        self.tools = [(k, ("/local-bin/"+v, "1.2.3")) for k,v in ai.BINARIES.items()]

    def fake(self, name, body):
        target = self.base/name
        target.write_text("#!"+sys.executable+"\n"+body)
        target.chmod(0o700)
        return str(target)

    def test_installed_versions_only(self):
        self.fake("codex", "import sys\nassert sys.argv[1:] == ['--version']\nprint('codex-cli 1.2.3-alpha.4')")
        self.fake("claude", "print('version unknown')")
        self.fake("agy", "raise SystemExit(1)")
        self.fake("antigravity", "print('2.3.4')")  # editor launcher, not the agy CLI
        with patch.object(ai, "_path", return_value=str(self.base)):
            self.assertEqual(ai.detect(), {"codex": "1.2.3-alpha.4"})

    def test_headless_command_restrictions_and_protocol(self):
        fake = self.fake("fake-ai", '''import os, json, sys
args = sys.argv[1:]
assert "CREDENTIALS_DIRECTORY" not in os.environ and "SSH_AUTH_SOCK" not in os.environ
assert "secret task" not in str(args) and not os.path.exists("main.py")
data = sys.stdin.read()
if "--mode" in args:
    assert json.loads(data)["message"]["content"] == "secret task"
    assert "command(*)" in json.loads(args[args.index("--settings")+1])["permissions"]["deny"]
    print(json.dumps({"event":"result","result":{"status":"SUCCESS","response":"ok"}}))
else:
    assert data == "secret task"
    if "exec" in args:
        assert "read-only" in args and "shell_tool" in args and "--ignore-user-config" in args
    else:
        assert args[args.index("--tools")+1] == "" and "--strict-mcp-config" in args
    print("ok")''')
        with patch.dict(os.environ, CREDENTIALS_DIRECTORY="test-only", SSH_AUTH_SOCK="test-agent"):
            for engine in ai.BINARIES:
                self.assertEqual(ai._call(engine, fake, "secret task"), "ok")

    def test_no_engine_fallback_and_no_raw_errors(self):
        with patch.object(ai, "_probe", return_value=self.tools[:1]), patch.object(ai, "_call") as call:
            with self.assertRaisesRegex(ValueError, "引擎"):
                ai.execute(self.task, self.repo)
            call.assert_not_called()
        fail = self.fake("fail", "import sys\nprint('private data',file=sys.stderr)\nraise SystemExit(1)")
        with self.assertRaisesRegex(ValueError, "Codex CLI") as err:
            ai._call("codex", fail, "private task")
        self.assertNotIn("private", str(err.exception))

    def test_six_planning_roles_and_context(self):
        (self.repo/"hidden.py").write_text('api_key = "not-for-model"')
        (self.repo/".env").write_text("not-for-model")
        (self.repo/"internal.py").symlink_to(self.repo/".env")
        seen = []

        def call(engine, binary, prompt):
            self.assertNotIn("not-for-model", prompt)
            self.assertNotIn("产品旧版", prompt)
            self.assertIn("产品最新版", prompt)
            self.assertIn("请支持负数", prompt)
            data = json.loads(prompt.splitlines()[-1])
            seen.append(data["role"])
            if len(seen) == 1:
                return json.dumps(dict(read=[dict(path="main.py", line=2)]))
            if len(seen) == 2:
                self.assertIn("return n", data["source"][-1]["text"])
            return json.dumps(dict(text=data["role"]+" 交付"))

        with patch.object(ai, "_probe", return_value=self.tools), patch.object(ai, "_call", side_effect=call):
            result = ai.execute(self.task, self.repo)
        self.assertEqual(seen, ["product", *ai.PLANNING])
        self.assertIn("ux 交付", result["product"])
        self.assertIn("qa 交付", result["tech"])
        self.assertNotIn("architect 交付", result["product"])
        self.assertEqual((self.repo/"main.py").read_text(), "def total(n):\n    return n\n")

    def code(self, path="tests/test_total.py", source="return -n", qa="assert total(1) == -1"):
        self.task["status"] = "coding"
        answers = [
            dict(summary="统计", edits=[dict(path="main.py", before="return n", after=source)]),
            dict(summary="评审和发布注意事项", edits=[]),
            dict(summary="测试", edits=[dict(path=path, before="", after=qa)]),
        ]
        answers.append(answers[-1])
        with patch.object(ai, "_probe", return_value=self.tools), \
                patch.object(ai, "_call", side_effect=[json.dumps(a) for a in answers]):
            return ai.execute(self.task, self.repo)

    def test_real_edits_and_static_validation_never_run_repo_code(self):
        result = self.code(qa="raise RuntimeError()\nassert False\n")
        self.assertIn("2 个文件", result["report"])
        self.assertTrue((self.repo/"scripts/cloudship-config").is_file())
        self.assertTrue((self.repo/"config/cloudship-import.json").is_file())
        self.assertIn("评审和发布注意事项", result["report"])
        self.assertIn("return -n", (self.repo/"main.py").read_text())
        self.assertTrue((self.repo/"tests/test_total.py").exists())

    def test_invalid_patches_never_modify_tree(self):
        (self.repo/"tests/test_link.py").symlink_to(self.base/"outside.py")
        (self.repo/"tests/test_secret.py").write_text('password="test-only"')
        for kwargs in (dict(path="../tests/test_escape.py"), dict(path="/tmp/tests/test_escape.py"),
                       dict(path="tests/test_link.py"), dict(path="tests/test_secret.py"),
                       dict(path="src/other.py"), dict(source="return ("), dict(qa="pass"),
                       dict(qa="assert True\nif :"), dict(qa="token='private-key'\nassert True")):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                self.code(**kwargs)
            self.assertIn("return n", (self.repo/"main.py").read_text())
        self.assertFalse((self.base/"outside.py").exists())

    def test_never_forward_credentials_in_feedback(self):
        self.task["comments"].append(dict(stage="test", text='password="private-content"'))
        with patch.object(ai, "_probe", return_value=self.tools), patch.object(ai, "_call") as call:
            with self.assertRaisesRegex(ValueError, "密钥") as err:
                ai.execute(self.task, self.repo)
            self.assertNotIn("private-content", str(err.exception))
            call.assert_not_called()

    def test_retries_mismatched_edits_and_shows_reviewers_changes(self):
        (self.repo/"large.js").write_text("//extra data\n" * 6000)
        self.task["status"] = "coding"
        def call(engine, binary, prompt):
            data = json.loads(prompt.splitlines()[-1])
            role = data["role"]
            if role == "developer":
                before = "return n" if "retry" in data else "nonexistent"
                edits = [dict(path="main.py", before=before, after="return -n")]
            else:
                self.assertIn("return -n", data["source"][0]["text"])
                self.assertNotIn("retry", data)
                edits = [] if role == "architect" else [dict(path="tests/test_add.py",before="",
                                                               after="assert total(1) == -1")]
            return json.dumps(dict(summary="本轮总结", edits=edits))

        with patch.object(ai, "_probe", return_value=self.tools), patch.object(ai, "_call", side_effect=call) as cmd:
            ai.execute(self.task, self.repo)
            self.assertEqual(cmd.call_count, 4)

    def test_test_selector_matches_builder(self):
        self.assertEqual(ai._tests(self.repo, "jar")[0], "maven")
        self.assertEqual(ai._tests(self.repo, "image")[0], "python")
        self.assertTrue(ai._test_file("src/test/java/com/company/TotalTest.java", "maven"))
        self.assertTrue(ai._test_file("web/order.test.cjs", "node"))
        self.assertFalse(ai._test_file("tests/test_all.js", "python"))
        (self.repo/"scripts").mkdir()
        (self.repo/"scripts/cloudship-test").write_text("node --test")
        self.assertEqual(ai._tests(self.repo, "image")[0], "script")

    def test_only_approved_stages_write(self):
        for state in ("accepted","published","testing","review","closed","deploying"):
            self.task["status"] = state
            with self.subTest(state=state), self.assertRaises(ValueError):
                ai.execute(self.task, self.repo)
        self.task.update(status="coding", docs=[])
        with patch.object(ai, "_probe", return_value=self.tools), patch.object(ai, "_call") as call:
            with self.assertRaisesRegex(ValueError, "方案"):
                ai.execute(self.task, self.repo)
            call.assert_not_called()

