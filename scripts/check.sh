#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
case "$(blood --version)" in
    "blood 0.0.26 "*) ;;
    *) echo 'Use Blood 0.0.26' >&2; exit 1 ;;
esac
blood check
blood lint
blood test
blood build -o bloodstack
./bloodstack --help | grep -q '^Usage: bloodstack ps$'
sh test.sh
