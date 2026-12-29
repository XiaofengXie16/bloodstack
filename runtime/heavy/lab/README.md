# Cold builds on an Apple Silicon Mac

For full-platform measurements see the [large build study](LARGE.md). The [image transfer experiments](PULLS.md) cover speculative base fetching, parallel byte ranges and streaming decompression.

We tested three changes that apply to unmodified Dockerfiles. The [50-search notebook](SEARCHES.md) records the query, a selected source, and its relevance. Search results informed the hypotheses. The observations below come from this Mac.

## Results on the unchanged JavaScript application

BloodStack finished first in all four pairs with matched compression. Its median was **14.046 seconds**, 9.9% less time than OrbStack's 15.592 seconds. The individual leads ranged from 0.862 to 1.972 seconds. Both produced 67,665,920-byte archives throughout this control. All eight images passed the application verifier, including 60 embedded files, routes, feeds and API behavior. Equal sizes and passing tests do not imply byte-identical images.

| Configuration | Pairs | BloodStack median | OrbStack median | BloodStack wins |
|---|---:|---:|---:|---:|
| Previous UDP-first run | 3 | 18.157 s | 16.734 s | 0 |
| TCP for the builder only | 3 | 15.241 s | 16.291 s | 3 |
| TCP, packed context, gzip 1 against standard OrbStack export | 4 | 14.353 s | 16.592 s | 4 |
| TCP, packed context, gzip 1 on both engines | 4 | 14.046 s | 15.592 s | 4 |

[Per-run measurements](stages.json) include the earlier baseline and 22 new verified application builds. Each pair alternated which engine ran first. The pinned builder tools were already present, and every builder started with empty application, image and dependency stores. BloodStack boot and shutdown and OrbStack Buildx builder creation are included. OrbStack's VM was running. Both timers ended with a local Docker archive before image load and verification. The tests used one Mac, 10 CPUs per VM and roughly 16 GiB per VM. External network conditions and upstream caches were uncontrolled. The earlier baseline was collected separately. This compares fresh builders on one application. A user with a running shared Docker builder will see different results.

The frontend resolution median moved from 2.8 to 0.7 seconds after scoping TCP to the builder. With compression matched, the largest measured BloodStack stage was pulling and extracting the Bun base at 5.75 seconds. Dependency installation took 2.75 seconds, compilation 1.30 and export 1.00. Stages overlap. Do not add medians. OrbStack's dependency installation was slightly faster at 2.60 seconds. The 13.5% lead against standard compression includes a size tradeoff and should not be presented as an engine-only gain.

The next experiment should trace layer fetch, unpack and first read for an independent large build. Test whether starting a stage before every base layer is unpacked saves time through export, including any cost of constructing or fetching an index.

## Why start with the first lookup?

