#!/bin/sh
# Exercise an arbitrary local Dockerfile with no registry access.
set -eu
cd "$(dirname "$0")/../.."
export PATH="$PWD/runtime:$PATH"
tmp=$(mktemp -d)
export BS_CACHE_DIR="$tmp/cache"
trap 'python3 runtime/heavy/shared.py stop; rm -rf "$tmp"' EXIT
context="$tmp/sample project"
mkdir "$context"
printf 'FROM scratch\nARG MESSAGE\nLABEL message=$MESSAGE\nCOPY . /data/\n' >"$context/Testfile"
printf 'ignore-me\n' >"$context/.dockerignore"
echo keep >"$context/payload"
echo private >"$context/ignore-me"
./bloodstack vm build "$context" -f Testfile --output "$tmp/image.tar" --build-arg 'MESSAGE=two words'
python3 - "$tmp/image.tar" <<'PY'
import json, sys, tarfile
with tarfile.open(sys.argv[1]) as archive:
    manifest, = json.load(archive.extractfile("manifest.json"))
    config = json.load(archive.extractfile(manifest["Config"]))
    assert config["config"]["Labels"]["message"] == "two words"
    with tarfile.open(fileobj=archive.extractfile(manifest["Layers"][0])) as layer:
        assert layer.extractfile("data/payload").read() == b"keep\n"
        assert "data/ignore-me" not in layer.getnames()
PY
if ./bloodstack vm build "$context" -f Testfile --output "$tmp/image.tar"; then exit 1; fi
printf 'FROM scratch\nCOPY missing /data\n' >"$context/Testfile"
if ./bloodstack vm build "$context" -f Testfile --output "$tmp/fail.tar"; then exit 1; fi
test ! -e "$tmp/fail.tar"
# The second build must reuse the store, and --cold must not.
printf 'FROM scratch\nCOPY . /data/\n' >"$context/Testfile"
./bloodstack vm build "$context" -f Testfile --output "$tmp/a.tar" >/dev/null
./bloodstack vm build "$context" -f Testfile --output "$tmp/b.tar" >"$tmp/b.log"
grep -q CACHED "$tmp/b.log"
./bloodstack vm build "$context" -f Testfile --cold --output "$tmp/c.tar" >"$tmp/c.log"
if grep -q CACHED "$tmp/c.log"; then exit 1; fi
echo "PASS builds"
