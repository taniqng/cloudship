"""One-off on-server migration for the confirmed lc inventory. Fail closed on drift."""
from pathlib import Path
import json
import os
import sqlite3
import sys
import time
import hashlib
import tarfile
import subprocess

import cloud
import model as m

NS = 'light-circle'
PROFILE = 'light-circle-aliyun'
IP = '123.56.81.29'


def migrate(source, destination, inventory):
    m.require(not any(destination[k] for k in ("namespaces","hosts","accounts","apps","domains","jobs","instances","middleware")),
              "目标已有数据，拒绝覆盖")
    m.require(destination['demo'] is False and not inventory["hosts"] and not inventory["sources"],
              "目标配置已变化")
    # This one-off import must stop if any new apps/jobs appeared after the inventory check.
    m.require(not source['apps'] and not source['jobs'] and not source['domains'],
              "源清单新增应用、历史任务或域名，需重新核对")
    m.require(len(source['servers'])==1 and source['servers'][0]['host']==IP, "原主机已变化")
    old = source['servers'][0]
    region=source["config"]["region"]
    m.require(region=="cn-hangzhou", "云账号地域已变化")
    s=destination
    m.register(s,"namespace",dict(ns=NS,name="光和圆"),inventory)
    inventory.setdefault("cloud",{}).setdefault("aliyun",{})[PROFILE]=NS
    a=dict(id=m.identity(),name="光和圆 · 阿里云",ns=NS,provider="aliyun",profile=PROFILE,
           regions=[region,"cn-beijing"],swas={"cn-beijing":IP},syncDNS=True,last=0,error="")
    s['accounts'].append(a)
    entries=cloud.discover(a,inventory)
    domains=cloud.domains(a,inventory)
    m.require("light-circle.cn" in domains and len(domains)==1,"域名清单发生变化")
    matches=[k for k,v in entries.items() if v[1]==IP and k[0]=="cn-beijing"]
    m.require(len(matches)==1 and len(entries)==1,"云实例与旧主机未一一对应")
    cloud.merge(s,a,entries)
    cloud.merge_domains(s,a,domains)
    h=s['hosts'][0]
    m.require(h["cloudState"]=="Running", "目标主机不在线")
    h.update(name=old["name"],env="prod",product="swas",monitorOnly=True,legacyId=old['id'])
    inventory["controllerHost"]=h["id"]
    m.log(s,"原运维系统迁移",NS,"正式环境 · 1 个阿里云账号 · 1 台轻量服务器 · 1 个域名 · 0 个应用")
    for event in s['audit']:
        event["actor"]="系统迁移"
    s["rev"]+=1
    return s


if __name__=="__main__":
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    os.umask(0o077)
    base=Path.cwd()
    stage=base/"stage"
    key=subprocess.run(["systemd-creds","decrypt","--name=legacy.key","legacy.key.enc","-"],
                       check=True,capture_output=True).stdout
    with tarfile.open("old-system.tgz") as tar:
        raw=tar.extractfile("var/lib/lc-ops/state").read()
    data=json.loads(AESGCM(key).decrypt(raw[:12],raw[28:]+raw[12:28],None))
    inv=json.loads((stage/"before.json").read_text())
    with sqlite3.connect('file:new-before.db?mode=ro',uri=True) as src:
        initial=json.loads(src.execute('select data from state where id=1').fetchone()[0])
    result=migrate(data["live"],initial,inv)
    encoded=json.dumps(result,ensure_ascii=False)
    for secret in [data["live"]["config"]["access"], data["live"]["config"]["secret"],
                   data["live"]["servers"][0].get("password"),data["hash"]]:
        if secret and len(secret)>5:
            m.require(secret not in encoded and secret not in json.dumps(inv), "禁止导出敏感字段")
    with sqlite3.connect(stage/"migrated.db") as target:
        target.execute("CREATE TABLE IF NOT EXISTS state (id INTEGER PRIMARY KEY, data TEXT NOT NULL)")
        target.execute("INSERT OR REPLACE INTO state VALUES(1,?)",(encoded,))
        assert target.execute('pragma integrity_check').fetchone()[0]=='ok'
    (stage/"migrated.json").write_text(json.dumps(inv,indent=2))
    print("Prepared",result["namespaces"][0]["name"], {k:len(result[k]) for k in ["accounts","domains","apps","hosts","jobs"]},
          "product",result["hosts"][0]["product"],"cloud DNS record count",result["domains"][0].get("recordCount"))
