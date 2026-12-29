"""Create a temporary benchmark context using public ECR copies of the original base digests."""
from pathlib import Path
import shutil
import sys

dst = Path(sys.argv[1])
shutil.copytree(Path.home() / "Library/Caches/bloodstack/sources/grafana", dst, symlinks=True)
recipe = dst / "Dockerfile"
text = recipe.read_text()
for before,after in [
    ("# syntax=docker/dockerfile:1", "# Use pinned BuildKit's bundled frontend"),
    ("ARG GO_IMAGE=golang:1.23.5-alpine","ARG GO_IMAGE=public.ecr.aws/docker/library/golang@sha256:47d337594bd9e667d35514b241569f95fb6d95727c24b19468813d596d5ae596"),
    ("ARG JS_IMAGE=node:22-alpine","ARG JS_IMAGE=public.ecr.aws/docker/library/node@sha256:83d923b3c7447fd998cbada9d918d67f64efc7375a104f4ce681f0e8cd496400"),
    ("ARG BASE_IMAGE=alpine:3.20","ARG BASE_IMAGE=public.ecr.aws/docker/library/alpine@sha256:d9e853e87e55526f6b2917df91a2115c36dd7c696a35be12163d44e6e2a4b6bc"),
    ("ARG JS_PLATFORM=linux/amd64","ARG JS_PLATFORM=linux/arm64"),
    ('ARG BINGO="true"','ARG BINGO="false"'),
    ("make build-base python3","make build-base python3 py3-setuptools"),
    ("RUN yarn install --immutable","RUN npm_config_nodedir=/usr/local yarn install --immutable --inline-builds"),
]:
    if text.count(before)!=1:
        raise ValueError(before)
    text=text.replace(before,after)
recipe.write_text(text)
