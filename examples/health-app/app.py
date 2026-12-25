"""Runnable Cloudship example. Keep /metrics private in your reverse proxy."""
from collections import deque
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
import time

start = time.monotonic()
samples = deque(maxlen=10000)
windows = (("1m",60),("5m",300),("15m",900))


class Requests:
    """A bounded ring of one-second rollups, with fixed operation names only."""
    def __init__(self):
        self.seconds = deque(maxlen=900)

    def record(self, now, duration, operation):
        if not self.seconds or self.seconds[-1]["second"] != int(now):
            self.seconds.append(dict(second=int(now), n=0, total=0, fastest=duration, slowest=0, slow=0, ops={}))
        bucket = self.seconds[-1]
        bucket["n"] += 1
        bucket["total"] += duration
        bucket["fastest"] = min(duration,bucket["fastest"])
        bucket["slowest"] = max(duration,bucket["slowest"])
        if duration >= 1:
            bucket["slow"] += 1
            bucket["ops"][operation] = max(bucket["ops"].get(operation,0),duration)

    def exposition(self, now):
        data = []
        for key,span in windows:
            recent = [b for b in self.seconds if int(now)-span < b["second"] <= int(now)]
            def gauge(name,value):
                data.append(f'cloudship_http_{name}{{window="{key}"}} {value}')
            gauge("requests",sum(b["n"] for b in recent))
            gauge("slow_requests",sum(b["slow"] for b in recent))
            gauge("duration_seconds_sum",sum(b["total"] for b in recent))
            if not recent:
                continue
            gauge("duration_seconds_min",min(b["fastest"] for b in recent))
            gauge("duration_seconds_max",max(b["slowest"] for b in recent))
            ops = {}
            for item in recent:
                for op,elapsed in item["ops"].items():
                    ops[op] = max(ops.get(op,0),elapsed)
            for op,elapsed in sorted(ops.items(),key=lambda pair:-pair[1])[:5]:
                data.append(f'cloudship_http_slow_max_seconds{{window="{key}",method="GET",operation="{op}"}} {elapsed}')
        return ("\n".join(data)+"\n").encode()


requests = Requests()


class Handler(BaseHTTPRequestHandler):
    def respond(self,code,body,mime):
        self.send_response(code)
        self.send_header("Content-Type",mime)
        self.send_header("Content-Length",str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        current = time.monotonic()
        path = self.path.split("?",1)[0]
        if path == "/metrics":
            return self.respond(200,requests.exposition(current),"text/plain; version=0.0.4; charset=utf-8")
        code = 200
        if path == "/health":
            while samples and current - samples[0][0] >= 60:
                samples.popleft()
            response = dict(status="UP", version=os.environ["CS_VERSION"], config=os.environ["CS_CONFIG"],
                            digest=os.environ["CS_DIGEST"], uptime=int(current - start), rps=len(samples)/60)
            if samples:
                response["p95"] = sorted(s[1] for s in samples)[int((len(samples)-1)*0.95)]
                response["errors"] = round(sum(s[2] >= 500 for s in samples)*100 / len(samples),2)
        elif path == "/":
            response = {"service":"cloudship-example","version":os.environ["CS_VERSION"]}
        else:
            response = {"error":"unknown path"}
            code = 404
        self.respond(code,json.dumps(response).encode(),"application/json")
        if path != "/health":
            end = time.monotonic()
            requests.record(end,end-current,"home" if path=="/" else "not_found")
            samples.append((end,(end-current)*1000,code))


if __name__ == "__main__":
    HTTPServer(("0.0.0.0", int(os.environ["SERVER_PORT"])), Handler).serve_forever()
