#!/usr/bin/env python3
"""Single-user local console. Bind only to loopback and open the printed URL."""
import argparse
import auth
import fcntl
import hashlib
import inspect
import cloudship_cli as cli
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import sqlite3
import threading
from urllib.parse import urlsplit, parse_qs

from controller import Controller, failure
from issue_store import IssueConflict
from package_release import ROOT
import model as m
import remote

WEB = ROOT / "web"


def cli_download():
    source = (ROOT / "cloudship_cli.py").read_text(encoding="utf-8")
    head, _, body = source.partition("# BEGIN PLATFORM")
    _, _, tail = body.partition("# END PLATFORM")
    return (head + "PACKAGE_SCRIPT = " + repr(cli.PACKAGE_SCRIPT) +
            "\n\n" + inspect.getsource(cli.validate_private) + tail).encode()


class Handler(BaseHTTPRequestHandler):
    def send(self, status, body, content_type="application/json; charset=utf-8", filename=None):
        if not isinstance(body, bytes):
            body = json.dumps(body, ensure_ascii=False).encode()
        etag = None
        if self.path == "/api/state" and status == 200:
            etag = '"' + hashlib.sha256(body).hexdigest() + '"'
            if self.headers.get("If-None-Match") == etag:
                self.send_response(304)
                self.send_header("ETag", etag)
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                return
        self.send_response(status)
        if etag:
            self.send_header("ETag", etag)
        self.send_header("Content-Type", content_type)
        if getattr(self, "new_cookie", None):
            self.send_header("Set-Cookie", self.new_cookie)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'self' 'unsafe-inline'; "
                         "object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'")
        if filename:
            self.send_header("Content-Disposition", 'attachment; filename="' + filename + '"')
        self.end_headers()
        self.wfile.write(body)

    def allowed(self):
        self.admin = self.server.admin
        host = self.headers.get("Host")
        if not host or len(self.headers.get_all("Host")) != 1:
            return False
        self.public = bool(self.admin and host == self.server.public_host)
        if self.public and self.headers.get("X-Forwarded-Proto") != "https":
            return False
        self.origin = ("https://" if self.public else "http://") + host
        self.token = auth.cookie_token(self.headers.get("Cookie"), self.public)

        hosts = ("127.0.0.1:" + str(self.server.server_port), "localhost:" + str(self.server.server_port))
        return (self.public or host in hosts) and (
            self.path == "/" or self.headers.get("Sec-Fetch-Site") in (None, "same-origin", "none")
        )

    def do_GET(self):
        if not self.allowed():
            return self.send(403, {"error": "请通过本机地址打开"})
        url = urlsplit(self.path)
        if url.path == "/api/health":
            return self.send(200, {"service":"cloudship", "ok":True})
        if self.admin and url.path not in ("/", "/app.js", "/style.css", "/icons.svg", "/issues.js", "/issues.css",
                                                 "/workspace.js","/workspace.css","/flow.js","/flow.css"):
            if not self.admin.valid(self.token, self.origin):
                return self.send(401, {"login":True, "setup":self.admin.account["setup"]})
        if url.path == "/api/state":
            view = self.server.ctrl.view()
            view["signedIn"] = bool(self.admin)
            return self.send(200, view)
        # Legacy links may contain app and env. The protocol never consults application state.
        if url.path == "/api/cli":
            return self.send(200, cli_download(), "application/octet-stream", "cloudship.py")
        if url.path == "/api/prompts":
            return self.send(200, cli.prompts())
        if url.path == "/api/cli/config-kit":
            return self.send(200, cli.config_example_zip(kit=True), "application/zip", "cloudship-import.zip")
        if url.path == "/api/cli/config-example":
            return self.send(200, cli.config_example_zip(), "application/zip", "cloudship-config.zip")
        if url.path == "/api/cli/spec":
            return self.send(200, (cli.prompt()+"\n").encode(), "text/markdown; charset=utf-8", "cloudship-ai.md")
        if url.path == "/api/workflow/source":
            try:
                params = parse_qs(url.query)
                rid = params["run"][0]
                file = self.server.ctrl.development.download(params["ns"][0],params["app"][0],rid)
                return self.send(200,file.read_bytes(),"application/x-tar","cloudship-"+rid+".tar")
            except (OSError, KeyError, ValueError):
                return self.send(404,{"error":"此版本的源码不可用"})
        if url.path == "/api/script":
            try:
                state = self.server.ctrl.read()
                params = parse_qs(url.query)
                job = m.one(state["jobs"], params["job"][0])
                t = m.one(job["targets"], params["host"][0], "host")
                app = m.one(state["apps"], job["app"])
                p = m.plan(app, job["env"], t)
                p["expected"] = m.plan(app, job["env"], t["before"])
                program = remote.script("runner.py", "run", dict(action="deploy", plan=p))
                record = m.one(app["configs"][job["env"]], t["c"], "c")
                if record.get("privateKeys"):
                    program = program.replace("\nrun(json.loads(", '\nraise SystemExit("Private configuration requires Cloudship deployment")\nrun(json.loads(')
                elif state["demo"]:
                    program = program.replace("\nrun(json.loads(", '\nraise SystemExit("Demo only")\nrun(json.loads(')
                return self.send(200, program.encode(), "text/plain", "deploy-" + job["id"] + ".py")
            except (KeyError, ValueError, IndexError):
                return self.send(404, {"error": "脚本所需的制品已清理或任务尚未构建完成"})
        files = {"/": ("index.html", "text/html"), "/app.js": ("app.js", "text/javascript"),
                 "/flow.js": ("flow.js","text/javascript"), "/flow.css": ("flow.css","text/css"),
                 "/workspace.js": ("workspace.js","text/javascript"), "/workspace.css": ("workspace.css","text/css"),
                 "/issues.js": ("issues.js", "text/javascript"), "/issues.css": ("issues.css", "text/css"),
                 "/style.css": ("style.css", "text/css"), "/icons.svg": ("icons.svg", "image/svg+xml"),
                 "/guide": ("../README.md", "text/plain"), "/design": ("../docs/architecture.md", "text/plain"),
                 "/spec": ("../docs/specification.md", "text/plain")}
        if url.path not in files:
            return self.send(404, {})
        path, mime = files[url.path]
        if not (WEB / path).exists():
            return self.send(404, {})
        self.send(200, (WEB / path).read_bytes(), mime + "; charset=utf-8")

    def do_POST(self):
        if (not self.allowed() or self.path not in ("/api/action","/api/issues","/api/workflow","/api/login","/api/logout","/api/password") or
            self.headers.get("Origin") != self.origin or
            self.headers.get("Content-Type") != "application/json" or
            self.headers.get("X-Cloudship") != "console"):
            return self.send(403, {"error": "请求来源不允许"})
        try:
            size = int(self.headers.get("Content-Length", "0"))
            m.require(0 < size <= (131072 if self.path in ("/api/action", "/api/issues") else 65536), "请求大小不合法")
            data = json.loads(self.rfile.read(size))
            m.require(isinstance(data, dict), "请求格式错误")
            if self.admin:
                if self.path == "/api/login":
                    token = self.admin.authenticate(data, self.origin)
                    self.new_cookie = auth.set_cookie(token, self.public)
                    return self.send(200, {"ok":True})
                if not self.admin.valid(self.token, self.origin):
                    return self.send(401, {"error":"登录已失效"})
                if self.path == "/api/logout":
                    self.admin.logout(self.token)
                    self.new_cookie = auth.set_cookie("", self.public)
                    return self.send(200, {"ok":True})
                if self.path == "/api/password":
                    token = self.admin.authenticate(data, self.origin, self.token)
                    self.new_cookie = auth.set_cookie(token, self.public)
                    return self.send(200, {"ok":True})
            if self.path == "/api/workflow":
                return self.send(200,self.server.ctrl.development.request(data,"admin" if self.admin else "本地用户"))
            if self.path == "/api/issues":
                actor = "admin" if self.admin else "本地用户"
                return self.send(200, self.server.ctrl.issues(data, actor, scoped=True))
            if self.path != "/api/action":
                return self.send(404, {})
            self.send(200, self.server.ctrl.request(data))
        except IssueConflict as exc:
            self.send(409, {"error": str(exc)})
        except sqlite3.Error:
            self.send(503, {"error": "数据库暂时不可用，请稍后重试"})
        except (ValueError, TypeError, KeyError, OverflowError) as exc:
            self.send(400, {"error": failure(exc)})

    def log_message(self, fmt, *args):
        if args[1] not in ("200","304"):
            super().log_message(fmt, *args)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--public-host", help="Exact hostname behind the local TLS reverse proxy")
    parser.add_argument("--inventory", type=Path, help="Enable real SSH mode with this local inventory")
    parser.add_argument("--open", action="store_true", help="Open a browser when ready")
    parser.add_argument("--preview", action="store_true", help="Volatile demo for UI testing")
    parser.add_argument("--port", type=int, default=8787)
    args = parser.parse_args()
    os.umask(0o077)
    state_dir = ROOT / ".state"
    state_dir.mkdir(exist_ok=True)
    inventory = None
    if args.inventory:
        inventory = json.loads(args.inventory.read_text())
        for k in ("sources", "hosts"):
            m.require(k in inventory, "清单缺少 " + k)
        m.require(isinstance(inventory.get("builder", ""), str), "构建机别名必须为字符串")
        m.require(isinstance(inventory["hosts"], dict) and isinstance(inventory["sources"], dict),
                  "hosts 和 sources 必须为对象")
    if args.preview and inventory is not None:
        parser.error("preview cannot use live inventory")
    mode = "preview" if args.preview else "demo" if inventory is None else "live"
    lock = (state_dir / (mode + ".lock")).open("w")
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    if args.public_host and not inventory:
        parser.error("a public host requires live mode and an initialized admin account")
    server.public_host = args.public_host
    admin_file = state_dir / "admin.json"
    server.admin = auth.Admin(admin_file) if args.public_host or (inventory and admin_file.exists()) else None
    server.ctrl = Controller(":memory:" if args.preview else state_dir / (mode + ".db"), inventory)
    threading.Thread(target=server.ctrl.monitor, daemon=True).start()
    print(f"Cloudship [{mode}] http://127.0.0.1:{server.server_port}", flush=True)
    if args.open:
        import webbrowser
        webbrowser.open(f"http://127.0.0.1:{server.server_port}/")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("Cloudship stopped")
