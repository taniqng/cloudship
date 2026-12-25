"""Domain rules shared by the simulator and the SSH controller."""
import hashlib
import ipaddress
import re
import time
import uuid
from package_release import (NAME, initialize_releases, number_parts, production, publish,
                             release_window, rollback_options)
from appkeys import MANAGED

ENV = {"test": "测试", "prod": "正式"}
KINDS = ("image", "war", "jar")
REPO = r"git@[a-zA-Z0-9_.-]+:(?:[A-Za-z0-9_-][A-Za-z0-9_.-]*/)+[A-Za-z0-9_-][A-Za-z0-9_.-]*\.git"



def require(condition, msg):
    if not condition:
        raise ValueError(msg)


def field(data, key, pattern=None, size=100):
    value = data.get(key, "")
    require(isinstance(value, str), "字段格式错误 " + key)
    value = value.strip()
    require(0 < len(value) <= size and (not pattern or re.fullmatch(pattern, value)),
            "请检查字段 " + key)
    return value


def one(items, value, key="id"):
    for item in items:
        if item[key] == value:
            return item
    raise ValueError("找不到记录，请刷新后重试")


def identity():
    return uuid.uuid4().hex[:12]


def fresh(demo):
    return dict(demo=demo, rev=0, namespaces=[], accounts=[], domains=[], hosts=[], apps=[], middleware=[], jobs=[],
                instances=[], audit=[])


def log(s, action, ns, detail):
    s["audit"].insert(0, dict(time=int(time.time()), action=action, ns=ns, detail=detail))


def source_branch(data):
    branch = field(data, "branch", r"[a-zA-Z0-9][a-zA-Z0-9_./-]*")
    require(".." not in branch and not branch.endswith(".") and
            all(part and not part.startswith(".") and not part.endswith(".lock")
                for part in branch.split("/")),
            "请使用有效的分支名")
    return branch


def source(data, ns, inventory, keys=None, key=None, bound=None):
    repo = field(data, "repo", REPO, 240)
    branch = source_branch(data)
    if repo.startswith("git@github.com:") and not data.get("credential"):
        credential = MANAGED
    else:
        credential = field(data, "credential")
    kind = field(data, "kind")
    require(kind in KINDS, "请选择构建方式")
    if bound and bound.get("credential") == MANAGED:
        require(credential == MANAGED, "已绑定的应用公钥不能被其他授权替换")
    else:
        bound = None
    if credential == MANAGED:
        require(keys is not None and key, "未配置应用密钥存储")
        if bound or data.get("fingerprint"):
            public = keys.public(ns, key, repo, bound)
        else:
            public = keys.generate(ns, key, repo)
        require(data.get("fingerprint", public["fingerprint"]) == public["fingerprint"],
                "当前密钥与表单不一致，请重新打开并核对公钥")
        return dict(repo=repo, branch=branch, credential=MANAGED, kind=kind, **public)
    require(re.fullmatch(NAME,credential), "无效的授权引用")
    if inventory is not None:
        rule = inventory["sources"].get(credential)
        require(rule and rule["namespace"] == ns and repo.startswith(rule["prefix"]),
                "仓库地址、空间与授权范围不匹配")
    return dict(repo=repo, branch=branch, credential=credential, kind=kind)


def can_refill(s, app):
    return (app["src"]["credential"] == MANAGED and not app["versions"] and not app["latest"]
            and all(len(records) == 1 for records in app["configs"].values())
            and not any(row.get("app") == app["id"] for table in ("instances", "jobs", "domains")
                        for row in s[table]))


def app_fields(data, ns, inventory, keys, key, bound=None):
    port = int(data["port"])
    require(1024 <= port <= 65535, "端口范围 1024–65535")
    return dict(port=port, path=field(data, "path", r"/[a-zA-Z0-9_./-]*"),
                src=source(data, ns, inventory, keys, key, bound))


