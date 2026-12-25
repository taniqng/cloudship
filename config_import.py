"""Run the pinned project adapter and merge only the reviewed, scope-bound defaults."""
import json
from pathlib import Path
import secrets
import subprocess
import sys
import tarfile
import tempfile
import threading
import time

from appkeys import MANAGED
from cloudship_cli import (CONFIG_DATA_PATH, CONFIG_EXAMPLE, CONFIG_SCOPES, CONFIG_SCRIPT,
                           CONFIG_SCRIPT_PATH)
import model as m
from runner import validate_private

FILES = (CONFIG_SCRIPT_PATH, CONFIG_DATA_PATH)
MAX_DATA = 512 * 1024


def validate_section(section):
    from ai_engine import SENSITIVE
    m.require(isinstance(section, dict) and set(section) == {"values", "privateKeys"},
              "配置清单每个范围应包含 values 和 privateKeys")
    values, names = section["values"], section["privateKeys"]
    m.require(isinstance(names, list) and all(isinstance(k, str) for k in names)
              and len(set(names)) == len(names), "请检查私密配置键名列表，不能重复或包含值")
    validate_private(dict.fromkeys(names, ""))
    validate_private(values, label="普通")
    m.require(not set(names).intersection(values) and not any(k.startswith("BUILD_PUBLIC_") for k in names),
              "普通项与私密项冲突，请核对配置清单")
    m.require(not any(SENSITIVE.search(v) for v in values.values()), "清单中疑似含有凭据，请移除私密值后重试")
    m._validate_snapshot(values, dict.fromkeys(names, ""))
    return section


def _read_files(stream):
    found = {}
    with tarfile.open(fileobj=stream, mode="r:") as archive:
        for entry in archive:
            if entry.name not in FILES:
                continue
            m.require(entry.isfile() and not entry.issparse() and entry.name not in found
                      and 0 < entry.size <= MAX_DATA, "脚本和清单须为不重复的普通文件，每个不超过 512 KiB")
            found[entry.name] = archive.extractfile(entry).read()
    return found


def _run(files, scope):
    m.require(scope in CONFIG_SCOPES, "配置范围无效")
    m.require(CONFIG_SCRIPT_PATH in files, "项目还没有 scripts/cloudship-config，请按配置接入规范生成后提交。")
    m.require(files[CONFIG_SCRIPT_PATH].replace(b"\r\n", b"\n") == CONFIG_SCRIPT.encode(),
              "脚本与云舟标准模板不一致，已停止执行。请按配置接入规范重新生成脚本。")
    m.require(CONFIG_DATA_PATH in files, "项目缺少 config/cloudship-import.json，请补充对应范围的配置清单。")
    # No checkout, shell, repository modules, credentials or inherited environment.
    with tempfile.TemporaryDirectory(prefix="cs-config-") as folder:
        for name in FILES:
            target = Path(folder) / name
            target.parent.mkdir()
            target.write_bytes(files[name])
        result = subprocess.run([sys.executable, "-I", "-B", "-S", CONFIG_SCRIPT_PATH, scope],
                                cwd=folder, env={}, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, timeout=5)
    m.require(result.returncode == 0 and len(result.stdout) <= MAX_DATA,
              "配置脚本未返回有效结果，请检查清单格式、重复键和三个配置范围。")
    try:
        data = json.loads(result.stdout)
    except (ValueError, RecursionError):
        raise ValueError("配置脚本返回格式不正确") from None
    m.require(isinstance(data, dict) and data.pop("scope", None) == scope, "脚本返回的配置范围不一致")
    return validate_section(data)


def _target(state, data):
    app = m.one(state["apps"], m.field(data, "app"))
    m.require(app["ns"] == data.get("ns"), "应用与当前命名空间不一致")
    scope = data.get("env")
    m.require(scope in CONFIG_SCOPES, "配置范围无效")
    current = app["configs"].get(scope, [{"c": "C1", "values": {}}])[-1]
    m.require(state["rev"] == data.get("rev") and current["c"] == data.get("base"),
              "配置或应用已变化，请刷新后重新导入")
    return app, scope, current


