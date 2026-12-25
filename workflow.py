"""Application delivery workflow. The controller owns the lock and the transaction.

Approval actions come from request(). Only the worker may deliver results through
the separate callback methods. Active revisions and deployment jobs fence off
late callbacks. No workflow data or CLI output lives in the global state blob.
"""
import json
import sqlite3
import time
from urllib.parse import parse_qsl, urlsplit

import model as m
from issue_store import DETAIL, IssueConflict, move_issues, positive, run_stage, text
from model import require


ROLES = dict(product="产品经理", ui="UI 设计师", ux="UX 设计师", architect="架构师",
             developer="研发工程师", qa="测试工程师")
ASSIGNMENTS = dict(product=["product", "ui", "ux"], tech=["architect", "developer", "qa"],
                   dev=["developer", "architect"], test=["qa", "developer"], release=["architect", "qa"])
RUNNING = ("planning", "coding", "deploying")
ARCHIVE = ("published", "cancelled")
ACTIVE = "status NOT IN ('published','cancelled')"
DOC_LIMIT = 120000
REPORT_LIMIT = 64000

# JSON is used for immutable input snapshots. Mutable entities, unique constraints
# and append-only version histories remain independently indexed.
SCHEMA = (
    """CREATE TABLE IF NOT EXISTS flow_members (
        ns TEXT NOT NULL, role TEXT NOT NULL, engine TEXT NOT NULL, name TEXT NOT NULL,
        PRIMARY KEY(ns,role))""",
    """CREATE TABLE IF NOT EXISTS flow_pool (
        id INTEGER PRIMARY KEY, app TEXT NOT NULL, issue INTEGER NOT NULL UNIQUE REFERENCES issues(id))""",
    "CREATE INDEX IF NOT EXISTS flow_pool_app ON flow_pool(app,id)",
    """CREATE TABLE IF NOT EXISTS flow_runs (
        id TEXT PRIMARY KEY, app TEXT NOT NULL, ns TEXT NOT NULL, key TEXT NOT NULL,
        repo TEXT NOT NULL, branch TEXT NOT NULL,
        revision INTEGER NOT NULL CHECK(revision > 0), created INTEGER NOT NULL, updated INTEGER NOT NULL,
        status TEXT NOT NULL CHECK(status IN ('planning','review','coding','deploying','testing',
                                              'accepted','failed','published','cancelled')),
        members TEXT NOT NULL, hosts TEXT NOT NULL DEFAULT '[]', testUrl TEXT NOT NULL DEFAULT '',
        job TEXT NOT NULL DEFAULT '', version TEXT NOT NULL DEFAULT '', release TEXT NOT NULL DEFAULT '',
        report TEXT NOT NULL DEFAULT '', error TEXT NOT NULL DEFAULT '', failedStage TEXT NOT NULL DEFAULT '',
        retryDeployment INTEGER NOT NULL DEFAULT 0, acceptedDigest TEXT NOT NULL DEFAULT '',
        acceptedConfig TEXT NOT NULL DEFAULT '')""",
    f"CREATE UNIQUE INDEX IF NOT EXISTS flow_active_app ON flow_runs(app) WHERE {ACTIVE}",
    "CREATE INDEX IF NOT EXISTS flow_history ON flow_runs(app,created DESC)",
    """CREATE TABLE IF NOT EXISTS flow_issues (
        run TEXT NOT NULL REFERENCES flow_runs(id), issue INTEGER NOT NULL REFERENCES issues(id),
        snapshot TEXT NOT NULL, PRIMARY KEY(run,issue))""",
    "CREATE INDEX IF NOT EXISTS flow_issue_lookup ON flow_issues(issue,run)",
    """CREATE TABLE IF NOT EXISTS flow_docs (
        run TEXT NOT NULL REFERENCES flow_runs(id), stage TEXT NOT NULL CHECK(stage IN ('product','tech')),
        version INTEGER NOT NULL CHECK(version > 0), text TEXT NOT NULL, time INTEGER NOT NULL,
        PRIMARY KEY(run,stage,version))""",
    """CREATE TABLE IF NOT EXISTS flow_comments (
        id INTEGER PRIMARY KEY, run TEXT NOT NULL REFERENCES flow_runs(id),
        stage TEXT NOT NULL CHECK(stage IN ('product','tech','dev','test')),
        text TEXT NOT NULL, actor TEXT NOT NULL, time INTEGER NOT NULL, revision INTEGER NOT NULL,
        pending INTEGER NOT NULL CHECK(pending IN (0,1)))""",
    "CREATE INDEX IF NOT EXISTS flow_comment_run ON flow_comments(run,id)",
    """CREATE TABLE IF NOT EXISTS flow_events (
        run TEXT NOT NULL REFERENCES flow_runs(id), revision INTEGER NOT NULL,
        status TEXT NOT NULL, actor TEXT NOT NULL, time INTEGER NOT NULL, note TEXT NOT NULL,
        job TEXT NOT NULL, version TEXT NOT NULL, PRIMARY KEY(run,revision))""",
)