def host_label(inventory, ns, alias, address, label=None):
    """Legacy inventory labels describe the asset, never the app's deployment scope."""
    if inventory is not None:
        rule = inventory["hosts"].get(alias)
        require(rule and rule.get("namespace") == ns and rule.get("address") == address,
                "SSH 别名、地址或空间与清单不匹配")
        label = rule.get("env")
    require(label in (None, "shared", *ENV), "服务器标签无效")
    return label or "shared"


def register(s, action, data, inventory, keys=None):
    ns = field(data, "ns", NAME)
    title = field(data, "name", size=35)
    if action == "namespace":
        require(not any(n["id"] == ns for n in s["namespaces"]), "空间标识已存在")
        s["namespaces"].append(dict(id=ns, name=title))
        log(s, "创建空间", ns, title)
        return ns
    one(s["namespaces"], ns)
    entry = dict(id=identity(), ns=ns, name=title)
    if action == "host":
        key = field(data, "name", NAME)
        address = str(ipaddress.ip_address(field(data, "address")))
        env = host_label(inventory, ns, key, address, data.get("env"))
        require(all(h["name"] != key and h["address"] != address for h in s["hosts"]),
                "服务器已登记")
        entry.update(address=address, env=env, stats={}, samples=[], last=0)
        s["hosts"].append(entry)
    elif action == "middleware":
        host = one(s["hosts"], data["host"])
        require(host["ns"] == ns, "中间件与服务器须在同一空间")
        entry.update(host=host["id"], kind=field(data, "kind"), env=host["env"])
        s["middleware"].append(entry)
    elif action == "app":
        key = field(data, "key", NAME)
        require(not any(a["ns"] == ns and a["key"] == key for a in s["apps"]), "应用标识已存在")
        entry.update(key=key, **app_fields(data, ns, inventory, keys, key), versions=[], latest=None,
                     cursor="1.0", artifacts=[],
                     configs={env: [dict(c="C1", values={}, privateKeys=[], changed=[],
                                         time=int(time.time()))] for env in (*ENV, "common")})
        s["apps"].append(entry)
    else:
        raise ValueError("未知操作")
    log(s, {"app": "创建应用", "middleware": "新增中间件", "host": "接入服务器"}[action], ns, title)
    return entry["id"]


def _changed(left, right):
    return {k for k in left.keys() | right.keys() if left.get(k) != right.get(k)}


def _split_config(app, env, record, store):
    """Read explicit overrides, excluding any inherited keys on this revision."""
    secrets = {}
    if record.get("privateKeys"):
        require(store is not None, "私密配置存储不可用")
        secrets = store.load(app, env, record)
    # Old versions predate inheritance. All of their keys belong to that environment.
    keys = set(record.get("ownKeys", record["values"].keys() | secrets.keys()))
    return ({k:v for k,v in record["values"].items() if k in keys},
            {k:v for k,v in secrets.items() if k in keys})


def _validate_snapshot(public, private):
    from runner import validate_private
    require(len(public) + len(private) <= 100, "合并后普通和私密配置合计不能超过 100 项")
    validate_private(private)
    validate_private(public, label="普通")
    for k, v in public.items():
        require(not re.search(r"PASSWORD|PASSWD|SECRET|TOKEN|PRIVATE_KEY|API_?KEY|ACCESS_?KEY|CREDENTIAL", k)
                and not re.search(r"://[^/]*:[^/]*@|^sk-[\w-]{12,}|[?&](?:token|password|api[_-]?key)=", v, re.I),
                "凭据只能使用私密配置")
        if k.startswith("BUILD_PUBLIC_"):
            require(k != "BUILD_PUBLIC_", "公开构建参数需要完整键名")
            require(re.fullmatch(r"[A-Za-z0-9_./:@,+=%-]{0,512}", v),
                    "公开构建参数只支持 512 个以内的字母数字及 _./:@,+=%-")


