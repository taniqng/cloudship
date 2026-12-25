"""Private, single-request channel to the isolated cloud AI service."""
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import socket
import subprocess
import sys
import tarfile
import tempfile

MAX_ARCHIVE = 96 * 1024 * 1024
MAX_HEADER = 8 * 1024 * 1024
SOCKET_PATH = "/run/cloudship-ai.sock"


def transfer(reader, writer, count):
    while count:
        data = reader.read(min(count, 262144))
        if not data:
            raise ConnectionError("AI 工作站连接已断开")
        writer.write(data)
        count -= len(data)


def send(writer, data, archive=None):
    size = archive.stat().st_size if archive else 0
    line = json.dumps([data, size], ensure_ascii=False).encode()
    if len(line) > MAX_HEADER or size > MAX_ARCHIVE:
        raise ValueError("研发任务或源码超过限制，请缩小本批范围")
    writer.write(line + b"\n")
    if archive:
        with archive.open("rb") as source:
            transfer(source, writer, size)
    writer.flush()


def receive(reader, archive=None):
    line = reader.readline(MAX_HEADER+1)
    if not line.endswith(b"\n"):
        raise ConnectionError("AI 工作站连接已断开")
    data, size = json.loads(line)
    if (not isinstance(data, dict) or type(size) is not int or not 0 <= size <= MAX_ARCHIVE
            or (size and archive is None)):
        raise ValueError("工作站数据格式有误")
    if size:
        with archive.open("xb") as f:
            transfer(reader, f, size)
    return data


def safe_name(name):
    path = PurePosixPath(name)
    parts = [part.casefold() for part in path.parts]
    if (not parts or path.is_absolute() or ".." in parts or "\\" in name or ".git" in parts
            or ".state" in parts or ".ssh" in parts or any(ord(c) < 32 for c in name)):
        raise ValueError("仓库包含不支持的文件路径")
    if (parts[-1] in ("id_rsa", "id_ed25519", ".netrc", ".npmrc", ".pypirc", ".env")
            or parts[-1].endswith((".key", ".pem", ".p12", ".pfx"))
            or (parts[-1].startswith(".env.") and not parts[-1].endswith((".example",".sample",".template")))):
        raise ValueError("源码含疑似私密配置，请移出仓库并使用应用配置")
    return path


def validate(archive, destination=None):
    """Accept only an ordinary tar tree. No links, device files or traversal on either endpoint."""
    if archive.stat().st_size > MAX_ARCHIVE:
        raise ValueError("源码归档过大，请清理构建产物后重试")
    seen, total = set(), 0
    with tarfile.open(archive, "r:") as tree:
        for member in tree:
            name = safe_name(member.name)
            if member.isdir():
                continue
            total += member.size
            if (not member.isfile() or member.issparse() or str(name).casefold() in seen
                    or total > MAX_ARCHIVE or len(seen) > 30000):
                raise ValueError("请检查源码归档大小、同名文件及软链接")
            seen.add(str(name).casefold())
            if destination:
                target = destination / name
                target.parent.mkdir(parents=True, exist_ok=True)
                with tree.extractfile(member) as src, target.open("xb") as out:
                    shutil.copyfileobj(src, out)
                target.chmod(0o755 if member.mode & 0o111 else 0o644)
    if not seen:
        raise ValueError("未获得可构建的源文件")


def pack(folder, archive):
    with tarfile.open(archive, "w") as tree:
        for path in sorted(folder.rglob("*")):
            if path.is_symlink() or (not path.is_file() and not path.is_dir()):
                raise ValueError("不允许提交链接或特殊文件")
            if path.is_file():
                name = path.relative_to(folder).as_posix()
                safe_name(name)
                info = tree.gettarinfo(str(path), name)
                info.uid = info.gid = info.mtime = 0
                info.uname = info.gname = ""
                info.mode = 0o755 if info.mode & 0o111 else 0o644
                with path.open("rb") as f:
                    tree.addfile(info, f)
    validate(archive)


class Workstation:
    """One private systemd socket per request. A disconnected worker cannot reuse another task."""
    def __init__(self, address=SOCKET_PATH):
        self.address = address

    def call(self, data, source=None, output=None):
        try:
            with socket.socket(socket.AF_UNIX) as client:
                client.settimeout(5400 if source else 25)
                client.connect(self.address)
                with client.makefile("wb") as writer, client.makefile("rb") as reader:
                    send(writer, data, source)
                    client.shutdown(socket.SHUT_WR)
                    result = receive(reader, output)
        except (OSError, TypeError, ValueError):
            raise ValueError("云端 AI 服务未连接，请检查服务状态后重试") from None
        if result.get("error"):
            raise ValueError(str(result["error"])[:300])
        return result

    def detect(self):
        return self.call({"action":"detect"})

    def execute(self, task, source, output):
        return self.call({"action":"execute","task":task}, source,
                         output if task["status"]=="coding" else None)


def probe(engine):
    engines = engine.detect()
    ready = {}
    if "codex" in engines:
        try:
            path = shutil.which("codex", path=engine._path())
            ready["codex"] = subprocess.run([path, "login", "status"], stdin=subprocess.DEVNULL,
                                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                            timeout=12).returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            ready["codex"] = False
    return {"engines":engines, "ready":ready}


def serve_worker(reader, writer, engine):
    with tempfile.TemporaryDirectory(prefix="cloudship-task-") as tmp:
        root = Path(tmp)
        source, output = root/"source.tar", root/"result.tar"
        try:
            frame = receive(reader, source)
            if frame.get("action") == "detect":
                send(writer, probe(engine))
                return
            task = frame["task"]
            if frame.get("action") != "execute" or task.get("status") not in ("planning","coding"):
                raise ValueError("不支持的任务类型")
            project = root/"project"
            project.mkdir(mode=0o700)
            validate(source, project)
            result = engine.execute(task, project)
            if task["status"] == "coding":
                pack(project, output)
            send(writer, result, output if output.exists() else None)
        except Exception as exc:
            message = str(exc)[:300] if type(exc) is ValueError else "云端 AI 执行失败，请检查引擎授权和项目文件"
            send(writer, {"error":message})


if __name__ == "__main__":
    import ai_engine
    os.umask(0o077)
    serve_worker(sys.stdin.buffer, sys.stdout.buffer, ai_engine)
