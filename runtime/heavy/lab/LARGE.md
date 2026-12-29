# Large application cold builds

**Best verified BloodStack run** — 265.5 seconds with the optional [Go scheduling experiment](#scheduling-experiments), down 39.1 seconds. OrbStack finished the same recipe in 254.2 seconds. We have not reached parity on this workload.

## The limiting path in Grafana 11.5.1

BloodStack took **304.575 seconds** and OrbStack took **283.731 seconds** in one matched cold pair. This misses the parity target by 20.844 seconds, or 7.3% of OrbStack's time. Both images loaded, started and passed the database health and login-page checks. A single pair is directional evidence.

| Measured step | BloodStack, seconds | OrbStack, seconds |
| --- | ---: | ---: |
| Go base image | 5.6 | 6.0 |
| Go module download | 106.5 | 97.8 |
| Backend generation and build | 169.3 | 162.9 |
| Yarn install | 56.3 | 54.8 |
| Frontend production build | 163.3 | 169.1 |

The Go dependency and backend steps run in sequence and took 275.8 seconds together, about 91% of the end-to-end BloodStack run. The frontend branch ran concurrently and finished first. Its 5.8-second compilation advantage did not move the finish line. Reducing base image transfer time cannot close the measured gap by itself.

Inside the 169.3-second backend step, Wire reported generated output after 51.82 seconds. The server compiler started at 72.14 seconds. The next executable started at 168.4 seconds. The first server build therefore occupied roughly 96 seconds including linking. The aggregate guest [resource samples](large-profile.json) show intervals above 90% CPU utilization during compilation. Guest network traffic exceeded 30 MB/s during parts of dependency resolution and was close to zero in other intervals. These samples do not attribute activity to individual processes. They cannot distinguish waiting for metadata from work in the package manager.

## PostHog has a different bottleneck

In the earlier OrbStack ARM64 compatibility build, the Python setup step took 135.7 seconds and the plugin-server setup step took 132.6 seconds. The steps include system packages and native dependency installation. The plugin-server and browser builds themselves took 17.1 and 10.5 seconds respectively. The two setup branches overlap. This is useful for selecting the next test, not a speed comparison. The historical production Dockerfile needs the Debian archive compatibility change, and BloodStack's AMD64 emulation failed in a dependency post-install script.

## Controls and reproduction

Use the [heavy workload guide](../README.md) for the pinned Grafana sources and [builder setup](../COLD.md) for standalone BuildKit. A Docker Hub rate limit interrupted a separate small-project experiment. For Grafana both engines used the same [fixture generator](grafana-context.py), switching to Amazon ECR Public copies of all three base images with identical original index digests. Both used the bundled Dockerfile frontend, ARM64, the earlier Node header and setuptools compatibility settings, and disabled optional Bingo downloads. These common recipe settings are outside the runtime. No application source changes are needed.

The test used 10 vCPUs and approximately 16 GiB with empty build stores. It includes image archive export with gzip level 1 on both sides. BloodStack used packed source transfer, guest startup, five-second sampling and shutdown. OrbStack's VM was running, and a new Buildx builder was created inside it. Loading and checking are outside the timer. Old measurements with different registries, export formats or timer boundaries are not interchangeable with this run.

```sh
case_dir=$(mktemp -d)
python3 runtime/heavy/lab/grafana-context.py "$case_dir/base"
export PATH="$PWD/runtime:$PATH"
export BS_CPUS=10 BS_MEMORY_MIB=16039 BS_GZIP_LEVEL=1 BS_PACK_CONTEXT=1 BS_PROFILE_BUILD=1
python3 runtime/heavy/cold_compare.py "$case_dir/base" --pairs 1 --match-gzip --check-script runtime/heavy/lab/check-grafana.sh >pair.json 2>pair.log
python3 runtime/heavy/lab/large_report.py pair.log
```

For another trusted project, set BS_PROFILE_BUILD=1 and capture a single build's output. The report groups numbered steps, preserves the longest reported time for repeated progress lines and shows CPU, I/O wait, available memory and receive throughput. It does not sum overlapping stages. Original logs may contain private project information.

```sh
BS_PROFILE_BUILD=1 ./bloodstack vm build /path/to/project --output /tmp/project.tar >build.log 2>&1
python3 runtime/heavy/build_profile.py build.log
```

## Scheduling experiments

Both experiments run inside an otherwise cold, disposable Go build stage. They generate separate copies and never modify the supplied project. Neither transformation is applied by default. Both are portable to other BuildKit engines.

**Compiling the standard library during downloads** took 8.546 seconds in the background. Wire finished in 46.54 seconds instead of 51.82, but the entire backend step took 171.9 seconds instead of 169.3. The total fell to 296.19 seconds and the image passed health checks. Almost all of the difference is accounted for by the dependency step itself, which fell from 106.5 to 98.2 seconds. This trial provides little evidence for adopting the change.

**Overlapping module downloads with the application build** uses a private copy of the module manifests and shares the initially empty Go module cache within that one build. The original frontend and server commands still run. The build waits for the downloader and fails if either operation fails. Do not apply this mechanically. In particular, the module download must not be responsible for rewriting files used later, source copies must preserve the module definitions, and the target command must resolve its own dependencies. The helper is for a reviewed, trusted intermediate Go stage with a regular single-line shell RUN and a working directory separate from /tmp. Do not use it for offline compilation or a final runtime stage.

To reproduce from the same terminal as the base run, use a new destination for each recipe. The stand-alone experiment timings are from the CLI immediately before exit. The comparison harness measures its subprocess through exit and includes small launch and teardown costs.

```sh
python3 runtime/heavy/lab/go-overlap.py "$case_dir/base" "$case_dir/std"
python3 runtime/heavy/lab/go-pipeline.py "$case_dir/base" "$case_dir/parallel" --start-at "RUN make build-go "
python3 runtime/heavy/cold_compare.py "$case_dir/parallel" --pairs 1 --match-gzip --check-script runtime/heavy/lab/check-grafana.sh
```

The [recorded stage times](large-results.json) and [overlapped run profile](pipeline-profile.json) show why the second experiment helped. On BloodStack, generation reported its result at 104.5 seconds and the module downloader finished at 114.6 seconds in the same step. The main server compilation started at 125.9 seconds. The combined step took 233.9 seconds, down from the 275.8 seconds taken by the two separate steps. Frontend time rose to 181.8 seconds but still finished ahead of the backend. Guest receive traffic was similar at 2.104 GB versus 2.102 GB. The same optimization also helped OrbStack.

| Cold build | BloodStack | OrbStack |
|---|---:|---:|
| Separate dependency step | 304.575 s | 283.731 s |
| Overlap with application build | 265.500 s | 254.214 s |
| Reduction | 12.8% | 10.4% |

Both engines passed the database and login checks in all four builds. This is one run per engine per configuration. Network variability, timing boundaries and run order limit precision. This is a build recipe result. The regular BloodStack command does not automatically reschedule application commands.

## Rejected disk experiment

With the overlapping recipe, a disposable guest disk formatted without a journal and with lazy inode initialization took 288.004 seconds and passed both checks. The backend took 237.0 seconds and the frontend took 200.8 seconds. This single trial did not justify changing storage defaults. The experimental runtime branch was removed.

## Next bottleneck

Measure module metadata requests separately from archive transfers. The parallel Go download finished at 114.6 seconds on BloodStack and 77.47 seconds on OrbStack, but both overlapped compilation. The main server compiler started 15.4 seconds later on BloodStack. Compare traffic and CPU scheduling during that window before changing the image downloader. On projects with no Go backend, first identify the longest path using the same stage and resource report.