def _snapshot(app, env, own, shared, store, restored=None):
    """Freeze the merged result for a job. Historical plans never read live common data."""
    history = app["configs"][env]
    current = history[-1]
    public, private = own
    common, encrypted = shared
    keys = public.keys() | private.keys()
    require(not public.keys() & encrypted.keys(), "不能用普通项覆盖通用私密项，请使用私密配置")
    values = {**{k:v for k,v in common.items() if k not in keys}, **public}
    secrets = {**{k:v for k,v in encrypted.items() if k not in keys}, **private}
    _validate_snapshot(values, secrets)
    previous = {}
    if current.get("privateKeys"):
        require(store is not None, "私密配置存储不可用")
        previous = store.load(app, env, current)
    old_keys = set(current.get("ownKeys", current["values"].keys() | previous.keys()))
    changed = _changed(current["values"], values) | _changed(previous, secrets) | (keys ^ old_keys)
    if not changed:
        return None
    row = dict(c="C" + str(len(history)+1), values=values, privateKeys=sorted(secrets),
               ownKeys=sorted(keys), changed=sorted(changed), time=int(time.time()))
    if env != "common":
        row["commonVersion"] = app["configs"]["common"][-1]["c"]
    if restored:
        row["restoredFrom"] = restored
    if secrets:
        require(store is not None, "私密配置存储不可用")
        store.save(app, env, row, secrets)
    history.append(row)
    return row


def configure(app, env, data, store=None):
    from runner import validate_private
    # Common changes and all affected C revisions share Controller.write's transaction.
    require(env in (*ENV, "common"), "配置范围无效")
    configs = app["configs"]
    common = configs.setdefault("common", [dict(c="C1", values={}, privateKeys=[], changed=[], time=0)])
    history = configs[env]
    current = history[-1]
    restore = data.get("action") == "restoreConfig"
    if (env == "common" or len(common) > 1 or restore or "private" in data or "removePrivate" in data
            or current.get("privateKeys") or "base" in data):
        require(data.get("base") == current["c"], "配置已变化，请刷新并重新核对")
    source = one(history, field(data, "version", r"C[1-9]\d*"), "c") if restore else current
    public, private = _split_config(app, env, source, store)
    if not restore:
        patch = validate_private(data.get("private", {}))
        remove = data.get("removePrivate", [])
        require(isinstance(remove, list) and all(isinstance(k,str) and k in private and k not in patch
                for k in remove), "请核对要移除的私密项")
        if "values" in data:
            require(isinstance(data["values"], dict), "普通配置格式错误")
            require(len(common) == 1 or env == "common" or data.get("scopeOnly") is True,
                    "请刷新页面，按范围编辑配置")
            public = dict(data["values"])
        require(not public.keys() & private.keys(), "请先单独移除同名私密配置")
        # Promoting a public field to private erases it from the new public snapshot.
        public = {k:v for k,v in public.items() if k not in patch}
        private = {k:v for k,v in {**private, **patch}.items() if k not in remove}
    own = public, private
    shared = ({}, {}) if env == "common" else _split_config(app, "common", common[-1], store)
    row = _snapshot(app, env, own, shared, store, source["c"] if restore else None)
    require(row, "配置没有变化")
    if env == "common":
        affected = {}
        for target in ENV:
            overrides = _split_config(app, target, configs[target][-1], store)
            result = _snapshot(app, target, overrides, own, store)
            if result:
                result["fromCommon"] = row["c"]
                affected[target] = result["c"]
        row["affected"] = affected
    return row


def version(app, v):
    item = one(app["versions"], v, "v")
    require(not item.get("expired"), "该制品已清理")
    return item


def instance_env(s, inst):
    # Older deployments could only run in the host's original environment.
    return inst.get("env") or one(s["hosts"], inst["host"])["env"]


def test_instances(s, app):
    return [i for i in s["instances"] if i["app"] == app["id"] and
            instance_env(s, i) == "test"]


def numbers(app):
    """Numeric, per application, never based on a rolled-back machine or client input."""
    cursor = app["cursor"]
    major, minor = number_parts(cursor)
    issued = [b.get("source") or b["v"] for b in app["versions"]]
    issued.extend(app.get("retired", {}).values())
    seq = max((int(v.split(".")[-1]) for v in issued
               if v and v.lstrip("V").startswith(cursor + ".")), default=0)
    return dict(test=f"{cursor}.{seq + 1}", normal=f"{major}.{minor + 1}",
                milestone=f"{major + 1}.0")


