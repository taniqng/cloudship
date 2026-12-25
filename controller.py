"""Single-writer deployment controller with a durable per-host operation journal."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import json
from pathlib import Path
import sqlite3
import threading
import time
import traceback

import demo
from appkeys import KeyStore
from config_store import ConfigStore
from config_import import ConfigImports
from issue_store import IssueStore, positive
from development import Development
import tempfile
import cloud
import model as m
import remote
import traffic
import middleware
from package_release import collect, initialize_releases, release_window, rollback_options, STORE


def now():
    return int(time.time())


def event(job, message):
    job["events"].append(dict(time=now(), text=message))


STEP_LABELS = dict(pull="拉取代码", compile="编译构建", package="打包校验", upload="上传部署包",
                   deploy="部署", start="启动", verify="验活")


def finish_steps(item, status):
    for key, value in item.get("steps", {}).items():
        if value == "running":
            item["steps"][key] = status
        elif value == "queued":
            item["steps"][key] = "skipped"


def failure(exc):
    if type(exc) is ValueError:
        return str(exc)[:200]
    return type(exc).__name__ + " · 请检查运行环境和网络"


class Controller:
    def __init__(self, filename, inventory=None):
        self.inventory = inventory
        self._ephemeral = None
        self.keys = None if str(filename) == ":memory:" else KeyStore(
            Path(filename).parent / "git-keys" / ("demo" if inventory is None else "live"))
        self.syncing = set()
        self.demo = inventory is None
        self.db = sqlite3.connect(filename, check_same_thread=False)
        self.lock = threading.RLock()
        self.configs = ConfigStore(self.db, filename, self.demo)
        self.issue_store = IssueStore(self.db)
        self.development = Development(self,filename)
        self.imports = ConfigImports(self)
        self.db.execute("CREATE TABLE IF NOT EXISTS state (id INTEGER PRIMARY KEY, data TEXT NOT NULL)")
        if self.db.execute("SELECT count(*) FROM state").fetchone()[0] == 0:
            self.save(demo.initial() if self.demo else m.fresh(False))
        if not self.demo:
            STORE.mkdir(parents=True, mode=0o700, exist_ok=True)
        with self.write() as state:
            state.setdefault("accounts", [])
            state.setdefault("domains", [])
            m.require(state["demo"] == self.demo, "模式与数据库不匹配")
            for app in state["apps"]:
                initialize_releases(state, app)
            for item in state["middleware"]:
                if item.pop("operation", None):
                    item.update(status="unknown", updated=now())
                    middleware.event(item, "控制台已重启，请先检测目标机")
            for job in state["jobs"]:
                if job["status"] == "running":
                    job.update(status="unknown", end=now())
                    finish_steps(job, "unknown")
                    event(job, "控制台中断，请核对远端版本与配置，禁止盲目重试")
                    for t in job["targets"]:
                        if t["status"] in ("running", "queued"):
                            t["status"] = "unknown" if t["status"] == "running" else "skipped"
                            finish_steps(t, t["status"])

    def save(self, state):
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO state VALUES (1, ?)",
                            (json.dumps(state, ensure_ascii=False, allow_nan=False),))

    def read(self):
        with self.lock:
            return json.loads(self.db.execute("SELECT data FROM state WHERE id=1").fetchone()[0])

    @contextmanager
    def write(self, touch=True):
        # The encrypted overlay and its public revision must commit together.
        with self.lock, self.db:
            state = self.read()
            yield state
            state["rev"] += int(touch)
            self.save(state)

    def view(self):
        with self.lock:
            state = self.read()
            # Only a change token goes into the existing state poll, never issue content.
            state["issueCursor"] = self.db.execute("SELECT coalesce(max(rowid),0) FROM issue_events").fetchone()[0]
        state["buildLocation"] = "本机（演示）" if self.demo else remote.build_location(self.inventory)
        for app in state["apps"]:
            app["servers"] = m.app_servers(state,app)
            app["canRefill"] = m.can_refill(state, app)
            app["next"] = m.numbers(app)
            app["directRelease"] = not m.test_instances(state, app)
            with self.lock:
                app["testReserved"] = self.development.flow.test_reserved(app["id"])
                app["accepted"] = self.development.flow.accepted(app["id"], app["latest"], state)
                if app["accepted"]:
                    app["releaseMembers"] = self.development.release_members(app["id"])
            app["window"], app["pending"] = release_window(state, app)
            if app["accepted"] and not app["pending"]:
                # The artifact catalog already lists a version after the first healthy host.
                # Keep the resume action available until the entire batch is published.
                app["pending"] = [v["v"] for v in app["versions"] if v.get("source") == app["latest"]]
        state["inventory"] = (None if self.demo else {"sources": {
            k: {"namespace": rule["namespace"]} for k, rule in self.inventory["sources"].items()
        }})
        state["middlewareCatalog"] = middleware.CATALOG
        for host in state["hosts"]:
            host["publicAddress"] = cloud.public_ip(host.get("publicAddress") or host.get("cloudAddress",host["address"]))
            host["middlewareAccess"] = middleware.describe(host, self.inventory)
            if not self.demo and cloud.eligible(host):
                try:
                    remote.deployment_socket(self.inventory, host)
                except ValueError as exc:
                    host["deployError"] = str(exc)
            if now() - host["last"] > 90:
                host["stats"] = {}
        for inst in state["instances"]:
            inst["env"] = m.instance_env(state, inst)
            if inst["env"] == "prod":
                app = m.one(state["apps"], inst["app"])
                inst["rollbacks"] = rollback_options(state, app, inst, app["window"])
            inst.get("stats",{}).pop("_series",None)
            if now() - inst["checked"] > 90:
                inst.update(health="unknown", observed=None, stats={})
        return state

    def issues(self, data, actor="本地用户", *, scoped=False):
        # Commit a change and its event together, independently of the deployment revision.
        with self.lock, self.db:
            state = self.read()
            flow = self.development.flow
            if scoped:
                app = m.one(state["apps"],m.field(data,"app"))
                m.require(app["ns"]==data.get("ns"),"请先切换到应用所属空间")
            if data.get("action") in ("edit","get","move"):
                iid = positive(data.get("id"),"编号")
                if scoped:
                    m.require(self.db.execute("SELECT 1 FROM issues WHERE id=? AND app=? AND ns=?",
                                             (iid,app["id"],app["ns"])).fetchone(),"该需求不属于当前应用")
                if data["action"]!="get":
                    m.require(not flow.blocked(iid),"当前需求已开始研发，请在对应阶段提交反馈")
                    if flow.pooled(iid):
                        m.require(data["action"]=="edit" and self.db.execute(
                            "SELECT 1 FROM flow_pool WHERE issue=? AND app=?",(iid,data.get("app"))).fetchone(),
                            "请先从开发池移除该需求")
            result = self.issue_store.request(state,data,actor)
            if scoped:
                occupied = set(flow.in_flow_ids(app["id"]))
                for r in result.get("rows",[result]):
                    r["inFlow"] = r["id"] in occupied
                    r["pooled"] = r["inFlow"] and flow.pooled(r["id"])
                    r["blocked"] = r["inFlow"] and not r["pooled"]
            return result

    def branch_test(self, state, data):
        """Build the configured branch once for the full, server-resolved test inventory."""
        m.require(data.get("env") == "test" and set(data) <= {"action","app","ns","env","rev"},
                  "无需求部署仅使用应用的当前分支和全部测试服务器")
        app = m.one(state["apps"], m.field(data,"app"))
        m.require(app["ns"] == data.get("ns"), "应用与当前命名空间不一致")
        m.require(not self.development.flow.test_reserved(app["id"]),
                  "研发批次正在使用测试环境，不能覆盖当前版本")
        hosts = m.app_servers(state,app)["test"]
        m.require(hosts, "请先为应用添加测试服务器")
        note = "无需求部署 · "+app["src"]["branch"]+" · 全部测试服务器"
        out = m.prepare(state,dict(action="buildDeploy",app=app["id"],ns=app["ns"],env="test",
                                   hosts=hosts,note=note),self.inventory)
        job = m.one(state["jobs"],out["job"])
        job["branchTest"] = True
        m.log(state,"无需求部署",app["ns"],f'{app["name"]} · {app["src"]["branch"]} · {job["version"]} · {len(hosts)} 台测试服务器')
        return out

    def request(self, data):
        if data.get("action") == "configImport":
            return self.imports.preview(data)
        if data.get("action") == "middlewareVersions":
            return middleware.versions(data.get("product"), self.demo)
        if self.keys is None and data.get("action") in ("sourceKey", "sourceCheck", "app", "source"):
            with self.lock:
                if self.keys is None:
                    self._ephemeral = tempfile.TemporaryDirectory()
                    self.keys = KeyStore(self._ephemeral.name)
        if data.get("action") in ("sourceKey", "sourceCheck"):
            # A slow GitHub connection must not block the state writer or monitoring.
            return m.prepare(self.read(), data, self.inventory, self.keys)
        with self.write() as state:
            m.require(data.get("rev") == state["rev"], "数据已变化，请刷新后确认")
            action = data.get("action")
            m.require(action not in ("buildProd","build","buildDeploy"),"请通过研发流程完成自动测试和人工验收后发布")
            if action in ("removeAppServers","moveAppServers") and data.get("env")=="test":
                rid = self.development.flow._active_id(m.field(data,"app"))
                if rid:
                    run = self.development.flow.get_run(rid)
                    m.require(not set(run["hosts"]).intersection(data.get("hosts",[])),
                              "研发批次仍在使用该服务器，请先完成或取消该批次")
            if action=="promote":
                candidate = m.one(state["apps"],data["app"])
                m.require(self.development.flow.accepted(candidate["id"], data.get("version",candidate["latest"]), state),
                          "请先在测试页面验收最新部署的版本")
            if action=="deploy":
                m.require(data.get("env")=="prod","测试环境由研发流程自动部署")
            if action in ("source","refillApp"):
                m.require(not self.development.flow._active_id(data["app"]),"当前应用正在研发，请先完成发布或取消批次")
            if action == "saveConfigImport":
                return self.imports.apply(state, data)
            if action == "branchTest":
                result = self.branch_test(state, data)
            elif action == "middlewareOperation":
                result = middleware.prepare(state, data, self.inventory)
            else:
                result = m.prepare(state, data, self.inventory, self.keys, self.configs)
            if self.demo and data.get("action") == "host":
                demo.sample(state)
        if "middleware" in result:
            threading.Thread(target=self.operate_middleware, args=(result["middleware"],), daemon=True).start()
        if "sync" in result:
            self.sync(result["sync"])
        if "job" in result:
            threading.Thread(target=self.execute, args=(result["job"],), daemon=True).start()
        return result

    def operate_middleware(self, mid):
        def progress(text, **fields):
            with self.write(touch=False) as state:
                item = m.one(state["middleware"], mid)
                item.update(fields)
                middleware.event(item, text)

        snapshot = self.read()
        item = m.one(snapshot["middleware"], mid)
        try:
            status = middleware.run(snapshot, item, self.inventory, progress)
            text = "运行中，连接验证通过" if status == "running" else "已停止"
        except (OSError, TimeoutError):
            status, text = "unknown", "连接中断，操作结果待核对，请先检测目标机"
        except Exception as exc:
            status, text = "failed", failure(exc)
        with self.write() as state:
            item = m.one(state["middleware"], mid)
            op = item.pop("operation")
            item.update(status=status, updated=now())
            middleware.event(item, text)
            host = m.one(state["hosts"], item["host"])
            m.log(state, middleware.OPS[op] + "中间件结果", item["ns"],
                  host["name"] + " · " + item["kind"] + " · " + text)

    def sync(self, account_id):
        with self.lock:
            if account_id in self.syncing:
                return
            self.syncing.add(account_id)
        def task():
            try:
                a = m.one(self.read()["accounts"], account_id)
                items = cloud.discover(a, self.inventory)
                domains = cloud.domains(a,self.inventory) if a.get("syncDNS") else {}
                with self.write() as state:
                    cloud.merge(state, m.one(state["accounts"], account_id), items)
                    cloud.merge_domains(state, a, domains)
            except Exception as exc:
                with self.write() as state:
                    a = m.one(state["accounts"], account_id)
                    a["error"] = "同步失败，请检查 CLI、地域及只读凭证 · " + type(exc).__name__
                    m.log(state, "云同步失败", a["ns"], a["name"])
            finally:
                with self.lock:
                    self.syncing.discard(account_id)
        threading.Thread(target=task, daemon=True).start()

    def step(self, jid, name, index=None):
        with self.write(touch=False) as state:
            job = m.one(state["jobs"], jid)
            item = job if index is None else job["targets"][index]
            steps = item["steps"]
            m.require(steps.get(name) == "queued" and
                      next(k for k in steps if steps[k] == "queued") == name,
                      "执行阶段与计划不一致")
            for k in steps:
                if steps[k] == "running":
                    steps[k] = "success"
            steps[name] = "running"
            prefix = "" if index is None else m.one(state["hosts"], item["host"])["name"] + " · "
            event(job, prefix + STEP_LABELS[name])

    def execute(self, jid):
        status = "success"
        try:
            state = self.read()
            job = m.one(state["jobs"], jid)
            if job["action"] in ("build", "buildDeploy", "buildProd"):
                self.compile(job)
            for index in range(len(job["targets"])):
                status = self.deploy(jid, index)
                if status != "success":
                    break
        except Exception as exc:
            with self.write() as state:
                job = m.one(state["jobs"], jid)
                status = "failed"
                for t in job["targets"]:
                    if t["status"] == "running":
                        status = t["status"] = "unknown"
                event(job, failure(exc))
        finally:
            with self.write() as state:
                job = m.one(state["jobs"], jid)
                for t in job["targets"]:
                    if t["status"] == "queued":
                        t["status"] = "skipped"
                    finish_steps(t, t["status"])
                finish_steps(job, status)
                job.update(status=status, end=now())
                event(job, {"success": "任务完成", "failed": "已停止，后续主机未变更",
                            "unknown": "远端状态待核对，已停止后续操作"}[status])
                follow_up = self.development.completed(state,job)
            if follow_up:
                self.development.submit(follow_up)
            self.gc()

    def gc(self):
        with self.lock:
            state = self.read()
            if any(j["status"] == "running" for j in state["jobs"]):
                return
            collect(state, None if self.demo else STORE)
            self.save(state)

    def compile(self, job):
        with self.write() as state:
            app = m.one(state["apps"], job["app"])
            src = job["src"]
            snapshot = m.one(app["configs"][job["env"]], job["config"], "c")
            public_build = {k:v for k,v in snapshot["values"].items() if k.startswith("BUILD_PUBLIC_")}
            event(m.one(state["jobs"], job["id"]), "锁定" + m.ENV[job["env"]] + "配置 " +
                  snapshot["c"] + f" · 下发 {len(public_build)} 项公开构建参数，私密项仅部署时注入")
            location = "本机（演示）" if self.demo else remote.build_location(self.inventory or {})
            event(m.one(state["jobs"], job["id"]), "构建位置 · " + location)
            event(m.one(state["jobs"], job["id"]), f"拉取 {src['repo']} · {src['branch']} · {src['kind']}")
        progress = lambda name: self.step(job["id"], name)
        progress("pull")
        if self.demo:
            time.sleep(0.32)
            progress("compile")
            time.sleep(0.48)
            progress("package")
            time.sleep(0.25)
            item = m.simulate(src, job["id"])
        else:
            item = remote.build(self.inventory, app["ns"], src, self.keys, app["key"], progress=progress,
                                config=job["config"], env=job["env"], public_build=public_build,
                                **({"snapshot":self.development.source_path(job["snapshot"])}
                                   if job.get("snapshot") else {}))
        with self.write() as state:
            app = m.one(state["apps"], job["app"])
            item.update(v=job["version"], src=src, time=now(), note=job["note"],
                        buildConfig=job["config"], buildEnv=job["env"])
            app["versions"].insert(0, item)
            if job["action"] == "buildProd":
                item.update(direct=True, provisional=True, milestone=job["milestone"])
            else:
                app["latest"] = item["v"]
            finish_steps(m.one(state["jobs"], job["id"]), "success")
            event(m.one(state["jobs"], job["id"]),
                  "构建完成 · " + item["commit"][:10] + " · SHA-256 " + item["digest"][:16])

    def deploy(self, jid, index):
        with self.write() as state:
            job = m.one(state["jobs"], jid)
            app = m.one(state["apps"], job["app"])
            t = job["targets"][index]
            m.require(all(x["status"] == "success" for x in job["targets"][:index]),
                      "上一台实例尚未通过验活")
            env = job["env"]
            host = m.deployment_host(state, app, env, t["host"])
            plan = m.plan(app, env, t)
            plan["expected"] = m.plan(app, env, t["before"])
            snapshot = m.one(app["configs"][env], t["c"], "c")
            private = self.configs.load(app, env, snapshot)
            t["status"] = "running"
            event(job, f"{host['name']} · {t['v']} / {t['c']} · 分发与就绪检测")
        progress = lambda name: self.step(jid, name, index)
        progress("upload")
        if self.demo:
            for name in ("deploy","start","verify"):
                time.sleep(0.18)
                progress(name)
            time.sleep(0.32)
            result = dict(ok=True, report=demo.report(t["v"], t["c"], plan, index))
        else:
            result = remote.invoke(self.inventory, host, dict(action="deploy", plan=plan), progress=progress,
                                   **({"private": private} if private else {}))
        with self.write() as state:
            job = m.one(state["jobs"], jid)
            app = m.one(state["apps"], job["app"])
            t = job["targets"][index]
            r = result.get("report", {})
            if (result.get("ok") and r.get("health") == "up" and
                (r.get("observed"), r.get("config"), r.get("digest")) == (t["v"], t["c"], plan["digest"])):
                m.applied(state, app, t, env, r)
                t["status"] = "success"
                event(job, host["name"] + " · 活性、版本、摘要和配置检查通过")
            else:
                restored = result.get("recovery") in ("restored", "removed")
                t["status"] = "failed" if restored else "unknown"
                inst = m.instance(state, app["id"], host["id"])
                if inst:
                    inst.update(health="unknown", checked=0)
                event(job, host["name"] + " · " + str(result.get("error", "回执不一致"))[:180] +
                      (" · 已恢复现场" if restored else " · 请人工核对"))
            finish_steps(t, t["status"])
            return t["status"]

    def refresh_host(self, host):
        snapshot = self.read()
        plans = []
        for i in snapshot["instances"]:
            if i["host"] == host["id"]:
                a = m.one(snapshot["apps"], i["app"])
                p = m.plan(a, m.instance_env(snapshot, i), i)
                plans.append({k:p[k] for k in ("app","path","port","version","digest","config")})
        try:
            if not self.demo and host["id"] == self.inventory.get("controllerHost"):
                import runner
                stats = runner.monitor(plans)
            else:
                stats = remote.invoke(self.inventory, host, dict(action="monitor", plans=plans))
            reports = stats.pop("reports")
            point = [now(), stats["cpu"], stats["memory"]]
        except Exception:
            stats, reports = {}, {}
        with self.write(touch=False) as state:
            if snapshot["rev"] != state["rev"]:
                return
            h = m.one(state["hosts"], host["id"])
            if stats:
                h.update(stats=stats, last=now(), samples=(h["samples"] + [point])[-60:])
            else:
                h["stats"] = {}
            for inst in state["instances"]:
                if inst["host"] != host["id"]:
                    continue
                key = m.one(state["apps"], inst["app"])["key"]
                report = reports.get(key, {})
                captured = now()
                inst.update(health=report.get("health", "unknown"), observed=report.get("observed"),
                            config=report.get("config"), digest=report.get("digest"),
                            stats=traffic.collect(report, inst.get("stats",{}), captured),
                            checked=captured if report else 0)

    def monitor(self):
        counter = 0
        while True:
            try:
                if self.demo:
                    with self.write(touch=False) as state:
                        demo.sample(state)
                else:
                    with ThreadPoolExecutor(max_workers=4) as pool:
                        list(pool.map(self.refresh_host, filter(cloud.eligible, self.read()["hosts"])))
                if counter % (60 if self.demo else 30) == 0:
                    for a in self.read()["accounts"]:
                        self.sync(a["id"])
                if counter % 120 == 0:
                    self.gc()
            except Exception:
                traceback.print_exc()
            counter += 1
            time.sleep(15 if self.demo else 30)
