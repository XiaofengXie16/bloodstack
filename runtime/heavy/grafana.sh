#!/bin/sh
# Run in a temporary copy of the Grafana tree. Both engines use this recipe.
set -eu
tag="bs-grafana:trial-$$"
container=""
cleanup() {
    if [ -n "$container" ]; then docker rm -f "$container" >/dev/null; fi
    docker image rm "$tag" >/dev/null 2>&1 || true
}
trap cleanup EXIT
sed 's/build-base python3$/build-base python3 py3-setuptools/;s|^RUN yarn install --immutable$|RUN npm_config_nodedir=/usr/local yarn install --immutable --inline-builds|' Dockerfile >Dockerfile.trial
mv Dockerfile.trial Dockerfile
start=$(date +%s)
echo "START grafana $start"
docker build --no-cache --platform linux/arm64 --build-arg BINGO=false \
    --build-arg JS_PLATFORM=linux/arm64 -t "$tag" .
elapsed=$(($(date +%s)-start))
docker image inspect "$tag" --format '{{.Id}} {{.Architecture}}'
echo "BUILT grafana ${elapsed}s"
container=$(docker run -d -p 127.0.0.1::3000 "$tag")
address=$(docker port "$container" 3000/tcp)
for attempt in $(seq 1 60); do
    if curl --max-time 3 -fsS "http://$address/api/health" 2>/dev/null | grep -E '"database": *"ok"'; then
        curl --max-time 5 -fsS "http://$address/login" >../login.html
        grep -q '<title>' ../login.html
        echo "PASS grafana"
        exit 0
    fi
    sleep 1
done
docker logs --tail 15 "$container"
exit 1