def instance(s, aid, hid):
    return next((i for i in s["instances"] if i["app"] == aid and i["host"] == hid), None)


def promote(s, app, candidate, release, milestone):
    require(candidate and candidate == app["latest"], "只能晋级最新测试包")
    build = version(app, candidate)
    require(not production(build) and candidate not in app.get("retired", {}).values() and
            not any(v.get("source") == candidate for v in app["versions"]),
            "该测试包已发布，请重新构建测试包")
    tests = test_instances(s, app)
    now = int(time.time())
    from cloud import eligible
    require(tests and all(eligible(one(s["hosts"], i["host"])) and
                          i["v"] == candidate and i["c"] == app["configs"]["test"][-1]["c"] and
                          i["health"] == "up" and now - i["checked"] < 90 and
                          (i.get("observed"), i.get("config"), i.get("digest")) ==
                          (candidate, i["c"], build["digest"]) for i in tests),
            "请先将最新测试包和配置部署至所有测试机，等待健康检查通过")
    item = dict(build, v=release, source=candidate, time=now, milestone=milestone, provisional=True)
    app["versions"].insert(0, item)


def deployment_host(s, app, env, hid):
    host = one(s["hosts"], hid)
    require(host["ns"] == app["ns"] and hid in app_servers(s, app)[env],
            "请先将目标服务器添加到应用的对应环境")
    cur = instance(s, app["id"], hid)
    require(not cur or instance_env(s, cur) == env, "该服务器已有本应用的其他环境实例")
    from cloud import eligible
    require(eligible(host), host["name"] + " 暂不可部署，请检查接入状态、云端状态和地址")
    return host


def target(s, app, env, hid, op, v):
    deployment_host(s, app, env, hid)
    require(not any(item["host"] == hid and item.get("port") == app["port"]
                    and (item.get("managed") or item.get("operation") or item.get("status") == "unknown")
                    for item in s["middleware"]), "目标主机端口已分配给中间件")
    cur = instance(s, app["id"], hid)
    for other in s["instances"]:
        if other["host"] == hid and other["app"] != app["id"]:
            require(one(s["apps"], other["app"])["port"] != app["port"], "目标主机端口已分配")
    c = app["configs"][env][-1]["c"]
    if op == "rollback":
        require(env == "prod" and cur, "只能回滚已部署的正式实例")
        window, _ = release_window(s, app)
        snap = (next((x for x in rollback_options(s, app, cur, window) if x["v"] == v), None)
                if v else cur.get("previous"))
        require(snap and snap["v"] in window, "目标机没有该版本的可用回滚快照")
        v, c = snap["v"], snap["c"]
        version(app, v)
    elif op == "restart":
        require(cur, "请先部署应用")
        v = cur["v"]
    elif op not in ("buildDeploy", "buildProd", "promote"):
        item = version(app, v)
        require((env == "test" and app["latest"] == v) or (env == "prod" and production(item)),
                "版本与环境不匹配")
        if env == "prod":
            window, pending = release_window(s, app)
            require(v in window + pending, "该版本已超出正式版本保留范围")
    return dict(host=hid, v=v, c=c, before=dict(v=cur["v"], c=cur["c"]) if cur else None,
                status="queued")



def app_servers(s, app):
    """Previously deployed instances are members even on pre-membership databases."""
    result = {env:list(app.get("servers",{}).get(env,[])) for env in ENV}
    for inst in s["instances"]:
        if inst["app"] == app["id"]:
            env = instance_env(s, inst)
            if inst["host"] not in result[env]:
                result[env].append(inst["host"])
    return result


