#!/usr/bin/env python3
"""Cloudship Linux runner v1. A generated script appends an immutable plan."""
import fcntl
import hashlib
import http.client
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time

HOME = Path.home() / ".cloudship"
PRIVATE_LIMIT = 48 * 1024


def validate_private(values, label='私密'):
    """Shared by the controller, the standalone CLI and the deployed runner."""
    if not isinstance(values, dict) or len(values) > 100:
        raise ValueError(label + "配置限 100 项")
    for key, value in values.items():
        if (not isinstance(key, str) or not re.fullmatch(r"[A-Z][A-Z0-9_]{0,63}", key)
                or key.startswith(("CS_", "LD_", "DYLD_"))
                or key in ("SERVER_PORT", "PATH", "HOME", "ENV", "BASH_ENV", "IFS", "SHELLOPTS",
                           "BASHOPTS", "JAVA_HOME", "JRE_HOME", "JAVA_TOOL_OPTIONS", "JAVA_OPTS",
                           "CATALINA_BASE", "CATALINA_HOME", "CATALINA_TMPDIR", "CATALINA_PID",
                           "CATALINA_OPTS", "JDK_JAVA_OPTIONS", "NODE_OPTIONS", "PYTHONHOME", "PYTHONPATH")):
            raise ValueError(label + "配置键无效或为系统保留变量")
        if (not isinstance(value, str) or value != value.strip()
                or re.search(r"[\x00-\x1f\x7f-\x9f\u2028\u2029\ud800-\udfff\ufdd0-\ufdef\ufeff]", value)
                or any((ord(c) & 0xffff) in (0xfffe, 0xffff) for c in value)
                or len(value.encode("utf-8")) > 4096):
            raise ValueError(label + "值须为单行 UTF-8 文本，不能含首尾空白或控制字符，限 4096 字节")
    if len(json.dumps(values, ensure_ascii=False).encode("utf-8")) > 48 * 1024:
        raise ValueError(label + "配置总量不能超过 48 KiB")
    return values


def read_private(stream):
    frame = stream.readline(PRIVATE_LIMIT + 1)
    try:
        if frame.endswith(b"\n"):
            values = validate_private(json.loads(frame.decode("utf-8")))
            if values:
                return values
    except (ValueError, RecursionError):
        pass
    raise ValueError("Invalid private configuration frame")


def command(*args, timeout=60, allow_failure=False):
    result = subprocess.run(args, stdin=subprocess.DEVNULL, capture_output=True,
                            timeout=timeout, text=True)
    if result.returncode and not allow_failure:
        raise RuntimeError(" ".join(args[:2]) + " exit=" + str(result.returncode))
    return result.stdout.strip()


def probe(plan):
    report = dict(health="down", observed=None, config=None, stats={})
    conn = http.client.HTTPConnection("127.0.0.1", plan["port"], timeout=2)
    try:
        conn.request("GET", plan["path"])
        response = conn.getresponse()
        if response.status != 200:
            return report
        report["health"] = "unknown"
        data = json.loads(response.read(16384))
        if not isinstance(data, dict):
            return report
        for key in ("rps", "p95", "errors", "uptime"):
            value = data.get(key)
            if type(value) in (int, float) and 0 <= value < 1e12 and math.isfinite(value):
                report["stats"][key] = value
        if data.get("status") != "UP":
            report["health"] = "down"
            return report
        if not all(isinstance(data.get(k), str) and data[k] for k in ("version", "config", "digest")):
            return report
        # Do not copy arbitrary application text (including accidental secret
        # values) from a malformed readiness response to the controller.
        if re.fullmatch(r"V?[0-9]+(?:\.[0-9]+){1,2}", data["version"]):
            report["observed"] = data["version"][:30]
        if re.fullmatch(r"C[0-9]+", data["config"]):
            report["config"] = data["config"][:30]
        report["digest"] = plan["digest"] if data["digest"] == plan["digest"] else None
        matches = all(data[k] == plan[k] for k in ("version", "config", "digest"))
        report["health"] = "up" if matches else "drift"
    except (OSError, ValueError, http.client.HTTPException):
        pass
    finally:
        conn.close()
    return report