class ConfigImports:
    def __init__(self, ctrl):
        self.ctrl = ctrl
        self.slots = threading.BoundedSemaphore(2)
        self.previews = {}

    def _source(self, app, scope):
        ctrl, src = self.ctrl, app["src"]
        if ctrl.demo:
            return {CONFIG_SCRIPT_PATH: CONFIG_SCRIPT.encode(),
                    CONFIG_DATA_PATH: json.dumps(CONFIG_EXAMPLE).encode()}, "演示项目"
        # An AI build can exist only in the immutable development archive, without a Git push.
        with ctrl.lock:
            snapshot = ctrl.db.execute("""SELECT s.digest, r.status, s.base FROM flow_sources s
                JOIN flow_runs r ON r.id=s.run WHERE r.app=? AND r.ns=? AND r.repo=? AND r.branch=?
                AND s.kind=? AND s.revision>0 AND (r.status IN ('accepted','published')
                OR ((r.status='testing' OR (r.status='failed' AND r.failedStage='deploying')) AND ?='test'))
                ORDER BY (r.status='published'),r.updated DESC,r.rowid DESC,s.revision DESC LIMIT 1""",
                (app["id"], app["ns"], src["repo"], src["branch"], src["kind"], scope)).fetchone()
        if snapshot and snapshot[1] != "published":
            with ctrl.development.source_path(snapshot[0]).open("rb") as stream:
                files = _read_files(stream)
            if CONFIG_SCRIPT_PATH in files:
                return files, "研发快照 · " + snapshot[0][:10]
        m.require(src.get("credential") == MANAGED and ctrl.keys,
                  "请先在「构建设置」中为当前应用绑定只读仓库公钥。")
        with tempfile.TemporaryFile() as stream:
            commit = ctrl.keys.archive(app["ns"], app["key"], src, stream, paths=FILES)
            files = _read_files(stream) if stream.peek(1) else {}
        if snapshot and snapshot[1] == "published" and snapshot[2] == commit:
            with ctrl.development.source_path(snapshot[0]).open("rb") as stream:
                published = _read_files(stream)
            if CONFIG_SCRIPT_PATH in published:
                return published, "已发布快照 · " + snapshot[0][:10]
        return files, src["branch"] + " · " + commit[:10]

    def preview(self, data):
        app, scope, current = _target(self.ctrl.read(), data)
        m.require(self.slots.acquire(blocking=False), "正在读取其他项目的配置，请稍后重试")
        try:
            files, source = self._source(app, scope)
            result = _run(files, scope)
        except (OSError, subprocess.SubprocessError, tarfile.TarError, EOFError):
            raise ValueError("暂时无法读取配置脚本，请检查应用分支或稍后重试") from None
        finally:
            self.slots.release()
        # Never preview a public replacement for an existing secret, even an inherited one.
        protected = set(current.get("privateKeys", []))
        blocked = sorted(protected.intersection(result["values"]))
        values = {k: v for k, v in result["values"].items() if k not in protected}
        with self.ctrl.lock:
            _target(self.ctrl.read(), data)
            now = time.monotonic()
            self.previews = {k: v for k, v in self.previews.items() if v["expires"] > now}
            if len(self.previews) >= 32:
                self.previews.pop(next(iter(self.previews)))
            token = secrets.token_urlsafe(24)
            self.previews[token] = dict(app=app["id"], scope=scope, rev=data["rev"], expires=now+900,
                                        values=dict(values), source=source)
        return dict(preview=token, scope=scope, source=source, values=values,
                    privateKeys=result["privateKeys"], protected=blocked)

    def apply(self, state, data):
        # Controller.write holds the state lock and the encrypted config transaction.
        app, scope, current = _target(state, data)
        item = self.previews.get(m.field(data, "preview"))
        m.require(item and item["expires"] > time.monotonic() and item["app"] == app["id"]
                  and item["scope"] == scope and item["rev"] == state["rev"], "预览已失效，请重新导入")
        keys = data.get("keys")
        m.require(isinstance(keys, list) and 0 < len(keys) <= 100
                  and all(isinstance(k, str) and k in item["values"] for k in keys)
                  and len(set(keys)) == len(keys), "请勾选预览中的配置项")
        own = current.get("ownKeys", current["values"])
        values = {k: v for k, v in current["values"].items() if k in own}
        values.update({k: item["values"][k] for k in keys if current["values"].get(k) != item["values"][k]})
        row = m.configure(app, scope, dict(values=values, scopeOnly=True, base=current["c"]), self.ctrl.configs)
        row["importSource"] = item["source"]
        m.log(state, "导入配置", app["ns"], f'{app["name"]} · {m.ENV.get(scope, "通用")} {row["c"]} · '
              f'{item["source"]} · 变更 {len(row["changed"])} 项')
        return {"config": row["c"]}
