#!/bin/sh
set -eu
export DOCKER_CONTEXT=orbstack
id=$(docker run -d -p 127.0.0.1::3000 "$1")
trap 'docker rm -f "$id" >/dev/null' EXIT
url=http://$(docker port "$id" 3000/tcp)
for i in $(seq 1 60); do
    if curl --max-time 3 -fsS "$url/api/health" 2>/dev/null | grep -E '"database": *"ok"'; then
        html=$(curl --max-time 5 -fsS "$url/login")
        echo "$html" | grep -q '<title>'
        echo 'PASS grafana'
        exit 0
    fi
    sleep 1
done
docker logs --tail 20 "$id"
exit 1