def change_servers(s, app, env, hosts, adding, *, moving=False):
    require(env in ENV and isinstance(hosts,list) and hosts and all(isinstance(h,str) for h in hosts)
            and len(set(hosts)) == len(hosts),"请选择服务器，不能重复添加")
    members = app_servers(s,app)
    destination = "test" if env == "prod" else "prod"
    names = []
    for hid in hosts:
        h = one(s["hosts"],hid)
        require(h["ns"]==app["ns"],"请选择同一空间的服务器")
        names.append(h["name"])
        if adding:
            require(all(hid not in ids for ids in members.values()),"已有关联，请刷新服务器列表")
            members[env].append(hid)
        else:
            require(hid in members[env],"服务器不属于当前应用环境")
            require(not instance(s,app["id"],hid),"该服务器仍有部署实例，无法移出")
            require(not any(job["app"]==app["id"] and job["status"] in ("running","unknown") and
                            any(t["host"]==hid for t in job["targets"]) for job in s["jobs"]),
                    "该服务器有进行中或待核对的任务")
            members[env].remove(hid)
            if moving:
                require(hid not in members[destination], "已有关联，请刷新服务器列表")
                members[destination].append(hid)
    app["servers"] = members
    action = "移动应用服务器" if moving else "添加应用服务器" if adding else "移出应用服务器"
    log(s, action, app["ns"], app["name"]+" · "+ENV[destination if moving else env]+"环境 · "+"、".join(names))
    return {}



def prepare(s, data, inventory, keys=None, store=None):
    action = field(data, "action")
    if action in ("sourceKey", "sourceCheck"):
        ns = field(data, "ns", NAME)
        one(s["namespaces"], ns)
        key = field(data, "key", NAME)
        repo = field(data, "repo", REPO, 240)
        app = next((a for a in s["apps"] if a["ns"]==ns and a["key"]==key), None)
        require((app and app["id"]==data.get("app")) or (not app and not data.get("app")),
                "该标识已存在或不匹配，请到对应应用的构建设置查看")
        bound = app["src"] if app and app["src"]["credential"] == MANAGED else None
        require(keys is not None, "未启用应用密钥管理")
        if action == "sourceCheck":
            branch = source_branch(data)
            public = bound or keys.public(ns, key, repo)
            require(field(data, "fingerprint") == public["fingerprint"], "应用公钥已变化，请重新核对")
            if inventory is None:
                return {"state": "demo"}
            return keys.check_branch(ns, key, dict(public, repo=repo, branch=branch))
        return keys.generate(ns, key, repo, bound)
    if action in ("domain", "account", "sync", "claim"):
        from cloud import register as cloud_register
        return cloud_register(s, data, inventory)
    if action in ("namespace", "app", "host", "middleware"):
        return {"id": register(s, action, data, inventory, keys)}
    app = one(s["apps"], data["app"])
    require(data.get("ns") == app["ns"], "应用与当前命名空间不一致")
    env = data.get("env", "test")
    require(env in ENV or (env == "common" and action in ("config", "restoreConfig")), "环境无效")
    ns = app["ns"]
    if action in ("addAppServers","removeAppServers","moveAppServers"):
        return change_servers(s,app,field(data,"env"),data.get("hosts"),action=="addAppServers",
                              moving=action=="moveAppServers")
    if action == "refillApp":
        require(field(data, "key", NAME) == app["key"] and can_refill(s, app),
                "该应用已使用或标识不匹配，无法从头填写")
        name = field(data, "name", size=35)
        app.update(name=name, **app_fields(data, ns, inventory, keys, app["key"], app["src"]))
        log(s, "重新填写应用", ns, app["key"] + " · " + name)
        return {"id": app["id"]}
    if action == "source":
        app["src"] = source(data, ns, inventory, keys, app["key"], app["src"])
        log(s, "更新构建来源", ns, app["name"] + " · " + app["src"]["branch"])
        return {}
    if action in ("config", "restoreConfig"):
        row = configure(app, env, data, store)
        detail = app["name"] + " · " + ENV.get(env, "通用") + " " + row["c"]
        if env == "common":
            detail += "".join(" · " + ENV[k] + " " + v for k,v in row["affected"].items())
        if action == "restoreConfig":
            detail += " · 恢复自 " + row["restoredFrom"]
        log(s, "恢复配置" if action == "restoreConfig" else "保存配置", ns,
            detail + " · 变更 " + str(len(row["changed"])) + " 项")
        return {"config": row["c"]}
    require(action in ("build", "buildDeploy", "buildProd", "deploy", "restart", "rollback", "promote"),
            "未知任务")
    require(not any(j["status"] == "running" for j in s["jobs"]), "已有任务执行中，请等待完成")
    initialize_releases(s, app)
    require("base" not in data and "release" not in data, "版本号由平台自动生成，请刷新页面")
    releasing = action in ("promote", "buildProd")
    building = action in ("build", "buildDeploy", "buildProd")
    milestone = data.get("milestone", False)
    require(type(milestone) is bool and (releasing or not milestone), "里程碑仅用于新正式发布")
    src = app["src"]
    if releasing:
        require(env == "prod", "请指定正式环境")
        require(not release_window(s, app)[1], "已有待核对的正式包，请先核对并续发")
        v = numbers(app)["milestone" if milestone else "normal"]
        require(not any(b["v"].lstrip("V") == v for b in app["versions"]), "正式版本号已使用")
        if action == "buildProd":
            require(not test_instances(s, app), "已有测试实例，请从验活通过的测试包发布")
        else:
            promote(s, app, data.get("version", app["latest"]), v, milestone)
            src = version(app, v)["src"]
    elif building:
        require(env == "test", "请选择测试环境")
        v = numbers(app)["test"]
    else:
        v = field(data, "version") if action == "deploy" or (action == "rollback" and data.get("version")) else ""
    hosts = data.get("hosts", [])
    require(isinstance(hosts, list) and len(hosts) == len(set(hosts)), "主机列表有误")
    require((not hosts) if action == "build" else bool(hosts), "请选择目标服务器")
    targets = [target(s, app, env, hid, action, v) for hid in hosts]
    if inventory is not None:
        from remote import deployment_socket
        for hid in hosts:
            deployment_socket(inventory, one(s["hosts"], hid))
    for t in targets:
        t["steps"] = {k:"queued" for k in ("upload","deploy","start","verify")}
    job = dict(id=identity(), time=int(time.time()), app=app["id"], env=env, action=action,
               targets=targets, status="running", events=[], version=v, src=src, milestone=milestone,
               steps={k:"queued" for k in ("pull","compile","package")} if building else {},
               note=str(data.get("note", ""))[:160])
    if building:
        job["config"] = app["configs"][env][-1]["c"]
    s["jobs"].insert(0, job)
    return {"job": job["id"]}


