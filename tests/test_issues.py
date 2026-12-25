from concurrent.futures import ThreadPoolExecutor
import io
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import Mock, patch
import uuid

import auth
from controller import Controller
from issue_store import IssueConflict
from server import Handler


FEATURE = dict(kind="feature", audience="订单运营", wish="按月导出订单\n保留订单号", expected="文件中仅有当月订单")
BUG = dict(kind="bug", audience="仓库管理员", version="1.2.0-beta.1", steps="1. 打开订单\n2. 点击打印",
           actual="打印机无响应", expected="打印一份发货单")


def create(fields=FEATURE, **changes):
    data = dict(fields, ns="trade", action="create", requestId=str(uuid.uuid4()))
    return dict(data, **changes)


class IssueTests(unittest.TestCase):
    def setUp(self):
        self.ctrl = Controller(":memory:")
        self.addCleanup(self.ctrl.db.close)
        self.app = self.ctrl.read()["apps"][0]["id"]
        self.issue = self.ctrl.issues

    def test_quick_capture_and_edit_independent_of_deployment_state(self):
        before = self.ctrl.read()
        item = self.issue(create())
        self.assertEqual(item["title"], "按月导出订单")
        self.assertEqual((item["priority"], item["status"], item["revision"]), ("normal", "triage", 1))
        bug = self.issue(create(BUG, app=self.app, actual="无响应" * 40, priority="urgent"))
        self.assertEqual(bug["title"], ("无响应" * 40)[:100])
        self.assertEqual(bug["version"], BUG["version"])
        self.assertNotIn("request_id", bug)
        self.assertNotIn("request_hash", bug)
        edit = dict(BUG, ns="trade", action="edit", id=bug["id"], revision=1, app=self.app,
                    owner="陈工", priority="urgent", title="打印发货单后无响应")
        updated = self.issue(edit)
        self.assertEqual(updated["revision"], 2)
        self.assertEqual([e["action"] for e in updated["events"]], ["edit", "create"])
        self.assertCountEqual(updated["events"][0]["fields"], ["actual", "owner", "title"])
        self.assertEqual(self.issue(dict(edit, revision=2)), updated)
        self.assertEqual(self.ctrl.read(), before)
        self.assertNotIn(BUG["steps"], str(self.ctrl.view()))

    def test_validation_and_scope(self):
        for template, required in [(FEATURE, ["audience", "wish", "expected"]),
                                   (BUG, ["audience", "version", "steps", "actual", "expected"])]:
            for field in required:
                for invalid in (" \n ", None, 4, "x" * 3001):
                    with self.subTest(field=field), self.assertRaises(ValueError):
                        self.issue(create(template, **{field: invalid}))
        for fields in (dict(kind="other"), dict(title="x"*101), dict(audience="x"*121),
                       dict(title="a\nb"), dict(wish="x\x00y"), dict(owner="x"*61), dict(status="done"),
                       dict(priority="1"), dict(version="1"), dict(app="missing"), dict(ns="missing"),
                       dict(ns="ops", app=self.app), dict(requestId="wrong"), dict(action="delete")):
            with self.assertRaises(ValueError):
                self.issue(create(**fields))
        for fields in (dict(wish="old form data"), dict(version="x"*81)):
            with self.assertRaises(ValueError):
                self.issue(create(BUG, **fields))
        item = self.issue(create(ns="ops"))
        other = dict(id=item["id"], ns="trade", revision=1)
        self.assertEqual(self.issue(dict(ns="trade", action="list"))["total"], 0)
        for action in ("get", "edit", "move"):
            with self.assertRaisesRegex(ValueError, "找不到"):
                self.issue(dict(other, action=action))
        with self.assertRaises(ValueError):
            self.issue(dict(BUG, ns="ops", id=item["id"], revision=1, action="edit"))
        with self.assertRaises(ValueError):
            self.issue(dict(ns="ops", action="list", app=self.app))
        for value in (True, 0, -1, 1.5, "1", 2**64):
            with self.assertRaises(ValueError):
                self.issue(dict(ns="ops", action="get", id=value))
            with self.assertRaises(ValueError):
                self.issue(dict(ns="ops", action="list", page=value))

    def test_transitions_and_stale_edits(self):
        item = self.issue(create())
        move = dict(action="move", ns="trade", id=item["id"], revision=1, note="核对过打印记录")
        for status in ("planning", "designing", "developing", "testing", "pending_release", "published",
                       "doing", "verify", "done", "triage"):
            with self.assertRaises(ValueError):
                self.issue(dict(move, status=status))
        with self.assertRaises(ValueError):
            self.issue(dict(move, status="closed", note="x"*1001))
        for status in ("closed", "triage"):
            previous = item
            item = self.issue(dict(move, revision=previous["revision"], status=status))
            event = item["events"][0]
            self.assertEqual((event["before"], event["after"], event["note"]),
                             (previous["status"], status, move["note"]))
            self.assertEqual(item["revision"], previous["revision"] + 1)
        with self.assertRaises(IssueConflict):
            self.issue(dict(FEATURE, ns="trade", action="edit", id=item["id"], revision=1, title="过期"))
        self.assertEqual(self.issue(dict(ns="trade", action="get", id=item["id"])), item)

    def test_idempotent_create_and_concurrent_update(self):
        data = create()
        with ThreadPoolExecutor(max_workers=6) as pool:
            items = list(pool.map(self.issue, [data] * 6))
            self.assertTrue(all(i == items[0] for i in items))
            self.assertEqual(self.issue(dict(action="list", ns="trade"))["total"], 1)
            move = dict(action="move", ns="trade", id=items[0]["id"], revision=1)
            futures = [pool.submit(self.issue, dict(move, status="closed", note=note)) for note in ("重复", "取消")]
            self.assertEqual(sum(isinstance(f.exception(), IssueConflict) for f in futures), 1)
        replay = self.issue(data)
        self.assertEqual(replay["revision"], 2)
        self.assertEqual(len(replay["events"]), 2)
        with self.assertRaises(IssueConflict):
            self.issue(dict(data, title="同一提交标识内容不同"))

    def test_filters_counts_literal_search_and_pagination(self):
        with patch("issue_store.time.time", return_value=1800000000):
            items = [self.issue(create(title=f"订单 {n}")) for n in range(26)]
        bug = self.issue(create(BUG, priority="high", app=self.app, owner="Sam", title="等待进度 10%_"))
        self.issue(dict(ns="trade", id=bug["id"], action="move", revision=1, status="closed"))
        listing = dict(ns="trade", action="list", app="", kind="", q="", status="", priority="")
        page = self.issue(dict(listing, kind="feature"))
        self.assertEqual(page["total"], 26)
        self.assertEqual([i["id"] for i in page["rows"]], [i["id"] for i in items[:0:-1]])
        self.assertNotIn("wish", page["rows"][0])
        end = self.issue(dict(listing, kind="feature", page=99))
        self.assertEqual((end["page"], len(end["rows"]), end["rows"][0]["id"]), (2, 1, items[0]["id"]))
        for q in ("#"+str(bug["id"]), "SAM", "beta", "%_", "发货单", "点击打印", "仓库", "打印机"):
            found = self.issue(dict(listing, q=q))
            self.assertEqual([x["id"] for x in found["rows"]], [bug["id"]])
        counts = self.issue(dict(listing, status="triage", app=self.app, priority="high", kind="bug"))
        self.assertEqual(counts["total"], 0)
        self.assertEqual(counts["counts"], dict(all=1, triage=0, planning=0, designing=0,
                                                developing=0, testing=0, pending_release=0, published=0, closed=1))
        self.assertEqual(self.issue(dict(listing, q="' OR 1=1 --"))["total"], 0)
        for bad in (dict(status=[]), dict(priority="other"), dict(q="z"*121), dict(kind="all")):
            with self.assertRaises(ValueError):
                self.issue(dict(listing, **bad))

    def test_failed_audit_insert_rolls_back_and_database_enforces_constraints(self):
        item = self.issue(create())
        db = self.ctrl.db
        with self.assertRaises(sqlite3.IntegrityError), db:
            db.execute("UPDATE issues SET wish=''")
        with self.assertRaises(sqlite3.IntegrityError), db:
            db.execute("DELETE FROM issues")
        db.execute("""CREATE TRIGGER fail_event BEFORE INSERT ON issue_events
                      BEGIN SELECT RAISE(ABORT, 'test'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            self.issue(create(BUG))
        with self.assertRaises(sqlite3.IntegrityError):
            self.issue(dict(action="move", ns="trade", id=item["id"], revision=1, status="closed"))
        self.assertEqual(self.issue(dict(action="get", ns="trade", id=item["id"])), item)
        self.assertEqual(self.issue(dict(action="list", ns="trade"))["total"], 1)

    def test_upgrade_existing_database_and_restart(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "demo.db"
            db = sqlite3.connect(path)
            before = self.ctrl.read()
            with db:
                db.execute("CREATE TABLE state (id INTEGER PRIMARY KEY, data TEXT NOT NULL)")
                db.execute("INSERT INTO state VALUES (1, ?)", (json.dumps(before),))
            db.close()
            first = Controller(path)
            try:
                item = first.issues(create(BUG, app=self.app))
            finally:
                first.db.close()
            again = Controller(path)
            try:
                self.assertEqual(again.read()["apps"], before["apps"])
                self.assertEqual(again.issues(dict(ns="trade", action="get", id=item["id"])), item)
            finally:
                again.db.close()

    @patch.object(Handler, "log_message")
    def test_http_auth_origin_actor_and_conflict(self, _):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "admin.json"
            path.write_text(json.dumps(auth.record("test-only-password")))
            server = Mock(public_host="ops.example.test", admin=auth.Admin(path), ctrl=self.ctrl, server_port=8790)
        origin = "https://" + server.public_host
        token = server.admin.authenticate(dict(user="admin", password="test-only-password"), origin)
        cookie = auth.set_cookie(token, True).split(";")[0]

        def post(data, **headers):
            body = json.dumps(data).encode()
            base = {"Host":server.public_host, "Origin":origin, "X-Forwarded-Proto":"https", "Cookie":cookie,
                    "Content-Type":"application/json", "X-Cloudship":"console", "Content-Length":len(body)}
            base.update(headers)
            lines = ["POST /api/issues HTTP/1.1"] + [f"{k}: {v}" for k,v in base.items()]
            request = Mock()
            request.makefile.return_value = io.BytesIO(("\r\n".join(lines) + "\r\n\r\n").encode() + body)
            Handler(request, ("127.0.0.1", 0), server)
            raw = b"".join(c.args[0] for c in request.sendall.call_args_list)
            head, _, result = raw.partition(b"\r\n\r\n")
            return int(head.split()[1]), json.loads(result)

        data = create(actor="伪造",app=self.app)
        for request in (data, dict(action="list", ns="trade")):
            self.assertEqual(post(request, Cookie="")[0], 401)
            self.assertEqual(post(request, Origin="https://other.example.test")[0], 403)
            self.assertEqual(post(request, **{"X-Cloudship":""})[0], 403)
            self.assertEqual(post(request, **{"Content-Type":"text/plain"})[0], 403)
        status, item = post(data)
        self.assertEqual(status, 200)
        self.assertEqual(item["events"][0]["actor"], "admin")
        self.assertEqual(post(dict(data, title="重复"))[0], 409)
        self.assertEqual(post(dict(action="move", ns="trade",app=self.app,id=item["id"], revision=5, status="doing"))[0], 409)
        self.assertEqual(post(create(audience=""))[0], 400)
        server.admin.logout(token)
        self.assertEqual(post(data)[0], 401)
