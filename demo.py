"""Synthetic sample data. This module has no SSH or cloud capabilities."""
import math
import random
import time
import model as m


def report(v, c, build, index=0):
    # Windowed request examples exist only in demo mode.
    qps = (138,94,68,66,44)[index%5]
    mean = (39,48,78,55,34)[index%5]
    windows = {}
    for label,span,offset in (("1m",60,-8),("5m",300,0),("15m",900,12)):
        count = (qps+offset)*span
        peak = (1680,2150,3420,1430,1850)[index%5] + offset*15
        windows[label] = dict(count=count,source="window", totalMs=count*(mean+offset/4),
            minMs=max(1,4+index%4-offset/4), maxMs=peak, p95=mean*2+offset,slow=int(count*0.003),
            top=[dict(method="POST",op="orders.export",ms=peak),
                 dict(method="GET",op="orders.search",ms=1112+index*8+offset)])
    return dict(health="up",observed=v,config=c,digest=build["digest"],
                stats=dict(rps=qps-8,p95=mean*2-8,errors=0.02+index*0.01,windows=windows))


def metrics(index, tick):
    return dict(cpu=round(28 + 14 * math.sin(index * 3 + tick / 4) + random.random() * 10),
                memory=round(51 + 8 * math.sin(index + tick / 6) + random.random() * 3),
                disk=32 + index * 6, totalGB=100, ramGB=16, cores=8, load=round(0.4 + index * 0.3, 2))


def sample(s):
    now = int(time.time())
    for i, host in enumerate(s["hosts"]):
        if host["env"] == "pending":
            continue
        host["stats"] = metrics(i % 8, now // 15)
        host["last"] = now
        host["samples"] = (host["samples"] + [[now, host["stats"]["cpu"], host["stats"]["memory"]]])[-60:]
    for i, inst in enumerate(s["instances"]):
        item = m.version(m.one(s["apps"], inst["app"]), inst["v"])
        inst.update(report(inst["v"], inst["c"], item, i))
        inst["stats"]["uptime"] = now - inst["updated"]
        inst["checked"] = now


def initial():
    s = m.fresh(True)
    now = int(time.time())
    for ns, name in [("trade", "交易中心"), ("ops", "内部工具")]:
        m.register(s, "namespace", dict(ns=ns, name=name), None)
    for i, (name, env) in enumerate([("prod-web-01", "prod"), ("prod-web-02", "prod"),
                                     ("prod-web-03", "prod"), ("test-web-01", "test"),
                                     ("test-web-02", "test"), ("prod-data-01", "prod")]):
        m.register(s, "host", dict(ns="trade", name=name, address=f"10.0.{1 if env=='prod' else 2}.{11+i}",
                                   env=env), None)
        for t in range(59, 0, -1):
            stat = metrics(i, now // 15 - t)
            s["hosts"][i]["samples"].append([now - t * 15, stat["cpu"], stat["memory"]])
    for title, kind in [("订单主库", "MySQL"), ("业务缓存", "Redis")]:
        m.register(s, "middleware", dict(ns="trade", name=title, kind=kind, host=s["hosts"][-1]["id"]), None)
    for idx, (title, key, kind, n) in enumerate([("订单服务", "order-api", "image", 5),
                                               ("运营后台", "admin-web", "war", 2),
                                               ("支付服务", "payment-api", "jar", 3)]):
        aid = m.register(s, "app", dict(ns="trade", name=title, key=key, port=8080 + idx, path="/health",
                         repo=f"git@code.example.com:trade/{key}.git", branch="main",
                         credential="trade-read", kind=kind), None)
        a = m.one(s["apps"], aid)
        for env in m.ENV:
            m.configure(a, env, dict(values=dict(LOG_LEVEL="INFO" if env=="prod" else "DEBUG",
                                                  WORKERS="8" if env=="prod" else "2", FEATURE_CART="true")))
        for j, v in enumerate(("1.1", "1.2", "1.2.3")):
            when = now - [864000, 12600, 1020][j]
            b = dict(m.simulate(a["src"], v + key), v=v, time=when, src=a["src"],
                     note=["首次稳定发布", "优化订单查询性能", "修复并发请求下的重复提交"][j])
            if j < 2:
                b.update(source=f"1.{j}.2", provisional=True)
            else:
                a["latest"] = v
            a["versions"].insert(0, b)
            targets = []
            for h in (s["hosts"][:min(n,3)] if j < 2 else s["hosts"][3:(5 if n==5 else 4)]):
                t = dict(host=h["id"], v=v, c="C2" if j else "C1", status="success",
                         before=dict(v="1.1", c="C1") if j == 1 else None)
                targets.append(t)
                m.applied(s, a, t, h["env"], report(v, t["c"], b))
                m.instance(s, aid, h["id"])["updated"] = when
            if j < 2:
                b["time"] = a["artifacts"][0]["time"] = when
            s["jobs"].append(dict(id=m.identity(), time=when, end=when+38, app=aid,
                env="prod" if j < 2 else "test", action="promote" if j<2 else "buildDeploy",
                targets=targets, status="success", events=[dict(time=when, text="模拟任务 · 已完成制品校验与实例探测")],
                version=v, src=a["src"], note=b["note"]))
    s["jobs"].sort(key=lambda j: -j["time"])
    sample(s)
    return s
