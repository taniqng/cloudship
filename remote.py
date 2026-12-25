"""Transport for explicitly enrolled hosts. No secrets or shell snippets from the UI."""
from pathlib import Path
import json
import os
import re
import shlex
import socket
import selectors
import time
import subprocess
import sys
import tempfile
import shutil
from contextlib import ExitStack
from appkeys import MANAGED

from package_release import ROOT, STORE, NAME, package, checksum
from model import require, source, host_label


def script(filename, entry, data):
    payload = json.dumps(data, sort_keys=True)
    return (ROOT / filename).read_text() + "\n" + entry + "(json.loads(" + repr(payload) + "))\n"


def ssh_command(alias, command):
    require(re.fullmatch(NAME, alias), "SSH 别名无效")
    return ["ssh", "-T", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes",
            "-o", "ConnectTimeout=8", "-o", "ForwardAgent=no", "-o", "ClearAllForwardings=yes",
            alias, command]


def ssh(alias, program):
    return ssh_command(alias, "python3 -c " + shlex.quote(program))


def check_host(inventory, host):
    host_label(inventory, host["ns"], host["name"], host["address"])


def deployment_socket(inventory, host):
    # Only the controller ID configured on the server may use the local runner.
    if inventory.get("controllerHost") and host.get("id") == inventory["controllerHost"]:
        address = os.getenv("CLOUDSHIP_DEPLOY_SOCKET")
        require(address and Path(address).is_socket(), "本机部署服务未启动")
        return address
    check_host(inventory, host)
    return None


def build_location(inventory):
    return "远程 · " + inventory["builder"] if inventory.get("builder") else "本机（控制台所在服务器）"


BUILD_ERRORS = {
    "ai-tests": "自动化测试失败，请检查测试用例、依赖和构建镜像，提交意见后重新开发",
    "package-script": "统一打包脚本被修改或重复，请在管理 → CLI 核对标准模板",
    "engine": "Docker 引擎不可用，请检查本机构建服务",
    "unpack": "源码解包失败，请检查源码归档和构建环境",
    "clone": "源码拉取失败，请检查仓库授权和网络",
    "resolve": "未找到提交记录",
    "branch": "未找到指定分支",
    "dockerfile": "仓库根目录缺少 Dockerfile",
    "pom": "仓库根目录缺少 pom.xml",
    "docker-build": "镜像构建失败，请检查 Dockerfile、依赖及内存用量",
    "docker-save": "导出镜像失败，请检查可用磁盘空间",
    "registry": "基础镜像拉取失败，请检查镜像地址、仓库访问权限及网络",
    "maven-verify": "Maven 构建失败，请检查依赖和测试结果",
    "maven-artifact": "请确保 target 目录中只有一个对应类型的制品",
    "timeout": "构建超时，请检查依赖下载和可用资源",
    "memory": "构建内存不足，请降低编译并发或增加可用内存",
}


def local_worker(address, spec, stream, output):
    # Commit, type, config reference, explicit public build inputs and exported sources.
    require("archiveCommit" in spec, "隔离构建服务需要应用专属 SSH 密钥，请在构建设置中启用")
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
            client.settimeout(1500)
            client.connect(address)
            client.sendall(json.dumps(spec).encode() + b"\n")
            client.sendfile(stream)
            client.shutdown(socket.SHUT_WR)
            with client.makefile("rb") as reply:
                shutil.copyfileobj(reply, output, 1024 * 1024)
    except OSError as exc:
        raise ValueError("本机构建服务连接失败，请检查服务状态与资源用量") from exc