# Read privately on the deployed host, without installing an agent or exporting arbitrary labels.
_REQUEST_METRIC = re.compile(
    r"(cloudship_http_(?:requests|duration_seconds_(?:sum|min|max|p95)|slow_requests|slow_max_seconds)"
    r"|http_(?:server_requests_seconds|(?:server_)?request_duration_seconds)_(?:count|sum)"
    r"|http_requests_total|process_start_time_seconds)"
    r"(?:\{(.*)\})?[ \t]+(\S+)(?:[ \t]+\d+)?[ \t]*")
_LABEL = re.compile(r'(window|method|operation)="([a-zA-Z0-9_.-]{1,48})"')


def request_metrics(port):
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=1.5)
    try:
        connection.request("GET", "/metrics", headers={"Accept":"text/plain; version=0.0.4", "Accept-Encoding":"identity"})
        response = connection.getresponse()
        if response.status != 200 or response.getheader("Content-Type","").split(";")[0].strip() != "text/plain":
            return ""
        raw = response.read(524289)
        if len(raw) > 524288:
            return ""
        lines = []
        totals = {}
        for line in raw.decode("utf-8").splitlines():
            if not line.startswith(("cloudship_http_", "http_", "process_start_time_seconds")):
                continue
            match = _REQUEST_METRIC.fullmatch(line)
            if not match:
                continue
            key, labels, sample = match.groups()
            value = float(sample)
            if not 0 <= value < 1e18:
                return ""
            if key.startswith("cloudship_http_"):
                fields = [s.strip() for s in (labels or "").split(",")]
                if not all(_LABEL.fullmatch(s) for s in fields):
                    continue
                if len(lines) >= 64:
                    return ""
                lines.append(key+"{"+",".join(fields)+"} "+str(value))
            else:
                # Only transport the instance total. Drop request paths, IDs and other labels.
                totals[key] = totals.get(key,0) + value
        return "\n".join(lines+[k+" "+str(v) for k,v in totals.items()])
    except (OSError, ValueError, OverflowError, http.client.HTTPException):
        return ""
    finally:
        connection.close()


def monitor_app(plan):
    result = probe(plan)
    if result["health"] == "up":
        selected = request_metrics(plan["port"])
        if selected:
            result["metrics"] = selected
    return result



def cpu_sample():
    values = list(map(int, Path("/proc/stat").read_text().splitlines()[0].split()[1:9]))
    return sum(values), values[3] + values[4]


def monitor(plans):
    t0, i0 = cpu_sample()
    mem = {line.split(":")[0]: int(line.split()[1])
           for line in Path("/proc/meminfo").read_text().splitlines()}
    disk = shutil.disk_usage(Path.home())
    time.sleep(0.4)
    t1, i1 = cpu_sample()
    return dict(cpu=round(100 * (1 - (i1 - i0) / max(1, t1 - t0)), 1),
                memory=round(100 * (1 - mem["MemAvailable"] / mem["MemTotal"]), 1),
                disk=round(100 * disk.used / disk.total, 1),
                totalGB=round(disk.total / 2**30), ramGB=round(mem["MemTotal"] / 2**20, 1),
                cores=os.cpu_count(), load=round(os.getloadavg()[0], 2),
                reports={p["app"]: monitor_app(p) for p in plans})


def name(plan):
    return "cs-" + ".".join(plan[k] for k in ("namespace", "app", "env"))


def import_image(archive, image):
    """Classic Docker addresses the config. A containerd store can use the manifest."""
    command("docker", "image", "load", "--input", str(archive), timeout=600)
    def exists(identifier):
        return command("docker", "image", "inspect", "--format", "{{.Id}}", identifier,
                       allow_failure=True) == identifier
    if exists(image):
        return image
    with tarfile.open(archive, "r:") as payload:
        def read_json(path, digest=None):
            item = payload.getmember(path)
            if not item.isfile() or item.size > 2 * 1024 * 1024:
                raise RuntimeError("Invalid image metadata")
            data = payload.extractfile(item).read()
            if digest and "sha256:" + hashlib.sha256(data).hexdigest() != digest:
                raise RuntimeError("Image manifest mismatch")
            return json.loads(data)
        for entry in read_json("index.json")["manifests"]:
            digest = entry["digest"]
            if not re.fullmatch(r"sha256:[a-f0-9]{64}", digest):
                continue
            meta = read_json("blobs/sha256/" + digest[7:], digest)
            if meta.get("config", {}).get("digest") == image and exists(digest):
                return digest
    raise RuntimeError("Imported image ID mismatch")