Image pulls, layer extraction and compilation can overlap. An external Dockerfile frontend must resolve before BuildKit can interpret the project. See [Docker’s frontend documentation](https://docs.docker.com/build/buildkit/frontend/) and [BuildKit’s dependency graph](https://docs.docker.com/build/buildkit/). On this project, a two-second delay here extends the entire build. The VM already starts the builder in under a second. Eliminating boot completely would save less than that delay.

Go can wait for both address families when looking up a host. [Go resolver source](https://go.dev/src/net/dnsclient_unix.go) and a [case study of lost UDP responses](https://lambda.lt/blog/2018/racy_conntrack.html) motivated testing transport, request order and retries. The exact cause of lost time inside Apple NAT remains unknown.

Five guest probes took 2.016–2.049 s to resolve the first registry name. When authentication came first, its lookup took 1.010 and 2.025 s while the registry took 2 and 8 ms. Pinging the gateway, disabling EDNS and removing the search domain did not reliably eliminate the delay. In a separate alternating test the two TCP trials took 5 and 7 ms. The UDP-first controls took 1.298 and 3.024 s. The latter returned only IPv6 addresses and the HTTP request failed. These probes measure guest lookups, not a completely cold upstream DNS hierarchy.

[DNS over TCP](https://www.rfc-editor.org/rfc/rfc7766.html) has connection overhead. Forcing it on every process broke a Bun dependency download in testing. The builder now uses TCP while [BuildKit's DNS settings](https://github.com/moby/buildkit/blob/master/docs/buildkitd.toml.md) retain the prior policy for Dockerfile RUN commands. No project-specific hostnames are configured in the engine.

## Compression and file transfer

- [Compression test](export.json) used a scratch image containing a real BuildKit executable. Level 1 gzip took a median 2.008 s end to end against 2.924 s at the default. Archive size grew from 35.64 to 37.90 MB. The extracted file hash matched in every trial. Smaller archives may still win for uploads. See [exporter settings](https://docs.docker.com/build/exporters/).
- [Context test](context.json) used 4,096 small JavaScript files. A single tar transfer reduced median time from 2.479 to 1.956 s, including packing, extraction, and image export. Every output file was checked and an ignored test file was absent. A [VirtioFS design presentation](https://kvm-forum.qemu.org/2019/virtio-fs_%20A%20Shared%20File%20System%20for%20Virtual%20Machines.pdf) explains why per-file operations can be expensive. The synthetic tree isolates metadata work and does not predict a particular application’s speedup.

## Ideas deferred

[Slacker](https://www.usenix.org/conference/fast16/technical-sessions/presentation/harter) and [Starlight](https://www.usenix.org/conference/nsdi22/presentation/chen-jun-lin) suggest fetching a subset of image data or overlapping transfers and execution. Build-only stages that read little of a large base are a promising target. A portable output archive still needs all the final layers. [SOCI](https://github.com/awslabs/soci-snapshotter/blob/main/docs/considerations.md) also depends on suitable indexes. Test bytes actually read before adding this infrastructure. Shared registry mirrors, dependency snapshots and warm application caches change the cold-build question.

## Reproducing the tests

From the repo root, complete [builder setup](../COLD.md). Use a clean checkout and keep the output directory outside the input tree. The DNS probe requires Go and sends unauthenticated requests to Docker Hub, npm and the Go module proxy. It reports cumulative milliseconds from the start of each request. The binary test reads a local tool from the pinned BuildKit image on OrbStack. The source test generates its own input.

```sh
python3 runtime/heavy/lab/dns.py
python3 runtime/heavy/lab/export.py
python3 runtime/heavy/lab/context.py
export BS_CPUS=10 BS_MEMORY_MIB=16039
python3 runtime/heavy/cold_compare.py /path/to/blog --pairs 3 --verify /app/blog --verify >scoped.json 2>scoped.log
BS_PACK_CONTEXT=1 BS_GZIP_LEVEL=1 python3 runtime/heavy/cold_compare.py /path/to/blog --pairs 4 --verify /app/blog --verify >combined.json 2>combined.log
python3 runtime/heavy/lab/summarize.py scoped.log combined.log
```

The final two commands target the [specific benchmark fixture](../COLD.md). Use the application’s own verification command for other images. The log summarizer recognizes that fixture's BuildKit stages and application success message.

For a matched compression control, add `--match-gzip` before `--verify` to the four-pair command. Both builders then receive the same compression settings. This control changes the comparison against OrbStack and leaves BloodStack's settings alone.

[Lookup observations](lookup.json) record cumulative milliseconds. The trace series uses the original UDP-first settings. Swap reverses the first two hostnames. Neighbor sends a gateway ping, concurrent permits parallel lookups, and both combines those two changes. Edns disables EDNS, nosearch removes the search suffix, and tcp uses TCP DNS. The alternating series repeats the two transport settings with the checked-in probe. The final control has a DNS event without a subsequent successful TCP connection. The first probe harness also reported a missing image after the trace-only guest exited because the wrapper expected a build archive. The dedicated diagnostic no longer expects an image.
