"""Space-scoped work items. The controller holds its SQLite writer lock for each request."""
import hashlib
import json
import re
import sqlite3
import time
import uuid

import model as m


STAGES = ("triage", "planning", "designing", "developing", "testing", "pending_release", "published", "closed")
MANUAL_MOVES = {"triage": ("closed",), "closed": ("triage",), "published": ("triage",)}
RUN_STAGES = {
    "planning": "designing", "review": "designing", "coding": "developing",
    "deploying": "testing", "testing": "testing", "accepted": "pending_release",
    "published": "published", "cancelled": "planning",
}
KINDS = ("feature", "bug")
PRIORITIES = ("low", "normal", "high", "urgent")
SUMMARY = "id, ns, kind, app, title, audience, version, priority, status, owner, updated, revision"
DETAIL = SUMMARY + ", wish, steps, actual, expected, created"
PAGE_SIZE = 25


class IssueConflict(ValueError):
    """A stale revision or a reused submission ID."""


def text(data, key, label, limit, required=False, multiline=False):
    value = data.get(key, "")
    m.require(isinstance(value, str) and not re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff]", value),
              label + "格式有误")
    value = value.strip()
    m.require(multiline or not re.search(r"[\n\r\t]", value), label + "请填写在一行内")
    m.require(not required or value, "请填写" + label)
    m.require(len(value) <= limit, f"{label}最多 {limit} 字")
    return value


def positive(value, label):
    m.require(type(value) is int and 0 < value <= 2**53 - 1, label + "无效")
    return value


def contents(data, app):
    kind = data.get("kind")
    priority = data.get("priority", "normal")
    m.require(kind in KINDS, "请选择需求或 Bug")
    m.require(priority in PRIORITIES, "请选择优先级")
    m.require("status" not in data, "研发状态由流程自动更新")
    bug = kind == "bug"
    value = dict(kind=kind, app=app, priority=priority,
                 title=text(data, "title", "标题", 100),
                 audience=text(data, "audience", "受影响的用户" if bug else "目标用户", 120, True),
                 wish=text(data, "wish", "希望实现的功能", 3000, not bug, True),
                 version=text(data, "version", "出现问题的版本号", 80, bug),
                 steps=text(data, "steps", "复现步骤", 3000, bug, True),
                 actual=text(data, "actual", "实际结果", 3000, bug, True),
                 expected=text(data, "expected", "期望结果", 3000, True, True),
                 owner=text(data, "owner", "负责人", 60))
    if bug:
        m.require(not value["wish"], "Bug 无需填写需求功能")
    else:
        m.require(not any(value[k] for k in ("version", "steps", "actual")), "需求无需填写 Bug 信息")
    if not value["title"]:
        first = value["actual" if bug else "wish"].splitlines()[0]
        value["title"] = first.replace("\t", " ")[:100].strip()
    return value


def run_stage(status, failed_stage="", retry_deployment=False):
    # A deployment-only retry temporarily runs via the coding worker, without new code.
    if status == "failed":
        status = failed_stage
    if status == "coding" and retry_deployment:
        status = "deploying"
    return RUN_STAGES[status]


def move_issues(db, ids, target, actor, note):
    """The caller owns the transaction for the workflow, its issues and their journals."""
    stamp = int(time.time())
    for iid in ids:
        before, revision = db.execute("SELECT status,revision FROM issues WHERE id=?", (iid,)).fetchone()
        if before == target:
            continue
        m.require(before not in ("closed", "published"), "请先重新打开已关闭或已上线的记录")
        changed = db.execute("UPDATE issues SET status=?,updated=?,revision=revision+1 WHERE id=? AND revision=?",
                             (target, stamp, iid, revision))
        if changed.rowcount != 1:
            raise IssueConflict("记录已更新，请刷新后核对修改")
        db.execute("""INSERT INTO issue_events(issue_id,revision,actor,time,action,before,after,note,fields)
                      VALUES(?,?,?,?,'move',?,?,?,'[]')""",
                   (iid, revision + 1, actor, stamp, before, target, note))


