"""Exercise the persistent workflow with an isolated controller state and no external providers."""
import copy
import sqlite3
import tempfile
import unittest
import uuid
from pathlib import Path

import demo
import model as m
from issue_store import ISSUE_SCHEMA, STAGES, IssueStore, IssueConflict
from workflow import Workflow, ROLES, ASSIGNMENTS


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.issues = IssueStore(self.db)
        self.flow = Workflow(self.db)
        self.state = demo.initial()
        self.app = self.state["apps"][0]
        self.aid = self.app["id"]
        self.other = self.state["apps"][1]["id"]
        self.hosts = [i["host"] for i in m.test_instances(self.state, self.app)]
        self.engines = {"codex": "1.2", "claude": "2.3"}

    def request(self, action, run=None, **params):
        data = dict(action=action, ns="trade", app=self.aid)
        if run:
            data.update(run=run["id"], revision=run["revision"])
        with self.db:
            return self.flow.request(self.state, dict(data, **params), self.engines)

    def create(self, **params):
        data = dict(action="create", ns="trade", app=self.aid, kind="feature",
                    requestId=str(uuid.uuid4()), audience="工程师", wish="导出", expected="文件可下载")
        with self.db:
            return self.issues.request(self.state, dict(data, **params), "admin")["id"]

    def issue(self, i):
        return self.issues.request(self.state, dict(action="get", ns="trade", id=i), "admin")

    def start(self):
        self.request("allMembers", engine="codex")
        self.request("pool", ids=[self.create()])
        return self.request("plan")["active"]

    def review(self, run):
        with self.db:
            return self.flow.planned(run["id"], run["revision"], "产品方案", "架构设计")

    def develop(self):
        r = self.review(self.start())
        return self.request("develop", r, hosts=self.hosts, testUrl="https://test.example.com/a?x=1")["active"]

    def deploy(self, r):
        version = m.numbers(self.app)["test"]
        build = dict(m.simulate(self.app["src"], version), v=version, src=self.app["src"])
        targets = [m.target(self.state, self.app, "test", h, "buildDeploy", version) for h in self.hosts]
        job = dict(action="buildDeploy", app=self.aid, env="test", id=m.identity(), status="success",
                   targets=targets, version=version)
        self.state["jobs"].insert(0, job)
        self.app["versions"].insert(0, build)
        self.app["latest"] = version
        for index, t in enumerate(targets):
            t["status"] = "success"
            m.applied(self.state, self.app, t, "test", demo.report(version, t["c"], build, index))
        with self.db:
            return self.flow.deploying(r["id"], r["revision"], job["id"], version, "测试报告")

    def finish_test(self, run):
        with self.db:
            return self.flow.tested(run["id"], run["job"])

    def test_team_availability_upsert_and_scope(self):
        self.assertFalse(self.request("team")["members"])
        for fields in (dict(engine="antigravity"), dict(engine="codex", role="invalid"),
                       dict(engine="codex", name="x"*51), dict(engine="other")):
            with self.assertRaises(ValueError):
                self.request("member", **dict({"role":"ui"}, **fields))
        self.request("member", engine="claude", role="ui", name="视觉设计")
        self.request("allMembers", engine="codex")
        team = self.request("allMembers", engine="codex")
        self.assertEqual(len(team["members"]), 6)
        self.assertEqual({m["role"] for m in team["members"]}, set(ROLES))
        self.assertIn(dict(engine="claude", role="ui", name="视觉设计"), team["members"])
        self.assertEqual(team["assignments"], ASSIGNMENTS)
        self.assertFalse(self.request("team", ns="ops")["members"])
        self.assertFalse(self.db.in_transaction)
        del self.engines["claude"]
        with self.assertRaisesRegex(ValueError, "引擎"):
            self.request("plan")
        self.request("member", engine="codex", role="ui")
        self.assertEqual(len(self.request("team")["members"]), 6)

    def test_atomic_pool_remove_duplicate_rollback_and_frozen_input(self):
        i, j = self.create(), self.create()
        k = self.create(app=self.other)
        for ids in ([], [True], [i, i], [i, k], [i, self.create(app="")], [i, -1], [i, None]):
            with self.assertRaises(ValueError):
                self.request("pool", ids=ids)
            self.assertFalse(self.request("view")["pool"])
        with self.assertRaises(ValueError):
            self.request("pool", ids=[i], ns="ops")
        self.request("pool", ids=[i, j])
        with self.assertRaises(ValueError):
            self.request("remove", ids=[j, k])
        self.assertTrue(self.flow.pooled(j))
        with self.assertRaises(ValueError):
            self.request("pool", ids=[j])
        with self.assertRaises(ValueError):
            self.request("plan")
        self.assertEqual(self.issue(i)["status"], "planning")
        self.request("remove", ids=[j])
        self.assertEqual(self.issue(j)["status"], "triage")
        with self.db:
            self.issues.request(self.state, dict(action="edit", ns="trade", app=self.aid, kind="feature",
                                revision=self.issue(i)["revision"], id=i, audience="一线工程师", wish="精准导出", expected="下载成功"), "admin")
        self.request("allMembers", engine="codex")
        view = self.request("plan")
        r = view["active"]
        self.assertFalse(view["pool"])
        self.assertEqual(r["issues"][0]["wish"], "精准导出")
        self.assertTrue(self.flow.blocked(i))
        self.assertEqual(self.issue(i)["status"], "designing")
        self.request("member", engine="claude", role="developer")
        self.assertEqual(self.flow.get_run(r["id"])["members"], r["members"])
        self.request("pool", ids=[j])
        self.assertEqual(self.issue(j)["status"], "planning")
        self.assertCountEqual(self.flow.in_flow_ids(self.aid), [i, j])
        with self.assertRaises(ValueError):
            self.request("plan")
        with self.assertRaises(ValueError):
            self.request("pool", ids=[i])
        with self.assertRaises(ValueError):
            self.request("cancel", r)
        with self.assertRaises(ValueError):
            self.request("view", ns="ops")
        with self.assertRaises(ValueError):
            self.request("accept", r, app=self.other)
        r = self.review(r)
        view = self.request("cancel", r)
        self.assertCountEqual([x["id"] for x in view["pool"]], [i, j])
        self.assertEqual(self.issue(i)["status"], "planning")
        self.assertFalse(self.flow.blocked(i))
        self.assertEqual(view["history"][0]["status"], "cancelled")
        self.assertIsNone(view["active"])

    def test_move_and_audit_roll_back_together(self):
        i, j = self.create(), self.create()
        self.db.execute(f"""CREATE TRIGGER reject_move BEFORE INSERT ON issue_events WHEN new.issue_id={j}
                            BEGIN SELECT RAISE(ABORT, 'stop'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            self.request("pool", ids=[i, j])
        self.assertFalse(self.request("view")["pool"])
        self.assertEqual(self.issue(i)["status"], "triage")
        self.assertEqual(len(self.issue(i)["events"]), 1)

    def test_cancel_after_acceptance_returns_to_pool(self):
        run = self.finish_test(self.deploy(self.develop()))
        accepted = self.request("accept", run)["active"]
        self.request("cancel", accepted)
        item = self.issue(run["issues"][0]["id"])
        self.assertEqual(item["status"], "planning")
        self.assertEqual(item["events"][0]["before"], "pending_release")
        self.assertTrue(self.flow.pooled(item["id"]))

    def test_document_versions_and_review_gate(self):
        r = self.start()
        with self.assertRaises(ValueError), self.db:
            self.flow.planned(r["id"], 1, "有效产品文档", "  ")
        self.assertEqual(self.flow.get_run(r["id"])["docs"], [])
        with self.assertRaises(ValueError):
            self.request("develop", r, hosts=self.hosts)
        review = self.review(r)
        with self.assertRaises(IssueConflict):
            self.review(r)
        with self.assertRaises(IssueConflict):
            self.request("develop", r, hosts=self.hosts)
        with self.assertRaises(ValueError):
            self.request("accept", review)
        with self.assertRaises(ValueError):
            self.request("comment", review, stage="dev", text="修改内容")
        with self.assertRaises(ValueError):
            self.request("comment", review, stage="product", text="  ")
        revised = self.request("comment", review, stage="tech", text="加上迁移步骤")["active"]
        self.assertEqual(revised["status"], "planning")
        self.assertEqual(revised["comments"][0]["text"], "加上迁移步骤")
        with self.db:
            r = self.flow.planned(revised["id"], revised["revision"], "产品方案 v2", "架构设计 v2")
        self.assertEqual([d["version"] for d in r["docs"]], [1, 1, 2, 2])
        self.assertEqual(r["docs"][0]["text"], "产品方案")
        for hosts in ([], self.hosts[:-1], self.hosts * 2, [None], self.hosts + [self.state["hosts"][0]["id"]]):
            with self.assertRaises(ValueError):
                self.request("develop", r, hosts=hosts)
        for url in ("javascript:void(0)", "https://user:pw@example.com", "https://example.com/?access_token=abc", "https://a:90000",
                    "http:\\example.com", "https://foo\nexample", "file:///x"):
            with self.assertRaises(ValueError):
                self.request("develop", r, hosts=self.hosts, testUrl=url)

    def test_pending_feedback_and_testing_redeployment(self):
        r = self.develop()
        self.assertEqual(r["testUrl"], "https://test.example.com/a?x=1")
        pending = self.request("comment", r, stage="dev", text="加上名称")["active"]
        self.assertTrue(pending["pending"])
        self.assertEqual(pending["revision"], r["revision"])
        with self.assertRaises(ValueError):
            self.request("comment", r, stage="dev", text="加上名称")
        deploying = self.deploy(r)
        self.request("comment", deploying, stage="test", text="检查空结果")
        with self.assertRaises(IssueConflict):
            self.flow.tested(r["id"], "异步过期的任务")
        again = self.finish_test(deploying)
        self.assertEqual(again["status"], "coding")
        self.assertEqual(len(again["comments"]), 2)
        self.assertFalse(again["pending"])
        r = self.finish_test(self.deploy(again))
        self.assertEqual(r["status"], "testing")
        self.assertEqual(self.issue(r["issues"][0]["id"])["status"], "testing")
        self.assertNotEqual(deploying["version"], r["version"])
        with self.assertRaises(IssueConflict):
            self.finish_test(deploying)
        accepted = self.request("accept", r)["active"]
        self.assertTrue(self.flow.accepted(self.aid, r["version"], self.state))
        again = self.request("comment", accepted, stage="test", text="补充场景")["active"]
        self.assertFalse(self.flow.accepted(self.aid, r["version"]))
        self.assertEqual(self.issue(r["issues"][0]["id"])["status"], "developing")
        self.assertEqual(again["status"], "coding")
        self.assertEqual(self.finish_test(self.deploy(again))["status"], "testing")

    def test_deployment_evidence_and_publication(self):
        r = self.finish_test(self.deploy(self.develop()))
        baseline = copy.deepcopy(self.state)
        with self.assertRaises(ValueError):
            self.flow.published(self.aid, r["version"], "1.3")
        for change in [dict(health="down"), dict(checked=1), dict(digest="bad"),
                       dict(config="C99"), dict(observed="another")]:
            self.state = copy.deepcopy(baseline)
            m.test_instances(self.state, self.app)[0].update(change)
            with self.assertRaises(ValueError):
                self.request("accept", r)
        self.state = copy.deepcopy(baseline)
        self.state["jobs"][0]["status"] = "failed"
        with self.assertRaises(ValueError):
            self.request("accept", r)
        self.state = copy.deepcopy(baseline)
        accepted = self.request("accept", r)["active"]
        self.assertEqual(baseline, self.state)
        self.assertFalse(self.flow.accepted(self.other, r["version"]))
        self.assertFalse(self.flow.accepted(self.aid, "wrong"))
        self.assertTrue(self.flow.accepted(self.aid, r["version"], self.state))
        self.state["apps"][0]["configs"]["test"][-1]["c"] = "C33"
        self.assertFalse(self.flow.accepted(self.aid, r["version"], self.state))
        self.state = baseline
        with self.db:
            self.flow.published(self.aid, r["version"], "1.3")
        view = self.request("history", accepted)
        self.assertEqual(view["archive"]["status"], "published")
        self.assertEqual(view["archive"]["release"], "1.3")
        self.assertEqual(view["archive"]["docs"], accepted["docs"])
        self.assertIsNone(view["active"])
        self.assertFalse(view["inFlowIds"])
        i = r["issues"][0]["id"]
        self.assertEqual(self.issue(i)["status"], "published")
        with self.assertRaises(ValueError):
            self.request("pool", ids=[i])
        with self.assertRaises(ValueError):
            self.request("history", accepted, app=self.other)

    def test_recovery_retry_and_late_callbacks(self):
        r = self.start()
        with self.db:
            self.flow.recover()
            self.flow.recover()
        failed = self.request("view")["active"]
        iid = r["issues"][0]["id"]
        self.assertEqual(self.issue(iid)["status"], "designing")
        self.assertEqual(failed["failedStage"], "planning")
        retry = self.request("retry", failed)["active"]
        with self.assertRaises(IssueConflict):
            self.review(r)
        r = self.request("develop", self.review(retry), hosts=self.hosts)["active"]
        with self.db:
            failed = self.flow.fail(r["id"], r["revision"], "开发失败")
        retry = self.request("retry", failed)["active"]
        self.assertFalse(retry["retryDeployment"])
        self.assertEqual(self.issue(iid)["status"], "developing")
        deploying = self.deploy(retry)
        self.request("comment", deploying, stage="test", text="部署过程中收到的反馈")
        with self.db:
            failed = self.flow.fail(deploying["id"], deploying["revision"], "测试部署失败")
        retry = self.request("retry", failed, hosts=self.hosts, testUrl="http://example.test")["active"]
        self.assertTrue(retry["retryDeployment"])
        self.assertEqual(self.issue(iid)["status"], "testing")
        self.assertTrue(retry["pending"])
        self.assertEqual(retry["testUrl"], "http://example.test")
        self.assertEqual(retry["version"], deploying["version"])
        with self.assertRaises(IssueConflict):
            self.finish_test(deploying)
        rerun = self.finish_test(self.deploy(retry))
        self.assertEqual(rerun["status"], "coding")
        self.assertFalse(rerun["pending"])
        self.assertEqual(self.issue(iid)["status"], "developing")

    def test_feedback_can_fix_failed_tests_instead_of_replaying_the_same_snapshot(self):
        deploying = self.deploy(self.develop())
        self.request("comment", deploying, stage="test", text="检查空结果")
        with self.db:
            failed = self.flow.fail(deploying["id"], deploying["revision"], "自动检查失败")
        corrected = self.request("comment", failed, stage="dev", text="修复空结果分支")["active"]
        self.assertEqual(corrected["status"], "coding")
        self.assertFalse(corrected["retryDeployment"])
        self.assertFalse(corrected["pending"])
        self.assertEqual([c["text"] for c in corrected["comments"]], ["检查空结果", "修复空结果分支"])
        self.assertEqual(self.finish_test(self.deploy(corrected))["status"], "testing")

    def test_legacy_issues_migrate_from_pool_and_batch_evidence_once(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.execute(ISSUE_SCHEMA.replace(str(STAGES), "('triage','doing','verify','done','closed')"))
        db.execute(self.db.execute("SELECT sql FROM sqlite_master WHERE name='issue_events'").fetchone()[0])
        Workflow(db)
        old = ["triage", "triage", "doing", "verify", "done", "done", "closed", "done", "doing"]
        expected = ["triage", "planning", "designing", "testing", "pending_release", "published",
                    "closed", "closed", "developing"]
        with db:
            for i, status in enumerate(old, 1):
                db.execute("""INSERT INTO issues VALUES
                    (?, 'trade', ?, 'feature', '导出', '运营', '导出', '', '', '', '下载', 'normal', '',
                     ?, 1, 1, 1, ?, 'hash')""", (i, str(i), status, str(uuid.uuid4())))
                db.execute("INSERT INTO issue_events VALUES (?,1,'admin',1,'create','',?,'','[]')", (i,status))
            db.execute("INSERT INTO flow_pool(app,issue) VALUES('2',2)")
            for i, status in [(3,"review"), (4,"testing"), (5,"accepted"), (6,"published"), (9,"failed")]:
                db.execute("""INSERT INTO flow_runs(id,app,ns,key,repo,branch,revision,created,updated,
                    status,members,failedStage) VALUES (?,?,'trade','key','repo','main',1,1,1,?,'[]',?)""",
                           (str(i),str(i),status,"coding" if status=="failed" else ""))
                db.execute("INSERT INTO flow_issues VALUES(?,?,'{}')", (str(i),i))
        for _ in range(2):
            IssueStore(db)
            self.assertEqual([r[0] for r in db.execute("SELECT status FROM issues ORDER BY id")], expected)
            self.assertEqual(db.execute("SELECT count(*) FROM issue_events").fetchone()[0], 16)
            self.assertEqual(db.execute("PRAGMA foreign_keys").fetchone(), (1,))
            self.assertFalse(db.execute("PRAGMA foreign_key_check").fetchall())
            self.assertEqual(db.execute("SELECT count(*) FROM flow_issues").fetchone(), (5,))
        with self.assertRaises(sqlite3.IntegrityError), db:
            db.execute("UPDATE issues SET status='doing'")

    def test_schema_upgrade_persistence_and_atomic_journal(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "live.db"
            with sqlite3.connect(path) as db:
                self.db.backup(db)
            db.close()
            with sqlite3.connect(path) as db:
                self.db = db
                self.issues = IssueStore(db)
                self.flow = Workflow(db)
                r = self.start()
            db.close()
            with sqlite3.connect(path) as db:
                self.db = db
                self.flow = Workflow(db)
                self.assertEqual(self.request("view")["active"], r)
                db.execute("""CREATE TRIGGER reject_event BEFORE INSERT ON flow_events
                              BEGIN SELECT RAISE(ABORT, 'stop'); END""")
                with self.assertRaises(sqlite3.IntegrityError):
                    self.review(r)
                self.assertEqual(self.request("view")["active"], r)
                self.assertFalse(db.execute("PRAGMA foreign_key_check").fetchall())
            db.close()
