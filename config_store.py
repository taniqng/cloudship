"""Encrypted immutable application overlays. State contains only public values and key names."""
import json
import os
from pathlib import Path
import secrets
import stat
import subprocess

from runner import validate_private

CREDENTIAL = "app-config.key"
CRYPTO = Path(__file__).resolve().with_name("config_crypto.cjs")


class ConfigStore:
    def __init__(self, db, filename, demo):
        self.db = db
        self.demo = demo
        self.directory = None if str(filename) == ":memory:" else Path(filename).resolve().parent
        self.memory_key = secrets.token_bytes(32) if self.directory is None else None
        with db:
            db.execute("""CREATE TABLE IF NOT EXISTS private_config (
                app TEXT NOT NULL, env TEXT NOT NULL, version TEXT NOT NULL, envelope BLOB NOT NULL,
                PRIMARY KEY (app, env, version))""")

    def key(self):
        if self.memory_key:
            return self.memory_key
        if not self.demo:
            # Only explicitly provisioned keys are accepted in live mode. Never
            # regenerate a missing key or substitute demo material on a restore.
            path = Path(os.environ.get("CREDENTIALS_DIRECTORY") or self.directory) / CREDENTIAL
        else:
            path = self.directory / "demo-config.key"
            if not path.exists() and not self.db.execute("SELECT 1 FROM private_config LIMIT 1").fetchone():
                with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as f:
                    f.write(secrets.token_bytes(32))
        info = path.lstat()
        # systemd can expose a root-owned 0440 file. The group bit is
        # the ACL mask granting the service UID read access in its mount.
        managed = (not self.demo and os.environ.get("CREDENTIALS_DIRECTORY")
                   and info.st_uid == 0 and stat.S_IMODE(info.st_mode) == 0o440
                   and not os.access(path, os.W_OK))
        if not stat.S_ISREG(info.st_mode) or (not managed and info.st_mode & 0o077):
            raise ValueError("配置密钥文件权限不正确")
        return path.read_bytes()

    def crypt(self, operation, app, env, record, payload):
        aad = json.dumps(["cloudship-v1", app["ns"], app["id"], app["key"], env, record["c"],
                          record["privateKeys"]], separators=(",", ":")).encode()
        try:
            key = self.key()
            if len(key) != 32:
                raise ValueError
            result = subprocess.run(["node", str(CRYPTO), operation],
                input=key + len(aad).to_bytes(4, "big") + aad + payload,
                env={"PATH": os.environ.get("PATH", os.defpath)}, timeout=8,
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=True)
            return result.stdout
        except (OSError, ValueError, subprocess.SubprocessError):
            raise ValueError("无法验证或加密私密配置，请核对平台凭据与加密服务") from None

    def save(self, app, env, record, private):
        if private:
            raw = json.dumps(validate_private(private), ensure_ascii=False).encode()
            blob = self.crypt("seal", app, env, record, raw)
            self.db.execute("INSERT INTO private_config VALUES (?,?,?,?)",
                            (app["id"], env, record["c"], blob))

    def load(self, app, env, record):
        if not record.get("privateKeys"):
            return {}
        row = self.db.execute("SELECT envelope FROM private_config WHERE app=? AND env=? AND version=?",
                              (app["id"], env, record["c"])).fetchone()
        if not row:
            raise ValueError("私密配置版本缺失，操作已停止")
        data = validate_private(json.loads(self.crypt("open", app, env, record, row[0])))
        if sorted(data) != record["privateKeys"]:
            raise ValueError("私密配置版本校验失败")
        return data