def run_builder(inventory, spec, stream, output):
    alias = inventory.get("builder")
    address = os.environ.get("CLOUDSHIP_BUILD_SOCKET")
    env = None
    if alias:
        command = ssh(alias, script("builder.py", "run_build", spec))
    elif address:
        return local_worker(address, spec, stream, output)
    else:
        # Standalone mode shares the local Docker installation, never SSH to localhost.
        command = [sys.executable, "-I", "-B", str(ROOT / "builder.py"), json.dumps(spec)]
        env = {k: os.environ[k] for k in ("HOME", "PATH", "TMPDIR", "XDG_RUNTIME_DIR",
                                           "DOCKER_HOST", "DOCKER_CONFIG") if k in os.environ}
    try:
        result = subprocess.run(command, timeout=1500, stdin=stream, stdout=output,
                                stderr=subprocess.PIPE, env=env)
    except subprocess.TimeoutExpired as exc:
        raise ValueError(BUILD_ERRORS["timeout"]) from exc
    if result.returncode:
        messages = [BUILD_ERRORS[x] for x in result.stderr.decode(errors="replace").splitlines()
                    if x in BUILD_ERRORS]
        fallback = "请检查远程构建机 SSH 连接" if alias else "请检查本机构建环境"
        raise ValueError(messages[-1] if messages else fallback)


def build(inventory, ns, src, keys=None, app_key=None, progress=None, *, config=None, env=None, public_build=None, snapshot=None):
    spec = source(src, ns, inventory, keys, app_key, src)
    with ExitStack() as stack:
        stream = subprocess.DEVNULL
        if snapshot is not None:
            require(env=="test" and spec["credential"]==MANAGED,"仅授权测试构建可读取研发快照")
            stream = stack.enter_context(snapshot.open("rb"))
            spec = {"kind":spec["kind"],"archiveCommit":checksum(snapshot),"aiTest":True}
        elif spec["credential"] == MANAGED:
            # Export a fresh checkout without sending Git metadata or the private key.
            stream = stack.enter_context(tempfile.TemporaryFile(dir=STORE))
            commit = keys.archive(ns, app_key, spec, stream)
            spec = {"kind":spec["kind"],"archiveCommit":commit}
        if config is not None or env is not None:
            require(env in ("test", "prod") and re.fullmatch(r"C[1-9][0-9]*", config or ""), "配置版本不正确")
            spec.update(config=config, env=env)
            if public_build:
                require(all(k.startswith("BUILD_PUBLIC_") for k in public_build), "构建项必须明确标记为公开")
                spec["publicBuild"] = public_build
        tmp = stack.enter_context(tempfile.NamedTemporaryFile(dir=STORE))
        if progress:
            progress("compile")
        run_builder(inventory, spec, stream, tmp)
        tmp.seek(0)
        try:
            info = json.loads(tmp.readline(4096))
        except ValueError:
            raise ValueError("未收到完整构建回执，请检查构建服务和可用内存") from None
        if info.get("error"):
            raise ValueError(BUILD_ERRORS.get(info["error"], "本机构建服务执行失败"))
        if progress:
            progress("package")
        if spec.get("archiveCommit"):
            require(info["commit"] == spec["archiveCommit"], "构建回执提交号不一致")
        with tempfile.NamedTemporaryFile(dir=STORE, delete=False) as artifact:
            path = Path(artifact.name)
            try:
                shutil.copyfileobj(tmp, artifact, 1024 * 1024)
                artifact.flush()
                require(info["size"] == artifact.tell(), "制品传输不完整")
                return package(path, src["kind"], info)
            finally:
                path.unlink(missing_ok=True)


def deploy_reply(line, progress, result):
    msg = json.loads(line)
    require(isinstance(msg,dict) and result is None, "部署回执格式错误")
    if msg.get("step") in ("deploy","start","verify"):
        if progress:
            progress(msg["step"])
        return None
    return msg


def local_deploy(address, artifact, progress, prefix):
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
        client.settimeout(1200)
        client.connect(address)
        client.sendall(prefix)
        client.sendfile(artifact)
        client.shutdown(socket.SHUT_WR)
        result = None
        with client.makefile("rb") as reply:
            while line := reply.readline(32769):
                require(len(line) <= 32768 and line.endswith(b"\n"), "部署回执异常，请核对目标机状态")
                result = deploy_reply(line, progress, result)
        require(result and "ok" in result, "本机部署回执异常，请核对应用状态")
        return result


