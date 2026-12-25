"""Fixed products, server-side enrollment and the isolated middleware worker."""
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import time
import urllib.request

import cloud
import model as m
import remote

SCRIPT = Path(__file__).with_suffix(".sh")
CATALOG = {
    "redis": dict(name="Redis", port=6379, user="default", versions=["8", "7.4", "7.2", "6.2"]),
    "mysql": dict(name="MySQL", port=3306, user="root", versions=["8.4", "8.0", "9"]),
    "postgres": dict(name="PostgreSQL", port=5432, user="postgres", versions=["18", "17", "16", "15"]),
}
VERSION = r"[1-9][0-9]{0,2}(?:\.(?:0|[1-9][0-9]{0,2})){0,3}"
OPS = {"install": "安装", "check": "检测", "stop": "停止", "start": "启动"}
STAGES = {"pull": "拉取官方镜像", "create": "创建数据目录、配置和容器",
          "start": "启动服务", "wait": "验证服务连接", "stop": "停止服务"}
ERRORS = {
    "os": "支持 Linux 和 macOS", "arch": "支持 x86_64 与 ARM64 架构",
    "docker": "请确认目标机 Docker 已启动且当前账号有使用权限",
    "context": "需要目标机本地的 Linux 容器引擎", "path": "请确认执行账号拥有 /var/lib/cloudship-mid 目录并有写入权限",
    "exists": "已有同名目录或容器，已保留原有数据，请核对目标机",
    "missing": "找不到匹配的受管容器，请核对目标机",
    "pull": "镜像拉取失败，请检查版本、架构和镜像源",
    "secret": "生成初始密码失败", "create": "创建容器失败，请检查目录挂载和 Docker 配置",
    "start": "启动失败，请检查端口、挂载和可用内存后重新检测",
    "stop": "停止失败，请重新检测", "health": "连接验证未通过，请稍后检测并查看目标机容器日志",
}


def parse_versions(text):
    latest, versions = None, []
    for line in text.splitlines():
        if line.startswith("Tags:"):
            tags = [t.strip() for t in line[5:].split(",")]
            numeric = [v for v in tags if "." in v and re.fullmatch(VERSION, v)]
            if numeric:
                exact = max(numeric, key=lambda v: v.count("."))
                if exact not in versions:
                    versions.append(exact)
                if "latest" in tags:
                    latest = exact
    m.require(latest, "清单无正式版本")
    return dict(latest=latest, versions=versions)


def versions(key, demo):
    m.require(isinstance(key, str) and key in CATALOG, "请选择中间件")
    if demo:
        return dict(latest={"redis": "8.0.2", "mysql": "8.4.5", "postgres": "17.5"}[key],
                    versions=CATALOG[key]["versions"])
    for base in ("https://api.github.com/repos/docker-library/official-images/contents/library/",
                 "https://raw.githubusercontent.com/docker-library/official-images/master/library/"):
        req = urllib.request.Request(base + key, headers={"Accept": "application/vnd.github.raw+json",
                                                        "User-Agent": "Cloudship"})
        try:
            with urllib.request.urlopen(req, timeout=6) as response:
                return parse_versions(response.read(128 * 1024).decode())
        except (ValueError, OSError):
            continue
    raise ValueError("无法读取官方版本清单，请稍后重试或手动填写数字版本号")


def route(host, inventory):
    m.require(cloud.eligible(host), "服务器未接入、已停机或地址有变化")
    if inventory is None:
        return "demo"
    if host.get("monitorOnly") or host["id"] == inventory.get("controllerHost"):
        m.require(host["id"] == inventory.get("controllerHost") and os.getenv("CLOUDSHIP_MIDDLEWARE_SOCKET"),
                  "此主机仅启用监控，尚未单独授权中间件操作")
        return "local"
    remote.check_host(inventory, host)
    return "ssh"


def describe(host, inventory):
    try:
        local = route(host, inventory) == "local"
        return dict(root="/var/lib/cloudship-mid", local=local)
    except ValueError as exc:
        return dict(error=str(exc))


def event(item, text):
    item["events"].append(dict(time=int(time.time()), text=text))
    item["events"] = item["events"][-60:]


