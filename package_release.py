"""Content-addressed artifact store. Only a completed CI job can register a version."""
import hashlib
import re
import os
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
STORE = ROOT / ".state" / "artifacts"
NAME = r"[a-z][a-z0-9-]{0,29}"
ROLLBACK_LIMIT = 5
CATALOG_LIMIT = 10


def checksum(path):
    sha = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            sha.update(block)
    return sha.hexdigest()


def package(path, kind, metadata, store=STORE):
    if not re.fullmatch("[0-9a-f]{40,64}", metadata["commit"]) or path.stat().st_size == 0:
        raise ValueError("构建结果不完整")
    image = metadata.get("image", "")
    if kind == "image":
        if not re.fullmatch("sha256:[a-f0-9]{64}", image):
            raise ValueError("缺少镜像 ID")
    elif kind in ("war", "jar"):
        with zipfile.ZipFile(path) as z:
            if any(n.startswith("/") or "\\" in n or ".." in n.split("/") for n in z.namelist()):
                raise ValueError("压缩包中包含不安全路径")
            if kind == "war" and not any(n.startswith("WEB-INF/") for n in z.namelist()):
                raise ValueError("WAR 缺少 WEB-INF/")
            if kind == "jar" and ("META-INF/MANIFEST.MF" not in z.namelist() or
                                  b"main-class:" not in z.read("META-INF/MANIFEST.MF").lower()):
                raise ValueError("JAR 缺少 Main-Class")
    else:
        raise ValueError("制品类型错误")
    digest = checksum(path)
    ref = digest + (".tar" if kind == "image" else "." + kind)
    os.chmod(path, 0o400)
    path.replace(store / ref)
    return dict(schema=1, commit=metadata["commit"], kind=kind, digest=digest,
                image=image, ref=ref, size=(store / ref).stat().st_size)


def production(build):
    return bool(build.get("source") or build.get("direct"))


def release_history(state, app):
    """Activation order is independent of the catalog's first publication order."""
    versions = [b["v"] for b in app["versions"] if production(b) and not b.get("expired")]
    attempted, succeeded = set(), set()
    history = []
    for job in state["jobs"]:
        if job["app"] != app["id"] or job["env"] != "prod":
            continue
        if job["action"] in ("promote", "buildProd"):
            attempted.add(job["version"])
        for target in reversed(job["targets"]):
            if target["status"] == "success":
                v = target["v"]
                if v not in succeeded:
                    history.append(v)
                succeeded.add(v)
    succeeded.update(i["v"] for i in state["instances"] if i["app"] == app["id"])
    published = [v for v in versions if v not in attempted or v in succeeded]
    # Use activation order for recorded releases, also after a rollback.
    if all(v in history for v in published):
        published = [v for v in history if v in published]
    current = app.get("live")
    if current in published:
        published.remove(current)
        published.insert(0, current)
    pending = versions[:1] if versions and versions[0] not in published else []
    return published, pending


def release_window(state, app):
    published, pending = release_history(state, app)
    return published[:ROLLBACK_LIMIT + 1], pending


def number_parts(v):
    return tuple(map(int, v.lstrip("V").split(".")))


def artifact(build):
    # Keep metadata independent of the lifetime of the bytes and host snapshots.
    record = {k: build[k] for k in ("v", "time", "commit", "kind", "digest", "image", "size",
                                  "note", "source", "direct", "milestone", "buildConfig", "buildEnv") if k in build}
    record["src"] = {k: build["src"][k] for k in ("repo", "branch")}
    return record


def initialize_releases(state, app):
    """Import pre-convention releases once. Never rename versions reported by live hosts."""
    if "cursor" in app and "artifacts" in app:
        return
    published, pending = release_history(state, app)
    for build in app["versions"]:
        if build["v"] in pending:
            build["provisional"] = True
    rows = [b for b in app["versions"] if b["v"] in published]
    app["artifacts"] = [artifact(b) for b in rows[:CATALOG_LIMIT]]
    # A rollback may have moved the highest issued number outside the live window.
    issued = set(published)
    for j in state["jobs"]:
        if j["app"] == app["id"] and j["env"] == "prod":
            issued.update(t["v"] for t in j["targets"] if t["status"] == "success")
    major, minor = max([number_parts(v) for v in issued] + [(1, 0)])
    app["cursor"] = f"{major}.{minor}"


def publish(app, build, when):
    """The first verified production host commits the number exactly once."""
    if not build.pop("provisional", False):
        return
    build["time"] = when
    app["artifacts"].insert(0, artifact(build))
    del app["artifacts"][CATALOG_LIMIT:]
    cursor = max(number_parts(app["cursor"]), number_parts(build["v"]))
    app["cursor"] = ".".join(map(str, cursor))


def rollback_options(state, app, inst, window=None):
    """Use only successful snapshots from this specific machine, including legacy journals."""
    if window is None:
        window = release_window(state, app)[0]
    snapshots = [inst.get("previous")]
    for job in state["jobs"]:
        if job["app"] == app["id"] and job["env"] == "prod":
            for t in job["targets"]:
                if t["host"] == inst["host"] and t["status"] == "success":
                    snapshots.extend([t, t.get("before")])
    seen = {inst["v"]}
    options = []
    for snap in snapshots:
        if snap and snap["v"] in window and snap["v"] not in seen:
            options.append(dict(v=snap["v"], c=snap["c"]))
            seen.add(snap["v"])
            if len(options) == ROLLBACK_LIMIT:
                break
    return options


def collect(state, store=STORE):
    """Delete obsolete versions and unshared bytes, keeping version numbers and audit logs."""
    protected, retired = set(), set()
    for app in state["apps"]:
        window, pending = release_window(state, app)
        # Reuse the proposed number only after a confirmed failure with no activation.
        keep = set(window + [app.get("latest")])
        if pending:
            attempt = next(j for j in state["jobs"] if j["app"] == app["id"]
                           and j["action"] in ("promote", "buildProd") and j["version"] == pending[0])
            if attempt["status"] != "failed" or any(t["status"] == "unknown" for t in attempt["targets"]):
                keep.update(pending)
        for inst in state["instances"]:
            if inst["app"] != app["id"]:
                continue
            keep.update([inst["v"], inst.get("observed")])
            if inst.get("previous") and inst["previous"]["v"] not in window:
                inst["previous"] = next(iter(rollback_options(state, app, inst, window)), None)
        for job in state["jobs"]:
            if job["app"] == app["id"] and job["status"] in ("running", "unknown"):
                for target in job["targets"]:
                    if target["status"] in ("running", "unknown", "queued"):
                        keep.add(target["v"])
                        if target.get("before"):
                            keep.add(target["before"]["v"])
        retained = []
        for build in app["versions"]:
            build.pop("retainUntil", None)
            if build["v"] not in keep or build.get("expired"):
                retired.add(build["ref"])
                if production(build):
                    if not build.get("provisional"):
                        app.setdefault("retired", {})[build["v"]] = build.get("source")
                    continue
                build["expired"] = True
            else:
                protected.add(build["ref"])
            retained.append(build)
        app["versions"] = retained
    if store is not None:
        for ref in retired - protected:
            if re.fullmatch(r"[0-9a-f]{64}\.(jar|war|tar)", ref):
                (store / ref).unlink(missing_ok=True)
