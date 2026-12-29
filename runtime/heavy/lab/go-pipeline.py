"""Opt-in scheduling experiment for Go multi-stage Dockerfiles.

Use only on a reviewed, discarded Go build stage where module files are complete
before the download, later source copies preserve them, and the target command
can resolve its own dependencies. No persistent Go cache is imported.
"""
import argparse
from pathlib import Path
import re
import shutil

parser = argparse.ArgumentParser()
parser.add_argument("source", type=Path)
parser.add_argument("destination", type=Path)
parser.add_argument("--start-at", required=True, help="Unique single-line shell RUN prefix")
args=parser.parse_args()
if args.destination.resolve().is_relative_to(args.source.resolve()):
    parser.error("Choose a separate destination")
recipe=args.source / "Dockerfile"
if recipe.is_symlink() or not recipe.is_file():
    parser.error("Expected a regular Dockerfile")
lines=recipe.read_text().splitlines()
def unique(predicate):
    indexes=[i for i,s in enumerate(lines) if predicate(s)]
    if len(indexes)!=1:
        parser.error("Expected one download and one unambiguous build step")
    return indexes[0]
download=unique(lambda s:s=="RUN go mod download")
build=unique(lambda s:s.startswith(args.start_at))
command=lines[build]
if (download==0 or download>=build or not command.startswith("RUN ") or command.startswith(("RUN [","RUN --"))
    or command.rstrip().endswith("\\") or "<<" in command or "/tmp/bs-modules" in recipe.read_text()):
    parser.error("Expected a single shell command after the download")
stage=re.compile(r"(?i)^\s*FROM\s+")
if any(stage.match(s) for s in lines[download:build]) or not any(stage.match(s) for s in lines[build+1:]):
    parser.error("Both steps must be in the same intermediate stage")
lines[download]='RUN mkdir /tmp/bs-modules && cp -a . /tmp/bs-modules/'
lines[build]=('RUN (cd /tmp/bs-modules && go mod download && echo BS_MODULES_DONE) & fetch=$!; '
              '( '+command[4:]+' ) || exit $?; wait "$fetch"')
shutil.copytree(args.source,args.destination,symlinks=True)
(args.destination/"Dockerfile").write_text("\n".join(lines)+"\n")