def now():
    return int(time.time())


def encode(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


def test_url(data):
    url = text(data, "testUrl", "测试地址", 2048)
    if not url:
        return ""
    try:
        parts = urlsplit(url)
        private_keys = {"password", "passwd", "token", "accesstoken", "refreshtoken", "apikey", "secret",
                        "session", "sessionid", "auth", "authorization", "signature", "xamzsignature"}
        query_keys = {key.lower().replace("-", "").replace("_", "") for key, _ in
                      parse_qsl(parts.query, keep_blank_values=True)}
        valid = (not query_keys.intersection(private_keys) and parts.scheme in ("https", "http") and parts.hostname and
                 parts.username is None and parts.password is None and parts.port != 0 and
                 not any(c.isspace() or c == "\\" for c in url))
    except ValueError:
        valid = False
    require(valid, "请填写不含账号密码的 http 或 https 测试地址")
    return url


def test_hosts(state, app, hosts):
    require(not any(j.get("branchTest") and j["app"] == app["id"] and j["status"] == "running"
                    for j in state["jobs"]), "当前分支正在部署到测试环境，请等待完成")
    require(isinstance(hosts, list) and hosts and all(isinstance(h, str) for h in hosts)
            and len(hosts) == len(set(hosts)), "请选择可用的测试服务器")
    require({i["host"] for i in m.test_instances(state, app)}.issubset(hosts),
            "请包含应用现有的全部测试服务器，避免版本不一致")
    require(set(hosts).issubset(m.app_servers(state,app)["test"]), "请先将服务器添加到本应用的测试环境")
    for hid in hosts:
        m.target(state, app, "test", hid, "buildDeploy", "")
    return encode(hosts)


def verify_deployment(state, app, run):
    """Tie a human acceptance to the exact successful test build and observations."""
    job = m.one(state["jobs"], run["job"])
    hosts = set(run["hosts"])
    v = run["version"]
    config = app["configs"]["test"][-1]["c"]
    require(job["app"] == app["id"] and job["env"] == "test" and job["status"] == "success"
            and job["version"] == v == app["latest"] and hosts
            and {t["host"] for t in job["targets"]} == hosts and
            all(t["status"] == "success" and t["v"] == v and t["c"] == config for t in job["targets"]),
            "当前测试部署尚未全部成功，或已被新版本取代")
    tests = m.test_instances(state, app)
    require({i["host"] for i in tests} == hosts, "测试实例已变化，请重新部署")
    # Use the same health, digest, configuration and freshness gates as promotion.
    # promote inserts only into the versions list, so use a private copy of it.
    m.promote(state, dict(app, versions=list(app["versions"])), v, "", False)
    return m.version(app, v)["digest"], config


class Workflow:
    def __init__(self, db):
        self.db = db
        db.execute("PRAGMA foreign_keys = ON")
        for statement in SCHEMA:
            db.execute(statement)

    def _rows(self, sql, args=()):
        cur = self.db.cursor()
        cur.row_factory = sqlite3.Row
        return cur.execute(sql, args)

    def _members(self, ns):
        rows = self._rows("SELECT role, engine, name FROM flow_members WHERE ns=?", (ns,))
        members = {r["role"]: dict(r) for r in rows}
        return [members[r] for r in ROLES if r in members]

    def _team(self, ns, data, engines):
        action = data["action"]
        if action in ("member", "allMembers"):
            engine = text(data, "engine", "AI 引擎", 40, True)
            require(engine in engines and engine in ("codex", "claude", "antigravity", "demo"),
                    "该引擎未安装或已离线，请重新检测")
            if action == "member":
                role = text(data, "role", "角色", 32, True)
                require(role in ROLES, "请选择有效的研发角色")
                name = text(data, "name", "成员名称", 50) or ROLES[role]
                self.db.execute("""INSERT INTO flow_members(ns,role,engine,name) VALUES(?,?,?,?)
                    ON CONFLICT(ns,role) DO UPDATE SET engine=excluded.engine,name=excluded.name""",
                                (ns, role, engine, name))
            else:
                self.db.executemany("""INSERT INTO flow_members(ns,role,engine,name) VALUES(?,?,?,?)
                    ON CONFLICT(ns,role) DO NOTHING""", [(ns, r, engine, name) for r, name in ROLES.items()])
        return dict(members=self._members(ns), engines=engines, assignments=ASSIGNMENTS)

    @staticmethod
    def _ready(members, engines):
        require({m["role"] for m in members} == set(ROLES), "请在 AI 研发成员中补齐六种角色")
        missing = [ROLES[member["role"]] for member in members if member["engine"] not in engines]
        require(not missing, "、".join(missing) + "的引擎暂不可用，请检查连接或安装情况")

    def pooled(self, issue_id):
        return bool(self.db.execute("SELECT 1 FROM flow_pool WHERE issue=?", (issue_id,)).fetchone())

    def blocked(self, issue_id):
        return bool(self.db.execute(f"""SELECT 1 FROM flow_issues i JOIN flow_runs r ON r.id=i.run
            WHERE i.issue=? AND {ACTIVE}""", (issue_id,)).fetchone())

    def in_flow_ids(self, app_id):
        return [r[0] for r in self.db.execute(f"""SELECT issue FROM flow_pool WHERE app=?
            UNION SELECT issue FROM flow_issues i JOIN flow_runs r ON r.id=i.run
            WHERE r.app=? AND {ACTIVE}""", (app_id, app_id))]

    def _pool(self, ns, app):
        return [dict(r) for r in self._rows(f"""SELECT {DETAIL} FROM issues WHERE ns=? AND app=? AND
            id IN (SELECT issue FROM flow_pool WHERE app=?) ORDER BY id""", (ns, app, app))]

    def _change_pool(self, ns, app, data, actor):
        ids = data.get("ids")
        require(isinstance(ids, list) and ids, "请至少选择一条需求")
        for issue in ids:
            positive(issue, "需求编号")
        require(len(ids) == len(set(ids)), "需求编号重复")
        if data["action"] == "remove":
            for issue in ids:
                require(self.db.execute("DELETE FROM flow_pool WHERE app=? AND issue=?",
                                        (app, issue)).rowcount == 1, "该需求不在当前应用的开发池")
            move_issues(self.db, ids, "triage", actor, "移出开发池")
            return
        for issue in ids:
            row = self.db.execute("SELECT status FROM issues WHERE ns=? AND app=? AND id=?",
                                  (ns, app, issue)).fetchone()
            require(row, "需求不属于当前应用")
            require(not self.pooled(issue) and not self.blocked(issue), "所选需求已在开发池或正在研发")
            require(row[0] == "triage", "只可将待评估的记录加入开发池")
        self.db.executemany("INSERT INTO flow_pool(app,issue) VALUES(?,?)", [(app, i) for i in ids])
        move_issues(self.db, ids, "planning", actor, "加入开发池")

    def _active_id(self, app):
        row = self.db.execute(f"SELECT id FROM flow_runs WHERE app=? AND {ACTIVE}", (app,)).fetchone()
        return row[0] if row else None

    def test_reserved(self, app_id):
        """A batch owns the test environment from coding through acceptance and release."""
        row = self.db.execute(f"SELECT hosts FROM flow_runs WHERE app=? AND {ACTIVE}", (app_id,)).fetchone()
        return bool(row and json.loads(row[0]))

    def get_run(self, run_id):
        row = self._rows("SELECT * FROM flow_runs WHERE id=?", (run_id,)).fetchone()
        require(row, "研发批次不存在")
        result = dict(row)
        for field in ("members", "hosts"):
            result[field] = json.loads(result[field])
        result["retryDeployment"] = bool(result["retryDeployment"])
        result["assignments"] = ASSIGNMENTS
        result["issues"] = [json.loads(r[0]) for r in self.db.execute(
            "SELECT snapshot FROM flow_issues WHERE run=? ORDER BY issue", (run_id,))]
        result["docs"] = [dict(r) for r in self._rows("""SELECT stage,version,text,time FROM
                            flow_docs WHERE run=? ORDER BY version,stage""", (run_id,))]
        result["comments"] = [dict(r, pending=bool(r["pending"])) for r in self._rows(
            "SELECT id,stage,text,actor,time,revision,pending FROM flow_comments WHERE run=? ORDER BY id", (run_id,))]
        result["pending"] = any(c["pending"] for c in result["comments"])
        result["events"] = [dict(r) for r in self._rows("""SELECT revision,status,time,actor,note,job,version
                              FROM flow_events WHERE run=? ORDER BY revision""", (run_id,))]
        return result

    def _view(self, ns, app, team):
        active = self._active_id(app)
        history = self._rows("""SELECT id,app,ns,status,revision,created,updated,version,release,
            (SELECT count(*) FROM flow_issues WHERE run=r.id) AS count
            FROM flow_runs r WHERE ns=? AND app=? AND status IN ('published','cancelled')
            ORDER BY updated DESC,rowid DESC LIMIT 100""", (ns, app))
        return dict(team, pool=self._pool(ns, app), inFlowIds=self.in_flow_ids(app),
                    active=self.get_run(active) if active else None, history=[dict(r) for r in history])

    def _event(self, run_id, actor, note):
        self.db.execute("""INSERT INTO flow_events(run,revision,status,actor,time,note,job,version)
            SELECT id,revision,status,?,updated,?,job,version FROM flow_runs WHERE id=?""", (actor, note, run_id))
        status, failed, retry = self.db.execute(
            "SELECT status,failedStage,retryDeployment FROM flow_runs WHERE id=?", (run_id,)).fetchone()
        ids = [r[0] for r in self.db.execute("SELECT issue FROM flow_issues WHERE run=?", (run_id,))]
        move_issues(self.db, ids, run_stage(status, failed, retry), actor, note)

    def _start(self, app, members, actor):
        aid = app["id"]
        require(not self._active_id(aid), "当前应用已有研发批次，完成发布或取消后可开始下一批")
        pool = self._pool(app["ns"], aid)
        require(pool and all(i["status"] == "planning" for i in pool), "请检查并确认开发池中的需求")
        rid = m.identity()
        stamp = now()
        self.db.execute("""INSERT INTO flow_runs(id,app,ns,key,repo,branch,revision,created,updated,status,members)
                       VALUES(?,?,?,?,?,?,1,?,?,'planning',?)""",
                        (rid, aid, app["ns"], app["key"], app["src"]["repo"], app["src"]["branch"],
                         stamp, stamp, encode(members)))
        self.db.executemany("INSERT INTO flow_issues(run,issue,snapshot) VALUES(?,?,?)",
                            [(rid, issue["id"], encode(issue)) for issue in pool])
        self.db.execute("DELETE FROM flow_pool WHERE app=?", (aid,))
        self._event(rid, actor, "已确认开发池，开始设计方案 · " + rid)

    def _advance(self, run, target, actor, note, **values):
        # Column names here are fixed by the internal call sites, never by the request.
        updates = dict(status=target, updated=now(), error="", failedStage="", retryDeployment=0)
        updates.update(values)
        columns = ", ".join(f"{field}=?" for field in updates)
        result = self.db.execute(f"""UPDATE flow_runs SET {columns}, revision=revision+1
                                    WHERE id=? AND revision=? AND status=?""",
                                 (*updates.values(), run["id"], run["revision"], run["status"]))
        if result.rowcount != 1:
            raise IssueConflict("研发状态已变化，请刷新后核对")
        self._event(run["id"], actor, note)

    def _current(self, run_id, revision, allowed):
        run = self.get_run(run_id)
        if run["revision"] != positive(revision, "批次修订号") or run["status"] not in allowed:
            raise IssueConflict("研发状态已变化，请刷新后核对")
        return run

    def request(self, state, data, engines, actor="admin"):
        ns = m.field(data, "ns", m.NAME)
        m.one(state["namespaces"], ns)
        action = m.field(data, "action")
        team = self._team(ns, data, engines)
        if action in ("team", "member", "allMembers"):
            return team
        aid = m.field(data, "app")
        app = m.one(state["apps"], aid)
        require(app["ns"] == ns, "请先切换到应用所属空间")
        if action in ("pool", "remove"):
            self._change_pool(ns, aid, data, actor)
        elif action == "plan":
            self._ready(team["members"], engines)
            self._start(app, team["members"], actor)
        elif action == "history":
            rid = m.field(data, "run")
            require(self.db.execute("""SELECT 1 FROM flow_runs WHERE ns=? AND app=? AND id=?
                    AND status IN ('published','cancelled')""", (ns, aid, rid)).fetchone(), "研发记录不存在")
            return dict(self._view(ns, aid, team), archive=self.get_run(rid))
        elif action in ("develop", "accept", "comment", "cancel", "retry"):
            rid = m.field(data, "run")
            require(rid == self._active_id(aid), "当前应用没有该研发批次")
            run = self.get_run(rid)
            if run["revision"] != positive(data.get("revision"), "批次修订号"):
                raise IssueConflict("研发状态已变化，请刷新后核对")
            if run["status"] == "accepted":
                require(not any(j["app"] == aid and j["env"] == "prod" and j["status"] == "running"
                                for j in state["jobs"]), "正在发布正式版本，请等待发布结束")
            self._action(state, app, run, data, engines, actor)
        else:
            require(action == "view", "无效的研发操作")
        return self._view(ns, aid, team)

    def _action(self, state, app, run, data, engines, actor):
        rid, status = run["id"], run["status"]
        action = data["action"]
        if action == "cancel":
            require(status not in RUNNING, "请在当前任务结束后取消")
            self._advance(run, "cancelled", actor, "批次已取消，需求退回开发池")
            self.db.execute("""INSERT INTO flow_pool(app,issue) SELECT ?,issue FROM flow_issues WHERE run=?""",
                            (app["id"], rid))
            return
        if action == "accept":
            require(status == "testing" and not run["pending"], "请在最新测试部署完成并确认结果后验收")
            digest, config = verify_deployment(state, app, run)
            self._advance(run, "accepted", actor, "测试版本 " + run["version"] + " 已验收，等待正式发布",
                          acceptedDigest=digest, acceptedConfig=config)
            return
        if action == "comment" and status in ("coding", "deploying"):
            self._comment(run, data, actor, pending=True)
            return
        if not (action == "retry" and run["failedStage"] == "deploying"):
            self._ready(run["members"], engines)
        require(app["src"]["repo"] == run["repo"] and app["src"]["branch"] == run["branch"],
                "应用仓库或分支已调整，请恢复配置或取消后重新开始")
        if action == "develop":
            require(status == "review", "请先完成方案评审")
            self._advance(run, "coding", actor, "方案已确认，开始开发",
                          hosts=test_hosts(state, app, data.get("hosts")), testUrl=test_url(data))
        elif action == "retry":
            require(status == "failed", "此阶段无需重试")
            planning = run["failedStage"] == "planning"
            values = {}
            if not planning:
                values["hosts"] = test_hosts(state, app, data.get("hosts", run["hosts"]))
                if "testUrl" in data:
                    values["testUrl"] = test_url(data)
                values["retryDeployment"] = int(run["failedStage"] == "deploying" or run["retryDeployment"])
                # Reusing a finished build must not consume comments it did not contain.
                if not values["retryDeployment"]:
                    self._consume_pending(rid)
            self._advance(run, "planning" if planning else "coding", actor, "重试上一步", **values)
        elif action == "comment":
            require(status in ("review", "testing", "accepted", "failed"), "当前阶段不能提交修改意见")
            self._comment(run, data, actor, pending=False)
            if status == "review" or run["failedStage"] == "planning":
                self._advance(run, "planning", actor, "按评审意见修订方案")
            else:
                # A failed test can need new code, not a replay of the same bad snapshot.
                self._consume_pending(rid)
                self._advance(run, "coding", actor, "按反馈修改并重新测试", acceptedDigest="", acceptedConfig="")

    def _comment(self, run, data, actor, pending):
        stage = m.field(data, "stage")
        design = run["status"] == "review" or run["failedStage"] == "planning"
        allowed = ("product", "tech") if design else ("dev", "test")
        require(stage in allowed, "意见与当前阶段不匹配")
        value = text(data, "text", "修改意见", 4000, required=True, multiline=True)
        if pending:
            require(not any(c["pending"] and c["stage"] == stage and c["text"] == value for c in run["comments"]),
                    "相同意见已提交，等待本轮结束后处理")
        self.db.execute("""INSERT INTO flow_comments(run,stage,text,actor,time,revision,pending)
                        VALUES(?,?,?,?,?,?,?)""", (run["id"], stage, value, actor, now(), run["revision"], pending))

    def _consume_pending(self, rid):
        self.db.execute("UPDATE flow_comments SET pending=0 WHERE run=? AND pending=1", (rid,))

    def planned(self, run_id, revision, product, tech):
        run = self._current(run_id, revision, ("planning",))
        version = 1 + max((d["version"] for d in run["docs"]), default=0)
        inputs = {"product": product, "tech": tech}
        rows = [(run_id, stage, version, text(inputs, stage, "方案文档", DOC_LIMIT, True, True), now())
                for stage in inputs]
        self.db.executemany("INSERT INTO flow_docs(run,stage,version,text,time) VALUES(?,?,?,?,?)", rows)
        self._advance(run, "review", "AI", f"第 {version} 版产品与技术方案已生成")
        return self.get_run(run_id)

    def deploying(self, run_id, revision, job_id, version, report):
        run = self._current(run_id, revision, ("coding",))
        report = text({"report": report}, "report", "开发测试报告", REPORT_LIMIT, True, True)
        require(job_id and version, "请指定测试任务与版本")
        self._advance(run, "deploying", "AI", "开始自动测试并部署测试版本 " + version,
                      job=job_id, version=version, report=report)
        return self.get_run(run_id)

    def tested(self, run_id, job_id):
        run = self.get_run(run_id)
        if run["status"] != "deploying" or run["job"] != job_id:
            raise IssueConflict("本次回执不属于正在运行的测试部署")
        if run["pending"]:
            self._consume_pending(run_id)
            self._advance(run, "coding", "AI", "测试部署成功，继续处理本轮收到的反馈")
        else:
            self._advance(run, "testing", "AI", "测试部署成功，等待人工验收")
        return self.get_run(run_id)

    def fail(self, run_id, revision, error):
        run = self._current(run_id, revision, RUNNING)
        failed = "deploying" if run["retryDeployment"] else run["status"]
        reason = str(error)[:1000]
        self._advance(run, "failed", "系统", reason, failedStage=failed, error=reason)
        return self.get_run(run_id)

    def recover(self):
        for rid, rev in self.db.execute("""SELECT id,revision FROM flow_runs
                                         WHERE status IN ('planning','coding','deploying')""").fetchall():
            self.fail(rid, rev, "控制台已重启，请核对上一次任务后重试")

    def accepted(self, app_id, version, state=None):
        row = self.db.execute("""SELECT acceptedDigest,acceptedConfig FROM flow_runs
                WHERE app=? AND status='accepted' AND version=?""", (app_id, version)).fetchone()
        if not row:
            return False
        if state is None:
            return True
        app = m.one(state["apps"], app_id)
        return (version == app["latest"] and m.version(app, version)["digest"] == row[0] and
                app["configs"]["test"][-1]["c"] == row[1])

    def published(self, app_id, version, production):
        require(self.accepted(app_id, version), "未找到该测试版本的验收记录")
        run = self.get_run(self._active_id(app_id))
        require(production, "缺少正式版本")
        self._advance(run, "published", "系统", "正式版本 " + production + " 发布成功", release=production)
        return self.get_run(run["id"])