def deploy_stream(command, artifact, progress, private=None, plan_frame=b"", *, address=None):
    # The plan can contain two large UTF-8 snapshots. Keep it off the command line,
    # followed by a separate in-memory private frame and the unchanged artifact.
    prefix = plan_frame
    if private:
        from runner import validate_private
        prefix += json.dumps(validate_private(private), ensure_ascii=False).encode("utf-8") + b"\n"
    if address:
        return local_deploy(address, artifact, progress, prefix)
    pending = memoryview(prefix)
    deadline = time.monotonic() + 1200
    with subprocess.Popen(command, stdin=subprocess.PIPE if prefix else artifact, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL) as proc, selectors.DefaultSelector() as ready:
        try:
            ready.register(proc.stdout, selectors.EVENT_READ)
            if prefix:
                os.set_blocking(proc.stdin.fileno(), False)
                ready.register(proc.stdin, selectors.EVENT_WRITE)
            buf = b""
            result = None
            while True:
                remaining = deadline - time.monotonic()
                events = ready.select(remaining) if remaining > 0 else []
                if not events:
                    raise ValueError("部署回执超时，请核对目标机状态")
                if any(key.fileobj is proc.stdin for key, _ in events):
                    if not pending:
                        pending = memoryview(artifact.read(1024 * 1024))
                    if pending:
                        try:
                            pending = pending[os.write(proc.stdin.fileno(), pending):]
                        except BlockingIOError:
                            pass
                        except BrokenPipeError:
                            ready.unregister(proc.stdin)
                            proc.stdin.close()
                    else:
                        ready.unregister(proc.stdin)
                        proc.stdin.close()
                if not any(key.fileobj is proc.stdout for key, _ in events):
                    continue
                block = os.read(proc.stdout.fileno(), 16384)
                if not block:
                    break
                buf += block
                require(len(buf) <= 32768, "部署回执过长")
                while b"\n" in buf:
                    line, buf = buf.split(b"\n",1)
                    result = deploy_reply(line, progress, result)
            code = proc.wait(timeout=max(0, deadline-time.monotonic()))
            require(result and not buf and (code == 0 or not result.get("ok")),
                    "部署回执异常，请核对目标机状态")
            return result
        finally:
            if proc.poll() is None:
                proc.kill()


def invoke(inventory, host, task, progress=None, private=None):
    if private is not None:
        require(task["action"] == "deploy" and isinstance(private, dict), "私密配置仅支持部署")
        require(not private.keys() & task["plan"]["values"].keys(), "普通配置和私密配置不能重名")
        if private:
            task = dict(task, privateFrame=True)
    if progress:
        task = dict(task, progress=True)
    if task["action"] == "monitor":
        check_host(inventory, host)
        program = script("runner.py", "run", task)
        result = subprocess.run(ssh(host["name"], program), timeout=45, stdin=subprocess.DEVNULL,
                                capture_output=True, check=True)
    else:
        require(task["action"] == "deploy", "无效的部署操作")
        address = deployment_socket(inventory, host)
        plan = task["plan"]
        require(plan["namespace"] == host["ns"], "应用与目标服务器空间不匹配")
        path = STORE / plan["ref"]
        require(checksum(path) == plan["digest"], "制品校验失败")
        frame = json.dumps(task, ensure_ascii=False).encode("utf-8") + b"\n"
        require(len(frame) <= 131072, "部署计划超出大小限制")
        command = None
        if not address:
            program = (ROOT / "runner.py").read_text() + "\nrun(json.loads(sys.stdin.buffer.readline(131072)))\n"
            command = ssh(host["name"], program)
        with path.open("rb") as artifact:
            return deploy_stream(command, artifact, progress, private, frame, address=address)
    try:
        return json.loads(result.stdout)
    except ValueError:
        raise ValueError("未收到有效回执，请核对 SSH 与服务器状态") from None
