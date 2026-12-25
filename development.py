"""Human-approved batches, private AI work and automatic test deployment."""
from pathlib import Path
import json
import re
import tempfile
import threading
import time

import model as m
from appkeys import MANAGED
from issue_store import IssueConflict
from package_release import checksum
from worker_link import Workstation, validate, pack
from workflow import Workflow, ASSIGNMENTS


def carry_forward(base, published, incoming, folder):
    """Overlay only unambiguous edits on a new Git head. Never discard a released change."""
    before, after, target = [folder / name for name in ("before","published","incoming")]
    for archive, directory in ((base,before),(published,after),(incoming,target)):
        validate(archive,directory)
    def files(tree):
        return {f.relative_to(tree):(checksum(f),f.stat().st_mode & 0o777)
                for f in tree.rglob("*") if f.is_file()}
    old, live, new = files(before), files(after), files(target)
    for name in sorted(set(old)|set(live)):
        if old.get(name)==live.get(name) or new.get(name)==live.get(name):
            continue
        m.require(name in live and old.get(name)==new.get(name) and not (target/name).is_dir()
                  and not any(p.is_file() for p in (target/name).parents),
                  f"仓库和上次发布同时修改了 {name}。请下载上次发布源码，合并到仓库后重试。")
        (target/name).parent.mkdir(parents=True,exist_ok=True)
        (target/name).write_bytes((after/name).read_bytes())
        (target/name).chmod(live[name][1])
    combined = folder / "combined.tar"
    pack(target,combined)
    return combined


def preview(run):
    """Explicitly in-memory/demo only. Production never falls back to this."""
    time.sleep(.55)
    wishes, tests = [], []
    for issue in run["issues"]:
        wishes.append(f"## #{issue['id']} {issue['title']}\n用户：{issue['audience']}\n\n"+
                      (issue["wish"] or issue["steps"]+"\n\n实际结果："+issue["actual"])+"\n\n验收条件："+issue["expected"])
        tests.append(f"- #{issue['id']} 验证 {issue['expected']}")
    comments = "\n".join("- "+c["text"] for c in run["comments"])
    return dict(product="# 演示产品方案\n\n"+"\n\n".join(wishes)+"\n\n## 评审意见\n"+comments,
                tech="# 演示技术方案\n\n## 实施步骤\n按需求拆分界面与服务，补齐输入校验并记录操作结果。\n\n## 验收用例\n"+
                     "\n".join(tests)+"\n\n## 评审意见\n"+comments,
                report="演示环境模拟开发与自动检查，未修改真实仓库。\n\n"+"\n".join(tests)+"\n"+comments)