ISSUE_SCHEMA = f"""CREATE TABLE IF NOT EXISTS issues (
    id INTEGER PRIMARY KEY, ns TEXT NOT NULL, app TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('feature','bug')),
    title TEXT NOT NULL CHECK (length(title) BETWEEN 1 AND 100),
    audience TEXT NOT NULL CHECK (length(audience) BETWEEN 1 AND 120),
    wish TEXT NOT NULL, version TEXT NOT NULL, steps TEXT NOT NULL, actual TEXT NOT NULL,
    expected TEXT NOT NULL CHECK (length(expected) BETWEEN 1 AND 3000),
    priority TEXT NOT NULL CHECK (priority IN ('low','normal','high','urgent')),
    owner TEXT NOT NULL CHECK (length(owner) <= 60),
    status TEXT NOT NULL CHECK (status IN {STAGES}),
    revision INTEGER NOT NULL CHECK (revision > 0),
    created INTEGER NOT NULL, updated INTEGER NOT NULL,
    request_id TEXT NOT NULL, request_hash TEXT NOT NULL, UNIQUE(ns, request_id),
    CHECK ((kind = 'feature' AND length(wish) BETWEEN 1 AND 3000
            AND version = '' AND steps = '' AND actual = '') OR
           (kind = 'bug' AND wish = '' AND length(version) BETWEEN 1 AND 80
            AND length(steps) BETWEEN 1 AND 3000 AND length(actual) BETWEEN 1 AND 3000))
)"""


def upgrade_issues(db):
    # SQLite requires a table rebuild to widen the status CHECK. Resolve the old
    # "done" from the actual batch: it used to mean acceptance, not publication.
    tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    pooled = {r[0] for r in db.execute("SELECT issue FROM flow_pool")} if "flow_pool" in tables else set()
    active, published = {}, set()
    if {"flow_runs", "flow_issues"} <= tables:
        for iid, status, failed, retry in db.execute("""SELECT f.issue,r.status,r.failedStage,r.retryDeployment
                FROM flow_issues f JOIN flow_runs r ON f.run=r.id WHERE r.status!='cancelled'"""):
            if status == "published":
                published.add(iid)
            else:
                active[iid] = run_stage(status, failed, retry)

    db.execute(ISSUE_SCHEMA.replace("IF NOT EXISTS issues", "issues_next"))
    cur = db.cursor()
    cur.row_factory = sqlite3.Row
    stamp = int(time.time())
    for row in cur.execute("SELECT * FROM issues"):
        item = dict(row)
        iid, old = item["id"], item["status"]
        target = active.get(iid)
        if not target:
            if iid in pooled:
                target = "planning"
            elif old == "done" and iid in published:
                target = "published"
            else:
                # Keep archived standalone items out of the backlog without claiming a release.
                target = "closed" if old in ("done", "closed") else "triage"
        if target != old:
            item.update(status=target, revision=item["revision"] + 1, updated=stamp)
            db.execute("""INSERT INTO issue_events(issue_id,revision,actor,time,action,before,after,note,fields)
                          VALUES(?,?,'系统',?,'move',?,?,'按已有研发记录同步状态','[]')""",
                       (iid, item["revision"], stamp, old, target))
        db.execute("""INSERT INTO issues_next (id,ns,app,kind,title,audience,wish,version,steps,actual,expected,
                      priority,owner,status,revision,created,updated,request_id,request_hash)
                      VALUES (:id,:ns,:app,:kind,:title,:audience,:wish,:version,:steps,:actual,:expected,
                      :priority,:owner,:status,:revision,:created,:updated,:request_id,:request_hash)""", item)
    db.execute("DROP TABLE issues")
    db.execute("ALTER TABLE issues_next RENAME TO issues")
    m.require(not db.execute("PRAGMA foreign_key_check").fetchone(), "需求关联校验失败，已撤销升级")


