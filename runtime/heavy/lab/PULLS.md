# Cold image transfer experiments

## Overlap before Dockerfile execution

A Dockerfile using an external frontend creates a dependency on frontend resolution. An optional local Go tool uses BuildKit's own Dockerfile parser to identify up to two Docker Hub bases on paths to the final stage, following named COPY and FROM references. It emits a separate [LLB graph](https://github.com/moby/buildkit#exploring-llb) with file operations to materialize those snapshots. The extra solve has no executable commands, receives no project files and has no exporter. The original build still resolves its own references and receives the unchanged Dockerfile. These speculative requests can consume quota, contend with other downloads or fetch unused bytes. A tag could change between the two resolves. No layer is retained across cold builds.

Leave this off on quota-limited or unreliable connections. The heuristic skips custom frontends, explicit build argument overrides and projects without an external Dockerfile directive. It is not a general Dockerfile evaluator. To run the opt-in test from the repository root after [setup](../COLD.md), use a Go installation compatible with the pinned module.

```sh
(cd runtime/heavy/prefetch && go test ./... && go build -o ../../build/prefetch .)
BS_CPUS=10 BS_MEMORY_MIB=16039 BS_GZIP_LEVEL=1 BS_PACK_CONTEXT=1 BS_PREFETCH=1 \
  python3 runtime/heavy/cold_compare.py /path/to/clean-blog --pairs 6 \
  --prefetch-control --match-gzip --verify /app/blog --verify
```

### Results and stopping condition

Three of six planned rounds completed before Docker Hub returned HTTP 429 for the Debian manifest in the fourth round. The first three rounds gave these times in seconds. Each round rotated the first participant.

| Round | BloodStack, speculative | BloodStack, standard fetch | OrbStack |
|---|---:|---:|---:|
| 1 | 13.624 | 14.691 | 15.424 |
| 2 | 13.404 | 14.743 | 14.621 |
| 3 | 13.717 | 14.648 | 15.857 |
| Median | 13.624 | 14.691 | 15.424 |
| 4, incomplete | HTTP 429 | 14.507 | 16.226 |

[All eleven verified builds](prefetch.json) passed application checks. The failure means the prototype did not meet a no-regression requirement. Network counters were added after round one. In rounds two and three each BloodStack variant received about 226.3 MB across its guest network. No evidence of a second full base image transfer appeared in those two pairs. The counters cannot determine the number of registry requests. BuildKit can attribute a wait to a shared vertex. A zero-second FROM line does not imply zero transfer time.

## Transport prototypes

The largest Bun layer in the build logs took several seconds to fetch and about 0.6 seconds to extract. The registry rate limit stopped further Docker Hub experiments. The [Node.js release checksums](https://nodejs.org/dist/v22.14.0/SHASUMS256.txt) provide independent input for isolated tests over a different network path. These are component experiments. Neither is wired into BuildKit.

- [Range requests](blob/node-transfer.log) used the same 28.64 MB xz object for each run and validated its SHA-256. The median was 0.938 seconds with one stream and 1.154 with four. Reject parallel ranges on this evidence.
- [Streaming gzip](blob/stream.log) used the same 53.55 MB gzip file for each run. Both paths stored the compressed input, decoded 187.84 MB to private temporary storage, synced both files, and checked the compressed digest and identical decoded hashes. Median time fell from 2.587 to 1.655 seconds over four trials per variant. The prototype does not extract tar entries, apply whiteouts, or publish snapshots. It does not establish a 36% improvement in Docker builds. The potential saving in a real build is bounded by the time spent waiting for extraction on its longest path.

```sh
cd runtime/heavy/lab/blob
python3 measure.py https://nodejs.org/dist/v22.14.0/node-v22.14.0-linux-arm64.tar.xz sha256:08bfbf538bad0e8cbb0269f0173cca28d705874a67a22f60b57d99dc99e30050
python3 measure.py --stream https://nodejs.org/dist/v22.14.0/node-v22.14.0-linux-arm64.tar.gz sha256:8cf30ff7250f9463b53c18f89c6c606dfda70378215b2c905d0a9a8b08bd45e0
```