class Development:
    def __init__(self, ctrl, path):
        self.ctrl = ctrl
        self.db = ctrl.db
        self.flow = Workflow(self.db)
        self.worker = Workstation()
        self.directory = Path(path).parent/"flow-sources"
        self.probe_lock = threading.Lock()
        self.serial = threading.Lock()
        self.last_probe = 0
        self.info = {}
        self.db.execute("""CREATE TABLE IF NOT EXISTS flow_sources(
            run TEXT NOT NULL REFERENCES flow_runs(id), revision INTEGER NOT NULL,
            base TEXT NOT NULL, digest TEXT NOT NULL, kind TEXT NOT NULL, upstream TEXT,
            PRIMARY KEY(run,revision))""")
        with self.db:
            self.flow.recover()

    def probe(self, force=False):
        if self.ctrl.demo:
            return dict(engines={"demo":"本地演示"}, ready={"demo":True})
        with self.probe_lock:
            if force or not self.info or time.monotonic()-self.last_probe>60:
                try:
                    self.info = self.worker.detect()
                except ValueError as error:
                    self.info = dict(engines={}, ready={}, connectionError=str(error))
                self.last_probe = time.monotonic()
            return self.info

    def release_members(self, app):
        rid = self.flow._active_id(app)
        if not rid:
            return []
        row = self.db.execute("SELECT members FROM flow_runs WHERE id=? AND status='accepted'",(rid,)).fetchone()
        if not row:
            return []
        return [member["name"] for member in json.loads(row[0]) if member["role"] in ASSIGNMENTS["release"]]

    def request(self, data, actor):
        action = data.get("action")
        info = self.probe(action in ("team","allMembers","member","plan","develop","retry"))
        work = None
        with self.ctrl.lock, self.db:
            state = self.ctrl.read()
            if action=="plan":
                scope = [[row["id"],row["revision"]] for row in self.flow._pool(m.field(data,"ns"),m.field(data,"app"))]
                if scope!=data.get("scope") or self.flow._members(data.get("ns"))!=data.get("members"):
                    raise IssueConflict("开发池内容或团队已变化，请重新核对")
            result = self.flow.request(state,data,info["engines"],actor)
            result.update(info)
            run = result.get("active")
            if run and (action in ("plan","develop","retry") or
                        (action=="comment" and data.get("revision")!=run["revision"])):
                if not run["retryDeployment"]:
                    m.require(not any(info["ready"].get(member["engine"]) is False for member in run["members"]),
                              "引擎已安装，尚未授权。请在「AI 研发成员」查看登录说明。")
                work = run
            if run:
                run["hasSource"] = self.has_source(run["id"])
            if "archive" in result:
                result["archive"]["hasSource"] = self.has_source(result["archive"]["id"])
        if work:
            self.submit(work)
        return result

    def has_source(self, rid):
        return bool(self.db.execute("SELECT 1 FROM flow_sources WHERE run=? AND revision>0",(rid,)).fetchone())

    def submit(self, run):
        threading.Thread(target=self.perform,args=(run,),daemon=True).start()

    def perform(self, run):
        rid, rev = run["id"], run["revision"]
        try:
            with self.serial:
                result = preview(run) if self.ctrl.demo else self.infer(run)
            if run["status"]=="planning":
                with self.ctrl.lock, self.db:
                    self.flow.planned(rid,rev,result["product"],result["tech"])
                return
            # Only the controller can allocate test versions or pick the target environment.
            for _ in range(3600):
                with self.ctrl.lock:
                    if not any(j["status"]=="running" for j in self.ctrl.read()["jobs"]):
                        jid = self.schedule(run,result["report"])
                        break
                time.sleep(1)
            else:
                raise ValueError("构建服务忙，请稍后重试")
            self.ctrl.execute(jid)
        except Exception as error:
            with self.ctrl.lock, self.db:
                current = self.flow.get_run(rid)
                if current["revision"] == rev:
                    msg = str(error) if type(error) is ValueError else "任务中断，请检查仓库、引擎或云端存储后重试"
                    self.flow.fail(rid,rev,msg)

    def schedule(self, run, report):
        with self.ctrl.write() as state:
            app = m.one(state["apps"],run["app"])
            self.check_app(app,run)
            self.flow._current(run["id"],run["revision"],("coding",))
            from workflow import test_hosts
            test_hosts(state,app,run["hosts"])
            out = m.prepare(state, dict(action="buildDeploy", ns=app["ns"],app=app["id"],env="test",
                            hosts=run["hosts"],note="AI 研发 · "+run["issues"][0]["title"]), self.ctrl.inventory)
            job = m.one(state["jobs"],out["job"])
            job["flow"] = run["id"]
            if not self.ctrl.demo:
                job["snapshot"] = self.snapshot(run["id"])[1]
            self.flow.deploying(run["id"],run["revision"],job["id"],job["version"],report)
            return job["id"]

    def completed(self, state, job):
        """Called in the same transaction that finalizes the job journal."""
        if job.get("flow"):
            rid = job["flow"]
            if job["status"]=="success":
                run = self.flow.tested(rid,job["id"])
                if run["status"]=="coding":
                    return run
            else:
                run = self.flow.get_run(rid)
                reason = next((e["text"] for e in reversed(job["events"][:-1])), "请检查发布记录")
                self.flow.fail(rid,run["revision"],"测试未完成，未进入验收。"+reason)
        elif (job["env"] == "prod" and job["action"] in ("promote", "deploy")
              and job["status"] == "success" and job["targets"]
              and all(t["status"] == "success" for t in job["targets"])):
            app = m.one(state["apps"], job["app"])
            release = job["version"]
            version = m.version(app, release).get("source")
            if not version or not self.flow.accepted(app["id"], version):
                return
            # A successful supplemental deploy may cover only a subset of a
            # previously interrupted rollout. Use the targets originally approved.
            original = next((j for j in state["jobs"] if j["app"] == app["id"] and j["env"] == "prod"
                             and j["action"] == "promote" and j["version"] == release), None)
            live = {i["host"] for i in state["instances"] if i["app"] == app["id"]
                    and m.instance_env(state, i) == "prod" and i["v"] == release}
            if original and original["targets"] and all(t["host"] in live for t in original["targets"]):
                self.flow.published(app["id"], version, release)

    def check_app(self, app, run):
        m.require((app["ns"],app["key"],app["src"]["repo"],app["src"]["branch"])==
                  (run["ns"],run["key"],run["repo"],run["branch"]), "构建来源已变化，请恢复原设置或重新开始")

    def snapshot(self, rid):
        return self.db.execute("""SELECT base,digest,kind FROM flow_sources WHERE run=?
                            ORDER BY revision DESC LIMIT 1""",(rid,)).fetchone()

    def source_path(self, digest):
        m.require(re.fullmatch("[0-9a-f]{64}",digest),"源码快照标识无效")
        path = self.directory/(digest+".tar")
        m.require(path.is_file() and not path.is_symlink() and checksum(path)==digest,"源码快照校验失败")
        return path

    def store_archive(self, path):
        validate(path)
        digest = checksum(path)
        target = self.directory/(digest+".tar")
        if not target.exists():
            path.chmod(0o400)
            path.replace(target)
        self.source_path(digest)
        return digest

    def record(self, run, revision, base, path, kind, upstream=None):
        digest = self.store_archive(path)
        with self.ctrl.lock, self.db:
            self.flow._current(run["id"],run["revision"],(run["status"],))
            self.db.execute("INSERT INTO flow_sources VALUES(?,?,?,?,?,?)",(run["id"],revision,base,digest,kind,upstream))
        return self.source_path(digest)

    def infer(self, run):
        app = m.one(self.ctrl.read()["apps"],run["app"])
        self.check_app(app,run)
        kind = app["src"]["kind"]
        self.directory.mkdir(mode=0o700,exist_ok=True)
        with self.ctrl.lock:
            saved = self.snapshot(run["id"])
            previous = self.db.execute("""SELECT r.id FROM flow_runs r WHERE app=? AND status='published'
                AND repo=? AND branch=? ORDER BY updated DESC,rowid DESC LIMIT 1""",
                (app["id"],run["repo"],run["branch"])).fetchone()
            last = self.snapshot(previous[0]) if previous else None
        with tempfile.TemporaryDirectory(dir=self.directory) as tmp:
            folder = Path(tmp)
            if saved:
                base, digest, previous_kind = saved
                m.require(previous_kind==kind,"构建类型已变化，请恢复后再试")
                source = self.source_path(digest)
            else:
                m.require(app["src"]["credential"]==MANAGED and self.ctrl.keys,
                          "请在构建设置中为应用配置只读仓库密钥")
                source = folder/"base.tar"
                with source.open("w+b") as stream:
                    base = self.ctrl.keys.archive(app["ns"],app["key"],app["src"],stream)
                upstream = self.store_archive(source)
                source = self.source_path(upstream)
                if last and last[0]==base:
                    # A read-only deploy key cannot push back. Keep the last published changes.
                    source = self.source_path(last[1])
                elif last:
                    with self.ctrl.lock:
                        prior = self.db.execute("SELECT upstream FROM flow_sources WHERE run=? AND revision=0",
                                                (previous[0],)).fetchone()
                    m.require(prior and prior[0],"找不到上次发布的仓库快照，请检查备份")
                    source = carry_forward(self.source_path(prior[0]),self.source_path(last[1]),source,folder)
                source = self.record(run,0,base,source,kind,upstream)
            if run["retryDeployment"]:
                m.require(saved and self.has_snapshot(run["id"]), "找不到上次开发快照，请重新开发")
                return {"report":run["report"]}
            task = {k:run[k] for k in ("id","ns","app","status","revision","issues","members","report")}
            task.update(kind=kind,docs=run["docs"][-2:],comments=[c for c in run["comments"] if not c["pending"]])
            output = folder/"candidate.tar"
            answer = self.worker.execute(task,source,output)
            if run["status"]=="coding":
                m.require(output.is_file() and answer.get("report"),"未收到完整开发结果")
                self.record(run,run["revision"],base,output,kind)
            return answer

    def has_snapshot(self, rid):
        with self.ctrl.lock:
            return self.has_source(rid)

    def download(self, ns, app, rid):
        with self.ctrl.lock:
            run = self.flow.get_run(rid)
            m.require(run["ns"]==ns and run["app"]==app and self.has_source(rid),"暂无源码")
            digest = self.snapshot(rid)[1]
        return self.source_path(digest)