def prepare(state, data, inventory):
    ns = m.field(data, "ns")
    op = m.field(data, "operation")
    m.require(op in OPS, "中间件操作无效")
    allowed = {"ns", "rev", "action", "id", "operation"}
    if op == "install":
        allowed.update(("product", "host", "version"))
    m.require(set(data) <= allowed, "安装目录、镜像和端口由平台统一管理")
    if op == "install":
        host = m.one(state["hosts"], data.get("host"))
        key = m.field(data, "product")
        m.require(key in CATALOG, "请选择支持的中间件")
        version = m.field(data, "version", VERSION)
        spec = CATALOG[key]
        item = next((v for v in state["middleware"] if v["host"] == host["id"]
                     and v.get("product") == key), None)
    else:
        item = m.one(state["middleware"], data.get("id"))
        m.require(item.get("product") in CATALOG and item["ns"] == ns, "该记录不属于当前空间的受管实例")
        host = m.one(state["hosts"], item["host"])
        m.require(item["env"] == host["env"], "服务器环境已变化，请核对")
        m.require(item.get("managed") or op == "check", "请先检测目标机上的容器")
    m.require(host["ns"] == ns, "中间件和服务器必须在同一空间")
    location = describe(host, inventory)
    m.require("error" not in location, location.get("error"))
    m.require(not item or not item.get("operation"), "已有操作执行中，请稍后再试")
    if op == "install":
        m.require(not item or not item.get("managed"), "该服务器上已有此实例，请勿重复安装")
        m.require(not item or item.get("status") != "unknown", "上次操作中断，请先检测")
        occupied = {i["app"] for i in state["instances"] if i["host"] == host["id"]}
        occupied.update(j["app"] for j in state["jobs"] if j["status"] == "running"
                        and any(t["host"] == host["id"] for t in j["targets"]))
        m.require(not any(a["id"] in occupied and a["port"] == spec["port"] for a in state["apps"]),
                  "目标端口已分配给应用")
        if not item:
            item = dict(id=m.identity(), ns=ns, host=host["id"], env=host["env"], product=key,
                        kind=spec["name"], name=spec["name"], managed=False, events=[])
            state["middleware"].insert(0, item)
        item.update(version=version, port=spec["port"], path=location["root"] + "/" + key)
    item.update(operation=op, updated=int(time.time()))
    event(item, OPS[op] + " " + item["kind"] + " " + item["version"] + " · " + host["name"])
    m.log(state, OPS[op] + "中间件", ns, item["events"][-1]["text"])
    return {"middleware": item["id"]}


def arguments(task):
    # The worker validates again independently of the HTTP controller.
    m.require(set(task) == {"operation", "product", "version", "id"}, "参数无效")
    op, key = task["operation"], task["product"]
    m.require(op in OPS and key in CATALOG and re.fullmatch(VERSION, task["version"])
              and re.fullmatch("[a-f0-9]{12}", task["id"]), "参数无效")
    return [op, key, task["version"], task["id"], str(CATALOG[key]["port"])]


def worker():
    # A single systemd socket connection. No caller-supplied paths, Docker arguments or shell text.
    task = json.loads(sys.stdin.buffer.readline(1024))
    args = ["probe", "redis", "1", "000000000000", "6379"] if task == {"operation": "probe"} else arguments(task)
    os.environ["DOCKER_HOST"] = "unix:///run/user/%s/docker.sock" % os.getuid()
    os.environ.pop("DOCKER_CONTEXT", None)
    os.environ["CLOUDSHIP_OFFICIAL_ECR"] = "1"
    os.execv("/bin/sh", ["sh", str(SCRIPT), *args])


def local_messages(task):
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
        conn.settimeout(1200)
        conn.connect(os.environ["CLOUDSHIP_MIDDLEWARE_SOCKET"])
        conn.sendall(json.dumps(task).encode() + b"\n")
        conn.shutdown(socket.SHUT_WR)
        with conn.makefile("rb") as stream:
            for line in stream:
                yield line.decode().strip()


def messages(location, host, item):
    task = {k: item[k] for k in ("operation", "product", "version", "id")}
    args = arguments(task)
    if location == "demo":
        yield "lc:platform:Linux:x86_64"
        for stage in (["pull", "create", "start", "wait"] if args[0] == "install" else [args[0]]):
            time.sleep(0.35)
            yield "lc:" + stage
        yield "lc:managed:" + item["version"]
        stopped = args[0] == "stop" or (args[0] == "check" and item.get("status") == "stopped")
        yield "lc:stopped" if stopped else "lc:running"
    elif location == "local":
        yield from local_messages(task)
    else:
        command = remote.ssh_command(host["name"], "sh -s -- " + " ".join(args))
        with SCRIPT.open("rb") as script:
            result = subprocess.run(command, stdin=script, stdout=subprocess.PIPE,
                                    stderr=subprocess.DEVNULL, timeout=1200)
        yield from result.stdout.decode(errors="replace").splitlines()
        m.require(result.returncode == 0, "请核对 SSH 连接和目标机执行状态")


def run(state, item, inventory, progress):
    host = m.one(state["hosts"], item["host"])
    location = route(host, inventory)
    m.require((item["ns"], item["env"]) == (host["ns"], host["env"]), "目标主机归属已变化")
    confirmed, result = False, None
    for line in messages(location, host, item):
        # Never persist SSH or Docker output. Translate only known protocol messages.
        platform = re.fullmatch("lc:platform:(Linux|macOS):(x86_64|ARM64)", line)
        if platform:
            name = " · ".join(platform.groups())
            progress("识别到 " + name, platform=name)
        elif line.startswith("lc:error:"):
            raise ValueError(ERRORS.get(line[9:], "执行失败，请核对目标机"))
        elif line.startswith("lc:managed:") and re.fullmatch(VERSION, line[11:]):
            confirmed = True
            progress("已确认受管容器", managed=True, version=line[11:])
        elif line in ("lc:running", "lc:stopped"):
            result = line[3:]
        elif line.startswith("lc:") and line[3:] in STAGES:
            progress(STAGES[line[3:]])
    m.require(confirmed and result, "未收到完整回执，请先检测目标机")
    return result


if __name__ == "__main__":
    worker()
