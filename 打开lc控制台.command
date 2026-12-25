#!/bin/zsh
set -eu
url=http://127.0.0.1:8790/
function cloudship_live_ready {
    /usr/bin/curl --noproxy '*' --max-time 3 --fail --silent "${url}api/health" |
        /usr/bin/env python3 -B -c 'import json, sys; s=json.load(sys.stdin); sys.exit(0 if s.get("service")=="cloudship" and s.get("ok") is True else 1)' 2>/dev/null
}
if cloudship_live_ready; then
    /usr/bin/open "$url"
    exit 0
fi
/usr/bin/ssh -N -T -o BatchMode=yes -o StrictHostKeyChecking=yes -o ForwardAgent=no -o ExitOnForwardFailure=yes -o ConnectTimeout=10 -o ServerAliveInterval=30 -o ServerAliveCountMax=3 -L 127.0.0.1:8790:127.0.0.1:8790 lc &
tunnel=$!
trap 'kill "$tunnel" 2>/dev/null || true' EXIT
for attempt in {1..30}; do
    sleep 0.5
    kill -0 "$tunnel" 2>/dev/null || { echo "无法连接 lc，请检查 SSH 或 8790 端口。"; exit 1; }
    if cloudship_live_ready; then
        /usr/bin/open "$url"
        echo "已连接 lc。使用期间请保留此窗口，按 Ctrl+C 可断开隧道。"
        wait "$tunnel"
        exit 0
    fi
done
echo "无法访问 Cloudship。请检查 lc 上的 cloudship.service。"
exit 1
