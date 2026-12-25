#!/bin/sh
# Executed by the isolated worker or sent over SSH. Arguments are validated in middleware.py.
set -eu
umask 077
fail() { echo "lc:error:$1"; exit 1; }

detect_platform() {
 case "$(uname -s)" in
  Linux) os=Linux ;;
  Darwin) os=macOS ;;
  *) fail os ;;
 esac
 case "$(uname -m)" in
  x86_64|amd64) arch=x86_64; platform=linux/amd64 ;;
  aarch64|arm64) arch=ARM64; platform=linux/arm64 ;;
  *) fail arch ;;
 esac
 echo "lc:platform:$os:$arch"
 export PATH="$PATH:/usr/local/bin:/opt/homebrew/bin:/Applications/Docker.app/Contents/Resources/bin:$HOME/.docker/bin"
 command -v docker >/dev/null || fail docker
 endpoint=${DOCKER_HOST:-}
 if [ -z "$endpoint" ] || [ -n "${DOCKER_CONTEXT:-}" ]; then
  endpoint=$(docker context inspect --format '{{.Endpoints.docker.Host}}') || fail docker
 fi
 case "$endpoint" in unix:///*) ;; *) fail context ;; esac
 unset DOCKER_CONTEXT
 export DOCKER_HOST="$endpoint"
 engine=$(docker info --format '{{.OSType}}') || fail docker
 [ "$engine" = linux ] || fail context
}

create_instance() {
 [ ! -e "$dir" ] && [ ! -L "$dir" ] || fail exists
 mkdir -p "$root" && [ ! -L "$root" ] && [ -O "$root" ] && [ -w "$root" ] || fail path
 echo lc:pull
 if [ "${CLOUDSHIP_OFFICIAL_ECR:-0}" = 1 ] && docker pull --platform "$platform" "public.ecr.aws/docker/library/$kind:$version" >/dev/null; then
  image="public.ecr.aws/docker/library/$kind:$version"
 else
  docker pull --platform "$platform" "$image" >/dev/null || fail pull
 fi
 echo lc:create
 # An exclusive mkdir also prevents races between two records for one physical host.
 mkdir "$dir" || fail exists
 mkdir "$dir/data" || fail path
 password=$(od -An -N24 -tx1 /dev/urandom | tr -d ' \n')
 [ "${#password}" = 48 ] || fail secret
 printf '%s\n' "$password" > "$dir/password" || fail path
 printf 'image=%s\nplatform=%s\nport=127.0.0.1:%s\n' "$image" "$platform" "$port" > "$dir/instance.conf" || fail path
 # The private parent stays 0700. A read-only bind must be readable by the image's service user.
 set -- --platform "$platform" --name "$name" --label "cn.light-circle.middleware=$instance" \
  --restart unless-stopped -p "127.0.0.1:$port:$port"
 case "$kind" in
  redis)
   printf 'dir /data\nappendonly yes\nrequirepass %s\n' "$password" > "$dir/redis.conf"
   chmod 0444 "$dir/redis.conf"
   set -- "$@" -v "$dir/data:/data:Z" -v "$dir/redis.conf:/etc/lc-redis.conf:ro,Z" \
    "$image" redis-server /etc/lc-redis.conf ;;
  mysql|postgres)
   chmod 0444 "$dir/password"
   set -- "$@" -v "$dir/password:/run/lc-password:ro,Z"
   if [ "$kind" = mysql ]; then
    set -- "$@" -v "$dir/data:/var/lib/mysql:Z" -e MYSQL_ROOT_PASSWORD_FILE=/run/lc-password
   else
    dest=/var/lib/postgresql/data
    if [ "${version%%.*}" -ge 18 ]; then dest=/var/lib/postgresql; fi
    set -- "$@" -v "$dir/data:$dest:Z" -e POSTGRES_PASSWORD_FILE=/run/lc-password
   fi
   set -- "$@" "$image" ;;
  *) fail create ;;
 esac
 unset password
 cid=$(docker create "$@") || fail create
 echo "lc:managed:$version"
}

ready() {
 case "$kind" in
  redis) reply=$(docker exec "$cid" sh -c 'REDISCLI_AUTH="$(sed -n "s/^requirepass //p" /etc/lc-redis.conf)" redis-cli --raw ping') && [ "$reply" = PONG ] ;;
  mysql) reply=$(docker exec "$cid" sh -c 'MYSQL_PWD="$(cat /run/lc-password)" mysql --protocol=TCP -h127.0.0.1 -uroot -Nse "SELECT 1"') && [ "$reply" = 1 ] ;;
  postgres) reply=$(docker exec "$cid" sh -c 'PGPASSWORD="$(cat /run/lc-password)" psql -h 127.0.0.1 -U postgres -Atc "SELECT 1"') && [ "$reply" = 1 ] ;;
 esac
}

main() {
 op=$1 kind=$2 version=$3 instance=$4 port=$5
 case "$HOME" in /*) ;; *) fail path ;; esac
 case "$HOME" in *:*) fail path ;; esac
 root=/var/lib/cloudship-mid
 dir="$root/$kind"
 image="docker.io/library/$kind:$version"
 name="cloudship-mid-$kind"
 detect_platform
 if [ "$op" = probe ]; then
  [ -w "$root" ] && [ ! -L "$root" ] || fail path
  echo lc:ready
  return
 fi
 if cid=$(docker container inspect --format '{{.Id}}' "$name"); then
  owner=$(docker container inspect --format '{{index .Config.Labels "cn.light-circle.middleware"}}' "$cid") || fail missing
  [ "$owner" = "$instance" ] || fail exists
  original=$(docker container inspect --format '{{.Config.Image}}' "$cid") || fail missing
  echo "lc:managed:${original##*:}"
  [ "$op" != install ] || fail exists
 elif [ "$op" = install ]; then
  create_instance
 else
  fail missing
 fi

 case "$op" in
  install|start)
   echo lc:start
   docker start "$cid" >/dev/null || fail start ;;
  stop)
   echo lc:stop
   docker stop -t 60 "$cid" >/dev/null || fail stop
   echo lc:stopped
   return ;;
  check)
   state=$(docker container inspect --format '{{.State.Status}}' "$cid") || fail missing
   case "$state" in exited|created) echo lc:stopped; return ;; running) ;; *) fail health ;; esac ;;
  *) fail missing ;;
 esac
 echo lc:wait
 tries=75
 if [ "$op" = check ]; then tries=1; fi
 while ! ready; do
  tries=$((tries-1))
  [ "$tries" -gt 0 ] || fail health
  sleep 2
 done
 echo lc:running
}
main "$@" </dev/null 2>/dev/null