def discard_private(folder):
    # A historical rollback re-delivers the archived configuration from the
    # controller. Only the active release needs to retain the decrypted file.
    marker = folder / ".private"
    if marker.is_file():
        (folder / "app.env").unlink(missing_ok=True)
        marker.unlink()


def stage(base, plan, stream, progress=None, private=None):
    if private is not None and validate_private(private).keys() & plan["values"].keys():
        raise ValueError("Ambiguous configuration keys")
    builds = base / "releases"
    builds.mkdir(exist_ok=True)
    folder = Path(tempfile.mkdtemp(dir=builds))
    if plan["kind"] in ("image", "war", "jar"):
        filename = "image.tar" if plan["kind"] == "image" else "app.jar"
        if plan["kind"] == "war":
            (folder / "webapps").mkdir()
            filename = "webapps/ROOT.war"
        sha = hashlib.sha256()
        with (folder / filename).open("wb") as out:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                sha.update(block)
                out.write(block)
        if sha.hexdigest() != plan["digest"]:
            raise ValueError("SHA-256 mismatch")
        if progress:
            progress("deploy")
        if plan["kind"] == "image":
            actual = import_image(folder / filename, plan["image"])
            (folder / "image.id").write_text(actual)
        else:
            command("systemctl", "--user", "cat", name(plan) + ".service")
    env = dict(plan["values"], CS_VERSION=plan["version"], CS_CONFIG=plan["config"],
               CS_DIGEST=plan["digest"], CS_ENV=plan["env"], SERVER_PORT=str(plan["port"]))
    (folder / "plan.json").write_text(json.dumps(plan))
    if private:
        (folder / ".private").touch(exist_ok=False)
        env.update(private)
    # Distinguish explicitly managed fields from host/image defaults, even for empty strings.
    runtime_keys = {k for k in plan["values"] if not k.startswith("BUILD_PUBLIC_")}
    runtime_keys.update(private or {})
    env["CS_CONFIG_KEYS"] = ",".join(sorted(runtime_keys))
    # Docker env files take literal values. Quote nontrivial systemd values, including
    # ordinary JSON, URLs and whitespace, with the same escaping as private values.
    if plan["kind"] != "image":
        for key, value in env.items():
            if (private and key in private) or not re.fullmatch(r"[A-Za-z0-9_./:@,+=%-]*", value):
                env[key] = '"' + re.sub(r'["\\$`]', lambda m: "\\" + m.group(), value) + '"'
    try:
        fd = os.open(folder / "app.env", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as output:
            output.writelines(f"{k}={v}\n" for k, v in env.items())
    except Exception:
        discard_private(folder)
        raise
    return folder


def stop(plan):
    unit = name(plan)
    if plan["kind"] == "image":
        # Do not delete containers with a matching name but no ownership label.
        label = command("docker", "inspect", "-f", '{{index .Config.Labels "cloudship.unit"}}',
                        unit, allow_failure=True)
        if label == unit:
            command("docker", "stop", "--time", "25", unit)
            command("docker", "rm", unit)
        elif label:
            raise RuntimeError("container ownership mismatch")
    else:
        command("systemctl", "--user", "stop", unit + ".service")


def start(base, folder, plan, progress=None):
    if progress:
        progress("start")
    link = base / "next"
    link.unlink(missing_ok=True)
    link.symlink_to(folder)
    os.replace(link, base / "current")
    unit = name(plan)
    if plan["kind"] == "image":
        port = plan["port"]
        local_id = folder / "image.id"
        image = local_id.read_text().strip() if local_id.is_file() else plan["image"]
        if not re.fullmatch(r"sha256:[a-f0-9]{64}", image):
            raise RuntimeError("Invalid local image ID")
        command("docker", "run", "-d", "--name", unit, "--label", "cloudship.unit=" + unit,
                "--restart", "unless-stopped", "--env-file", str(folder / "app.env"),
                "--publish", f"127.0.0.1:{port}:{port}", image)
    else:
        command("systemctl", "--user", "start", unit + ".service")
    if progress:
        progress("verify")
    consecutive = 0
    for _ in range(30):
        report = probe(plan)
        consecutive = consecutive + 1 if report["health"] == "up" else 0
        if consecutive >= 2:
            return report
        time.sleep(2)
    raise RuntimeError("readiness=" + report["health"])


def prune_releases(base, current, plan):
    """Only remove this instance's own staged directories after a healthy switch."""
    try:
        folders = sorted((base / "releases").glob("tmp*"), key=lambda x:x.stat().st_mtime_ns, reverse=True)
    except OSError:
        return
    kept = {plan["version"]}
    for folder in folders:
        if folder == current or folder.is_symlink() or not folder.is_dir():
            continue
        try:
            older = json.loads((folder / "plan.json").read_text())
            if name(older) != name(plan):
                continue
            discard_private(folder)
            if plan["env"] == "prod" and older["version"] not in kept and len(kept) < 6:
                kept.add(older["version"])
                continue
            shutil.rmtree(folder)
        except (OSError, ValueError, KeyError, TypeError):
            continue


def apply(plan, stream, progress=None, private=None):
    os.umask(0o077)
    base = HOME / name(plan)
    base.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (base / "lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        current = base / "current"
        previous = current.resolve(strict=True) if current.is_symlink() else None
        old = json.loads((previous / "plan.json").read_text()) if previous else None
        if old != plan["expected"]:
            raise RuntimeError("unexpected current plan")
        target = {k: v for k, v in plan.items() if k != "expected"}
        # Keep the running directory for failure recovery, discard old test releases.
        if target["env"] == "test":
            for path in (base / "releases").glob("tmp*"):
                if path.is_dir() and not path.is_symlink() and path.resolve() != previous:
                    shutil.rmtree(path)
        folder = stage(base, target, stream, progress, private)
        if old:
            try:
                stop(old)
            except Exception:
                discard_private(folder)
                raise
        try:
            report = start(base, folder, target, progress)
            prune_releases(base, folder, target)
            return dict(ok=True, report=report)
        except Exception as error:
            message = "私密配置版本启动或验活失败" if private else str(error)
            try:
                stop(target)
                if old:
                    restored = start(base, previous, old)
                    discard_private(folder)
                    return dict(ok=False, error=message, recovery="restored", report=restored)
                current.unlink(missing_ok=True)
                discard_private(folder)
                return dict(ok=False, error=message, recovery="removed")
            except Exception:
                return dict(ok=False, error=message, recovery="unknown")


def run(task):
    try:
        if task["action"] == "monitor":
            result = monitor(task["plans"])
        else:
            progress = (lambda step: print(json.dumps({"step": step}), flush=True)) if task.get("progress") else None
            private = read_private(sys.stdin.buffer) if task.get("privateFrame") else None
            result = apply(task["plan"], sys.stdin.buffer, progress, private)
    except Exception as exc:
        message = "私密配置版本部署失败，请核对目标机状态" if task.get("privateFrame") else str(exc)[:160]
        result = dict(ok=False, error=message, recovery="unknown")
    print(json.dumps(result))
    if result.get("ok") is False:
        sys.exit(1)


def local_worker():
    """One data-only deployment from the controller over a private systemd socket."""
    runtime = "/run/user/%s" % os.getuid()
    os.environ.update(XDG_RUNTIME_DIR=runtime, DOCKER_HOST="unix://" + runtime + "/docker.sock")
    os.environ.pop("DOCKER_CONTEXT", None)
    task = json.loads(sys.stdin.buffer.readline(131072))
    if task == {"action": "probe"}:
        command("docker", "version", "--format", "{{.Server.Version}}", timeout=10)
        print(json.dumps({"ok": True}))
        return
    plan = task["plan"]
    if (task["action"] != "deploy" or plan["env"] not in ("test", "prod")
            or plan["kind"] not in ("image", "jar", "war")
            or not all(re.fullmatch("[a-z][a-z0-9-]{0,29}", plan[k]) for k in ("namespace", "app"))
            or type(plan["port"]) is not int or not 1024 <= plan["port"] <= 65535
            or not re.fullmatch(r"/[a-zA-Z0-9_./-]*", plan["path"])
            or not re.fullmatch("[a-f0-9]{64}", plan["digest"])
            or not re.fullmatch(r"V?[0-9]+(?:\.[0-9]+){1,2}", plan["version"])
            or not re.fullmatch(r"C[0-9]+", plan["config"])):
        raise ValueError("Invalid deployment plan")
    validate_private(plan["values"], label="普通")
    run(task)


if __name__ == "__main__" and sys.argv[1:] == ["--worker"]:
    local_worker()
