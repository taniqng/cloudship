"""Single administrator for the TLS-proxied console. No secret belongs in the API state."""
import hashlib
import json
import os
import secrets
import tempfile
import threading
import time
from http.cookies import SimpleCookie, CookieError

TTL = 8 * 60 * 60


def derive(password, salt):
    return hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), 600000).hex()


def record(password, setup=False):
    salt = secrets.token_hex(24)
    return dict(salt=salt, verifier=derive(password, salt), setup=setup)


class Admin:
    def __init__(self, path):
        self.path = path
        self.account = json.loads(path.read_text())
        if not self.account["verifier"] or not self.account["salt"]:
            raise ValueError("缺少登录校验配置")
        self.lock = threading.RLock()
        self.sessions = {}
        self.attempts = []

    def valid(self, token, origin):
        with self.lock:
            scope, expires = self.sessions.get(token, ("", 0))
            return scope == origin and time.monotonic() < expires

    def authenticate(self, data, origin, current=None):
        password = data.get("password")
        with self.lock:
            now = time.monotonic()
            self.attempts = [t for t in self.attempts if t > now - 60]
            if len(self.attempts) >= 12:
                raise ValueError("操作过于频繁，请稍后再试")
            self.attempts.append(now)
            if (data.get("user") != "admin" or not isinstance(password, str) or
                    not 1 <= len(password) <= 256 or not secrets.compare_digest(
                        derive(password, self.account["salt"]), self.account["verifier"])):
                raise ValueError("账号或登录凭据有误")
            self.attempts.pop()
            if current is not None and not self.valid(current, origin):
                raise ValueError("请重新登录")
            if self.account["setup"] or current is not None:
                new = data.get("new")
                if not isinstance(new, str) or not 12 <= len(new.strip()) <= 256 or new == password:
                    raise ValueError("请设置 12–256 位新密码，不能与原凭据相同")
                updated = record(new)
                with tempfile.NamedTemporaryFile(dir=self.path.parent, mode="w", delete=False) as f:
                    json.dump(updated, f)
                    f.flush()
                    os.fsync(f.fileno())
                os.replace(f.name, self.path)
                self.account = updated
                self.sessions.clear()
            self.sessions = {k:v for k,v in self.sessions.items() if v[1] > now}
            if len(self.sessions) >= 32:
                self.sessions.pop(next(iter(self.sessions)))
            token = secrets.token_urlsafe(32)
            self.sessions[token] = (origin, now + TTL)
            return token

    def logout(self, token):
        with self.lock:
            self.sessions.pop(token, None)


def cookie_name(public):
    return "__Host-cloudship" if public else "cloudship_local"


def cookie_token(header, public):
    try:
        item = SimpleCookie(header or "").get(cookie_name(public))
        return item.value if item else ""
    except CookieError:
        return ""


def set_cookie(token, public):
    attrs = "; Path=/; HttpOnly; SameSite=Strict; Max-Age=" + str(TTL if token else 0)
    return cookie_name(public) + "=" + token + attrs + ("; Secure" if public else "")
