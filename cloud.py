"""Read-only inventory adapters. All vendor credentials stay in local CLI profiles."""
import ipaddress
import json
import os
import re
import subprocess
import time

import model as m

DOMAIN = r"(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}"
PROVIDERS = ("aliyun", "tencent")


def authorize(account, inventory):
    if inventory is not None:
        allowed = inventory.get("cloud", {}).get(account["provider"], {})
        m.require(allowed.get(account["profile"]) == account["ns"], "该凭证未获本空间授权")


def register(s, data, inventory):
    action, ns = data["action"], data["ns"]
    m.one(s["namespaces"], ns)
    if action == "domain":
        domain = m.field(data, "name", DOMAIN, 253)
        accounts = {}
        for provider in PROVIDERS:
            if data.get(provider):
                item = m.one(s["accounts"], data[provider])
                m.require(item["ns"] == ns and item["provider"] == provider, "域名只能绑定本空间的账号")
                accounts[provider] = item["id"]
        app = data.get("app", "")
        if app:
            m.require(m.one(s["apps"], app)["ns"] == ns, "应用空间不一致")
        entry = next((d for d in s["domains"] if d["name"] == domain and d["ns"] == ns), None)
        if entry is None:
            entry = dict(id=m.identity(), name=domain, ns=ns)
            s["domains"].append(entry)
        else:
            m.require(data.get("id") == entry["id"], "该域名已登记，请选择编辑")
        entry.update(accounts=accounts, app=app)
        m.log(s, "登记域名关联", ns, domain)
        return {}
    if action == "claim":
        host = m.one(s["hosts"], data["id"])
        m.require(host["ns"] == ns and host.get("account") and host["env"] == "pending" and
                  not host.get("missing"), "无法接入该服务器")
        alias = m.field(data, "name", m.NAME)
        address = str(ipaddress.ip_address(host["address"]))
        env = m.host_label(inventory, ns, alias, address, data.get("env"))
        m.require(all(h["name"] != alias for h in s["hosts"] if h != host), "SSH 别名重复")
        host.update(name=alias, env=env)
        m.log(s, "接入云主机", ns, alias)
        return {}
    if action == "account":
        provider = m.field(data, "provider")
        profile = m.field(data, "profile", r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,62}")
        regions = list(dict.fromkeys(x.strip() for x in m.field(data, "regions", size=300).split(",")))
        m.require(provider in PROVIDERS and all(re.fullmatch(r"[a-z][a-z0-9-]{1,35}", r) for r in regions),
                  "云厂商或地域格式有误")
        m.require(not any(a["provider"] == provider and a["profile"] == profile for a in s["accounts"]),
                  "同一凭证已绑定，请勿重复接入")
        item = dict(id=m.identity(), name=m.field(data, "name", size=35), ns=ns, provider=provider,
                    profile=profile, regions=regions, last=0, error="")
        authorize(item, inventory)
        s["accounts"].append(item)
        m.log(s, "接入云账号", ns, item["name"])
    else:
        item = m.one(s["accounts"], data["id"])
        m.require(item["ns"] == ns, "账号空间不一致")
        authorize(item, inventory)
    return {"sync": item["id"]}


def query(args):
    creds = os.environ.get("CREDENTIALS_DIRECTORY")
    if (creds and args[0] == "aliyun" and "--profile" in args and
            args[args.index("--profile")+1] == "light-circle-aliyun"):
        args = [*args, "--config-path", os.path.join(creds, "aliyun.json")]
    completed = subprocess.run(args, stdin=subprocess.DEVNULL, capture_output=True,
                               timeout=45, check=True)
    return json.loads(completed.stdout)


def public_ip(value):
    try:
        ip = ipaddress.ip_address(value)
        return str(ip) if ip.is_global and not ip.is_multicast else ""
    except ValueError:
        return ""


def capacity(row, provider):
    def positive(value):
        return value if type(value) in (int,float) and 0 < value < 1e9 else None
    memory = positive(row.get("Memory"))
    return dict(cloudCores=positive(row.get("Cpu") or row.get("CPU")),
                cloudRamGB=memory/1024 if memory and provider=="aliyun" else memory)