def plan(app, env, snap):
    if snap is None:
        return None
    b = version(app, snap["v"])
    cfg = one(app["configs"][env], snap["c"], "c")
    return dict(namespace=app["ns"], app=app["key"], env=env, kind=b["kind"],
                port=app["port"], path=app["path"], version=snap["v"], config=snap["c"],
                values=cfg["values"], digest=b["digest"], image=b["image"], ref=b["ref"])


def simulate(src, seed):
    digest = hashlib.sha256(seed.encode()).hexdigest()
    kind = src["kind"]
    image = "sha256:" + hashlib.sha256(digest.encode()).hexdigest() if kind == "image" else ""
    return dict(schema=1, digest=digest, image=image, kind=kind, commit=digest[:40],
                size=86402560 if image else 26783322,
                ref=digest + (".tar" if image else "." + kind))


def applied(s, app, t, env, report):
    cur = instance(s, app["id"], t["host"])
    if not cur:
        cur = dict(app=app["id"], host=t["host"], previous=None)
        s["instances"].append(cur)
    if env == "prod" and (t["v"], t["c"]) != (cur.get("v"), cur.get("c")):
        cur["previous"] = t["before"]
    if env == "prod":
        build = version(app, t["v"])
        publish(app, build, int(time.time()))
        app["live"] = t["v"]
    cur.update(env=env, v=t["v"], c=t["c"], updated=int(time.time()), checked=int(time.time()), **report)
