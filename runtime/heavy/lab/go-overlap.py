"""Opt-in recipe experiment for Go projects with a separate, discarded build stage."""
import argparse
from pathlib import Path
import re
import shutil

parser = argparse.ArgumentParser()
parser.add_argument("source",type=Path)
parser.add_argument("destination",type=Path)
args=parser.parse_args()
if args.destination.resolve().is_relative_to(args.source.resolve()):
    parser.error("Use a new directory outside the source")
recipe=(args.source/"Dockerfile").read_text()
target="RUN go mod download"
if recipe.splitlines().count(target)!=1:
    parser.error("Expected one plain go mod download layer")
before,after=recipe.split("\n"+target+"\n",1)
if not re.search(r"(?im)^FROM ",after):
    parser.error("Do not install compiler artifacts into a final image")
# Do not touch workspace manifests from the background build. Use a bounded
# number of workers and the current stage's empty, private compiler cache.
step="""RUN set -e; \\
    (cd / && GOWORK=off GO111MODULE=off GOTOOLCHAIN=local go build -p 4 std && echo BS_STDLIB_DONE) & stdpid=$!; \\
    go mod download; echo BS_MODULES_DONE; wait "$stdpid"
"""
shutil.copytree(args.source,args.destination,symlinks=True)
output=args.destination/"Dockerfile"
if output.is_symlink():
    parser.error("Expected a regular Dockerfile")
output.write_text(before+"\n"+step+after)