def discover(account, inventory):
    authorize(account, inventory)
    provider, profile = account["provider"], account["profile"]
    items = {}
    for region in account["regions"]:
        if inventory is None:
            seed = int(account["id"][:2], 16) % 240
            for i in (1, 2):
                iid = ("i-" if provider == "aliyun" else "ins-") + account["id"][:5] + str(i)
                items[(region, iid)] = (f"cloud-web-0{i}", f"10.20.{seed}.{i}", "Running")
            continue
        token, offset, seen = "", 0, set()
        while True:
            if provider == "aliyun":
                result = query(["aliyun", "ecs", "DescribeInstances", "--profile", profile,
                                "--region", region, "--RegionId", region, "--MaxResults", "100"] +
                               (["--NextToken", token] if token else []))
                rows = result["Instances"]["Instance"]
                token = result.get("NextToken", "")
                m.require(not token or token not in seen, "云 API 分页游标重复")
                seen.add(token)
                more = bool(token)
            else:
                result = query(["tccli", "cvm", "DescribeInstances", "--profile", profile,
                                "--region", region, "--Offset", str(offset), "--Limit", "100",
                                "--output", "json"])
                result = result.get("Response", result)
                rows = result["InstanceSet"]
                offset += len(rows)
                more = offset < int(result["TotalCount"])
                m.require(rows or not more, "云 API 返回不完整")
            for row in rows:
                iid = row["InstanceId"]
                ips = (row.get("PrivateIpAddresses") or
                       row.get("VpcAttributes", {}).get("PrivateIpAddress", {}).get("IpAddress") or
                       row.get("InnerIpAddress", {}).get("IpAddress") or row.get("PublicIpAddresses") or
                       row.get("PublicIpAddress", {}).get("IpAddress") or [""])
                external = (row.get("PublicIpAddresses") or (row.get("PublicIpAddress") or {}).get("IpAddress")
                            or [(row.get("EipAddress") or {}).get("IpAddress","")])
                items[(region, iid)] = (row.get("InstanceName") or iid, ips[0],
                                        row.get("Status") or row.get("InstanceState", ""),
                                        dict(publicAddress=public_ip(external[0]),**capacity(row,provider)))
            if not more:
                break
    if inventory is not None and provider == "aliyun":
        for region, ip in account.get("swas", {}).items():
            m.require(region in account["regions"], "轻量服务器地域不在清单")
            address = str(ipaddress.ip_address(ip))
            result = query(["aliyun", "swas-open", "ListInstances", "--profile", profile,
                            "--region", region, "--RegionId", region, "--version", "2020-06-01",
                            "--method", "POST", "--force", "--endpoint", "swas."+region+".aliyuncs.com",
                            "--PublicIpAddresses", json.dumps([address])])
            for row in result["Instances"]:
                if row["PublicIpAddress"] == address:
                    items[(region, row["InstanceId"])] = (row.get("InstanceName") or row["InstanceId"],
                                                        address, row["Status"], dict(publicAddress=address))
    return items


def domains(account, inventory):
    authorize(account, inventory)
    m.require(account["provider"]=="aliyun" and inventory is not None, "缺少云解析授权")
    result = {}
    for page in range(1,1001):
        r = query(["aliyun","alidns","DescribeDomains","--profile",account["profile"],
                   "--region",account["regions"][0],"--PageNumber",str(page),"--PageSize","100"])
        rows = r["Domains"]["Domain"]
        for row in rows:
            domain = row["DomainName"].lower().rstrip(".")
            m.require(re.fullmatch(DOMAIN,domain), "域名格式错误")
            result[domain] = int(row.get("RecordCount",0))
        if len(result) >= int(r["TotalCount"]):
            return result
        m.require(rows, "域名分页不完整")
    raise ValueError("域名分页过多")


def merge_domains(s, account, remote):
    index = {d["name"]:d for d in s["domains"] if d["ns"] == account["ns"]}
    for name,count in remote.items():
        domain = index.get(name)
        if domain is None:
            domain = dict(ns=account["ns"],id=m.identity(),name=name,accounts={"aliyun":account["id"]},app="")
            s["domains"].append(domain)
        if domain["accounts"].get("aliyun") == account["id"]:
            domain.update(recordCount=count,dnsChecked=int(time.time()))


def merge(s, account, items):
    known = {(h["region"], h["cloudId"]): h for h in s["hosts"] if h.get("account") == account["id"]}
    for k, host in known.items():
        host["missing"] = k not in items
    for (region, iid), (name, address, state, *extra) in items.items():
        h = known.get((region, iid))
        if not h:
            h = dict(id=m.identity(), ns=account["ns"], env="pending", account=account["id"],
                     region=region, cloudId=iid, stats={}, samples=[], last=0)
            s["hosts"].append(h)
        if h["env"] == "pending":
            h.update(name=name, address=address)
        h.update(extra[0] if extra else {"publicAddress":public_ip(address)})
        h.update(cloudName=name, cloudAddress=address, cloudState=state, missing=False)
    account.update(last=int(time.time()), error="")
    m.log(s, "同步云资源", account["ns"], account["name"] + f" · {len(items)} 台")


def eligible(h):
    return (h["env"] in ("shared", *m.ENV) and not h.get("missing") and
            h.get("cloudAddress",h["address"]) == h["address"] and
            h.get("cloudState","Running").lower() == "running")