class IssueStore:
    def __init__(self, db):
        self.db = db
        previous = db.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='issues'").fetchone()
        upgrade = previous and "'doing'" in previous[0]
        db.execute("PRAGMA foreign_keys = OFF" if upgrade else "PRAGMA foreign_keys = ON")
        try:
            with db:
                db.execute("BEGIN")
                db.execute(ISSUE_SCHEMA)
                db.execute("""CREATE TABLE IF NOT EXISTS issue_events (
                    issue_id INTEGER NOT NULL REFERENCES issues(id), revision INTEGER NOT NULL,
                    actor TEXT NOT NULL, time INTEGER NOT NULL,
                    action TEXT NOT NULL CHECK (action IN ('create','edit','move')),
                    before TEXT NOT NULL, after TEXT NOT NULL, note TEXT NOT NULL, fields TEXT NOT NULL,
                    PRIMARY KEY (issue_id, revision)
                )""")
                if upgrade:
                    upgrade_issues(db)
                db.execute("CREATE INDEX IF NOT EXISTS issues_recent ON issues(ns, updated DESC, id DESC)")
                db.execute("CREATE INDEX IF NOT EXISTS issues_status ON issues(ns, status, updated DESC, id DESC)")
                db.execute("CREATE INDEX IF NOT EXISTS issues_app ON issues(ns, app, updated DESC, id DESC)")
        finally:
            db.execute("PRAGMA foreign_keys = ON")

    def request(self, state, data, actor):
        action = data.get("action")
        m.require(action in ("list", "get", "create", "edit", "move"), "未知的需求操作")
        ns = m.field(data, "ns", m.NAME)
        m.one(state["namespaces"], ns)
        app = text(data, "app", "应用", 100)
        if app:
            m.require(m.one(state["apps"], app)["ns"] == ns, "应用与当前空间不一致")
        # Preserve the tuple results of the controller's shared connection.
        cur = self.db.cursor()
        cur.row_factory = sqlite3.Row
        if action == "list":
            return self.list_page(cur, ns, app, data)
        if action == "create":
            issue_id = self.create(cur, ns, contents(data, app), data, actor)
        else:
            issue_id = positive(data.get("id"), "编号")
            if action != "get":
                self.update(cur, ns, issue_id, app, data, actor)
        item = self.find(cur, ns, issue_id)
        events = cur.execute("""SELECT revision, actor, time, action, before, after, note, fields
            FROM issue_events WHERE issue_id=? ORDER BY revision DESC""", (issue_id,))
        item["events"] = [dict(event, fields=json.loads(event["fields"])) for event in events]
        return item

    @staticmethod
    def find(cur, ns, issue_id):
        row = cur.execute(f"SELECT {DETAIL} FROM issues WHERE ns=? AND id=?", (ns, issue_id)).fetchone()
        m.require(row, "当前空间中找不到该记录")
        return dict(row)

    @staticmethod
    def list_page(cur, ns, app, data):
        page = positive(data.get("page", 1), "页码")
        status = data.get("status", "")
        m.require(isinstance(status, str) and (status == "" or status in STAGES), "请检查状态")
        where = "ns=?"
        args = [ns]
        if app:
            where += " AND app=?"
            args.append(app)
        for field, options in (("kind", KINDS), ("priority", PRIORITIES)):
            value = data.get(field, "")
            m.require(value == "" or value in options, "请检查筛选条件")
            if value:
                where += f" AND {field}=?"
                args.append(value)
        query = text(data, "q", "搜索内容", 120)
        if query:
            # Literal substring matching keeps % and _ useful when searching error messages.
            fields = ("title", "audience", "wish", "version", "steps", "actual", "expected", "owner")
            terms = [f"instr(lower({field}), lower(?))" for field in fields]
            args.extend([query] * len(fields))
            if re.fullmatch(r"#?[0-9]{1,16}", query):
                terms.append("id=?")
                args.append(int(query.lstrip("#")))
            where += " AND (" + " OR ".join(terms) + ")"
        counts = dict.fromkeys(STAGES, 0)
        counts.update(cur.execute(f"SELECT status, count(*) FROM issues WHERE {where} GROUP BY status", args))
        counts["all"] = sum(counts.values())
        total = counts[status or "all"]
        page = min(page, max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE))
        if status:
            where += " AND status=?"
            args.append(status)
        rows = cur.execute(f"SELECT {SUMMARY} FROM issues WHERE {where} ORDER BY updated DESC, id DESC "
                           "LIMIT ? OFFSET ?", args + [PAGE_SIZE, (page - 1) * PAGE_SIZE])
        return dict(rows=[dict(row) for row in rows], total=total, page=page, counts=counts)

    @staticmethod
    def create(cur, ns, value, data, actor):
        request_id = m.field(data, "requestId", r"[0-9a-fA-F-]{32,36}")
        try:
            request_id = str(uuid.UUID(request_id))
        except ValueError:
            raise ValueError("提交标识无效，请重新打开表单") from None
        # Compare against the original payload, even when the item has since been edited.
        digest = hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()
        old = cur.execute("SELECT id, request_hash FROM issues WHERE ns=? AND request_id=?",
                          (ns, request_id)).fetchone()
        if old:
            if old["request_hash"] != digest:
                raise IssueConflict(f"此前已提交为 #{old['id']}，请打开该记录核对")
            return old["id"]
        now = int(time.time())
        cur.execute("""INSERT INTO issues (ns, kind, app, title, audience, wish, version, steps, actual,
            expected, priority, owner, status, revision, created, updated, request_id, request_hash)
            VALUES (:ns, :kind, :app, :title, :audience, :wish, :version, :steps, :actual,
                    :expected, :priority, :owner, 'triage', 1, :now, :now, :request_id, :digest)""",
                    dict(value, ns=ns, now=now, request_id=request_id, digest=digest))
        issue_id = cur.lastrowid
        cur.execute("""INSERT INTO issue_events (issue_id, revision, actor, time, action, before, after, note, fields)
            VALUES (?, 1, ?, ?, 'create', '', 'triage', '', '[]')""", (issue_id, actor, now))
        return issue_id

    def update(self, cur, ns, issue_id, app, data, actor):
        old = self.find(cur, ns, issue_id)
        revision = positive(data.get("revision"), "记录修订号")
        if revision != old["revision"]:
            raise IssueConflict("记录已更新，请刷新后核对修改")
        before = after = old["status"]
        note, fields = "", []
        if data["action"] == "move":
            after = data.get("status")
            m.require(after in MANUAL_MOVES.get(before, ()), "研发状态由流程自动更新，只能关闭待评估记录或重新打开已关闭、已上线的记录")
            note = text(data, "note", "说明", 1000, multiline=True)
            changes = dict(status=after)
        else:
            m.require(data.get("kind") == old["kind"], "不能更改记录类型")
            value = contents(data, app)
            changes = {k: v for k, v in value.items() if old[k] != v}
            if not changes:
                return
            fields = list(changes)
        now = int(time.time())
        # Column names only come from contents() or the fixed status change above.
        assignments = ", ".join(f"{key}=?" for key in changes)
        cur.execute(f"UPDATE issues SET {assignments}, updated=?, revision=revision+1 "
                    "WHERE ns=? AND id=? AND revision=?", (*changes.values(), now, ns, issue_id, revision))
        if cur.rowcount != 1:
            raise IssueConflict("记录已更新，请刷新后核对修改")
        cur.execute("""INSERT INTO issue_events (issue_id, revision, actor, time, action, before, after, note, fields)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (issue_id, revision + 1, actor, now, data["action"], before, after, note, json.dumps(fields)))
