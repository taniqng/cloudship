"""Per-application GitHub Deploy Keys. The private half stays on the controller."""
import os
from pathlib import Path
import re
import shlex
import subprocess
import tempfile
import time

from package_release import NAME, ROOT

MANAGED = "@app"
GITHUB = r"git@github\.com:[a-zA-Z0-9][a-zA-Z0-9-]{0,38}/[a-zA-Z0-9_.-]{1,100}\.git"


def check_repo(repo):
    if not re.fullmatch(GITHUB, repo) or repo.split("/")[-1][:-4] in (".", ".."):
        raise ValueError("应用专属密钥需要 GitHub SSH 地址，例如 git@github.com:owner/project.git")


def keygen(*arguments):
    try:
        result = subprocess.run(["ssh-keygen", *arguments], capture_output=True, text=True,
                                stdin=subprocess.DEVNULL, check=True, timeout=12)
        return result.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        raise ValueError("SSH 密钥处理失败，请检查服务器上的 OpenSSH 和数据目录权限") from None


class KeyStore:
    def __init__(self, root):
        self.root = Path(root)

    def directory(self, ns, app):
        if not all(isinstance(v,str) and re.fullmatch(NAME, v) for v in (ns, app)):
            raise ValueError("请检查命名空间和应用标识")
        return self.root / ns / app

    def generate(self, ns, app, repo, bound=None):
        check_repo(repo)
        folder = self.directory(ns, app)
        if not folder.exists() and not bound:
            self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
            folder.parent.mkdir(mode=0o700, exist_ok=True)
            # Publish the whole pair atomically. Never replace an existing directory.
            with tempfile.TemporaryDirectory(dir=folder.parent) as scratch:
                key = Path(scratch) / "id_ed25519"
                keygen("-q", "-t", "ed25519", "-N", "", "-C", f"cloudship:{ns}/{app}", "-f", str(key))
                key.chmod(0o600)
                key.with_suffix(".pub").chmod(0o600)
                try:
                    os.rename(scratch, folder)
                except OSError:
                    if not folder.is_dir():
                        raise
        return self.public(ns, app, repo, bound)

    def public(self, ns, app, repo, bound=None):
        check_repo(repo)
        folder = self.directory(ns, app)
        private = folder / "id_ed25519"
        public = folder / "id_ed25519.pub"
        if (not private.is_file() or not public.is_file() or private.is_symlink()
                or public.is_symlink() or folder.is_symlink()):
            raise ValueError("未找到完整密钥对。已绑定的密钥若缺失，请从备份恢复原密钥")
        if private.stat().st_mode & 0o077 or folder.stat().st_mode & 0o077:
            raise ValueError("应用密钥权限异常，已暂停使用")
        line = public.read_text().strip()
        if not re.fullmatch(r"ssh-ed25519 [A-Za-z0-9+/=]+ cloudship:" + re.escape(f"{ns}/{app}"), line):
            raise ValueError("应用公钥与身份不一致")
        if keygen("-y","-f",str(private)).split()[:2] != line.split()[:2]:
            raise ValueError("应用 SSH 密钥对不匹配，请恢复原密钥")
        fingerprint = keygen("-l", "-E", "sha256", "-f", str(public)).split()[1]
        if bound and (line != bound.get("publicKey") or fingerprint != bound.get("fingerprint")):
            raise ValueError("应用公钥与原绑定不一致，拒绝替换")
        return dict(publicKey=line, fingerprint=fingerprint, keyCreatedAt=int(public.stat().st_mtime))

    def git_env(self, ns, app, src):
        self.public(ns, app, src["repo"], src)
        identity = self.directory(ns, app) / "id_ed25519"
        args = ["ssh", "-F", "/dev/null", "-i", str(identity), "-o", "BatchMode=yes",
                "-o", "IdentitiesOnly=yes", "-o", "IdentityAgent=none", "-o", "ForwardAgent=no",
                "-o", "ConnectTimeout=12", "-o", "StrictHostKeyChecking=yes",
                "-o", "GlobalKnownHostsFile=/dev/null",
                "-o", "UserKnownHostsFile=" + str(ROOT / "github_known_hosts")]
        return {"PATH":os.environ.get("PATH",os.defpath), "GIT_TERMINAL_PROMPT":"0",
                "GIT_CONFIG_NOSYSTEM":"1","GIT_CONFIG_GLOBAL":"/dev/null",
                "GIT_SSH_COMMAND":shlex.join(args)}

    def check_branch(self, ns, app, src):
        """Read a single remote ref using the exact same identity as a build."""
        env = self.git_env(ns, app, src)
        ref = "refs/heads/" + src["branch"]
        try:
            with tempfile.TemporaryDirectory(prefix="cs-check-") as folder:
                result = subprocess.run(
                    ["git", "ls-remote", "--exit-code", "--refs", "--", src["repo"], ref],
                    cwd=folder, env=env, stdin=subprocess.DEVNULL, capture_output=True,
                    text=True, errors="replace", timeout=18)
        except subprocess.TimeoutExpired:
            return {"state": "network"}
        except OSError:
            return {"state": "unavailable"}
        if result.returncode == 0:
            for line in result.stdout.splitlines():
                commit, _, name = line.partition("\t")
                if name == ref and re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", commit):
                    return {"state": "ready", "commit": commit}
            return {"state": "unknown"}
        if result.returncode == 2:
            return {"state": "branch"}
        error = result.stderr.lower()
        if "permission denied (publickey" in error:
            return {"state": "pending"}
        if "repository not found" in error:
            return {"state": "repository"}
        if "host key verification failed" in error or "host identification has changed" in error:
            return {"state": "host"}
        if any(phrase in error for phrase in ("timed out", "resolve hostname", "connection",
                                               "unreachable", "no route to host")):
            return {"state": "network"}
        return {"state": "unknown"}

    def archive(self, ns, app, src, stream, *, paths=None):
        env = self.git_env(ns, app, src)
        with tempfile.TemporaryDirectory(prefix="cs-fetch-") as folder:
            def git(*args, output=subprocess.PIPE):
                return subprocess.run(["git", *args], stdin=subprocess.DEVNULL, stdout=output,
                                      stderr=subprocess.PIPE, cwd=folder, env=env, check=True, timeout=180).stdout
            try:
                git("clone","--single-branch","--depth=1","--no-tags","--no-checkout",
                    *(["--filter=blob:none"] if paths else []), "--branch",src["branch"],"--",src["repo"],".")
                branch = git("symbolic-ref","--short","HEAD").decode().strip()
                if branch != src["branch"]:
                    raise ValueError("远端分支与目标不一致")
                commit = git("rev-parse","--verify","HEAD").decode().strip()
                # Config previews need only two known files. Skip the rest of the project.
                if paths:
                    entries = git("ls-tree", "-z", commit, "--", *paths).split(b"\0")
                    selected = []
                    for entry in filter(None, entries):
                        meta, _, name = entry.partition(b"\t")
                        if meta.split()[0] not in (b"100644", b"100755") or name.decode() not in paths:
                            raise ValueError("导入脚本和清单须为仓库中的普通文件")
                        selected.append(name.decode())
                    if selected:
                        git("archive", "--format=tar", commit, "--", *selected, output=stream)
                else:
                    git("archive","--format=tar",commit, output=stream)
                stream.seek(0)
                return commit
            except (OSError, subprocess.SubprocessError):
                raise ValueError("拉取源码失败，请核对 GitHub 部署公钥、仓库地址、分支及网络") from None
