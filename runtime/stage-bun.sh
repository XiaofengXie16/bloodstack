# Run inside a staged guest with a clean host output directory.
set -eu
test "$PWD" = /project || { echo "Invalid workdir" >&2; exit 2; }
test -d /host/src || { echo "Source missing" >&2; exit 2; }
dest=${1:-.output}
case "$dest" in */*|.|..) exit 2 ;; esac
test ! -e "/host/$dest" || { echo "Output already exists" >&2; exit 2; }
cp -R /host/src /host/public /host/scripts /host/package.json /host/bun.lock /host/tsconfig.json /host/bunfig.toml /host/env.d.ts .
bun run build
cp -R .output "/host/$dest"
