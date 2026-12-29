# Cold build research log

Each entry records a search, a selected source, and how it informed the experiment design. These are screening notes. A proposed mechanism is not evidence that BloodStack exhibits it.

1. [OrbStack architecture networking virtiofs macOS](https://docs.orbstack.dev/architecture) — Shared VM, custom network and file sharing are three distinct variables.
2. [Apple virtualization VZNATNetworkDeviceAttachment DNS proxy macOS packet delay](https://developer.apple.com/documentation/virtualization/vznatnetworkdeviceattachment?changes=_1_2&language=objc) — Apple NAT mediates guest traffic. Measure phases inside the guest.
3. [Lima host resolver DNS macOS virtualization guest hostresolver](https://lima-vm.io/docs/config/network/user/) — A host resolver bridge is an alternative when the VM resolver differs from macOS.
4. [gvisor tap vsock performance macOS virtual network container DNS](https://github.com/containers/gvisor-tap-vsock/blob/main/README.md) — A user-space network backend adds a forwarding path to benchmark.
5. [vpnkit design macOS DNS Docker Desktop networking blog David Scott](https://www.docker.com/blog/docker-unikernels-open-source/) — VPNKit illustrates translating VM traffic into host connections.
6. [Go net dnsclient_unix.go single-request-reopen timeout AAAA A](https://go.googlesource.com/go/%2B/dbc17037815bdce5df3f355f2171c57804f7870e) — Serial and parallel A and AAAA lookups make a useful controlled comparison.
7. [Kubernetes five second DNS delay conntrack race A AAAA blog](https://lambda.lt/blog/2018/racy_conntrack.html) — A timer-shaped delay motivates checking packet loss. Kubernetes conntrack is a different environment.
8. [RFC 8305 happy eyeballs DNS resolution delay 50ms](https://www.rfc-editor.org/info/rfc8305/) — Time address selection separately from connection attempts.
9. [Go issue DNS AAAA waiting slow parallel A lookup NAT](https://github.com/golang/go/issues/57697) — One slow address family can delay a Go HTTP request.
10. [macOS vmnet DNS NAT AAAA Apple virtualization Linux delay DNS](https://developer.apple.com/documentation/vmnet) — Packet-level integration is a larger engineering investment than changing the resolver transport.
11. [moby buildkit registry resolver TCP connections limits maxRegistryConcurrency](https://github.com/moby/buildkit/blob/master/docs/buildkitd.toml.md) — Check worker and registry limits before adding scheduling logic.
12. [Buildkit dockerfile syntax frontend image resolution cold build docker docs](https://docs.docker.com/build/buildkit/frontend/) — External Dockerfile frontends can introduce a registry dependency before base pulls.
13. [buildkit buildctl exporter compression-level gzip docker output documentation](https://crazymax.dev/buildkit/usage/output/) — Vary the exporter compression level and record archive bytes.
14. [buildkit parallel layer download unpack performance containerd concurrent downloads](https://github.com/containerd/containerd/issues/2886) — Downloading and unpacking have separate costs and can overlap.
15. [docker buildkit registry mirror configuration connections documentation](https://docs.docker.com/build/buildkit/configure/) — Mirrors change the source and cache state. Exclude them from a cold comparison.
16. [OCI distribution spec manifest blob redirect GET HEAD](https://github.com/opencontainers/distribution-spec/blob/main/spec.md?plain=1) — Manifest negotiation precedes content-addressed blob retrieval.
17. [containerd parallel pull unpack layers performance download bottleneck blog](https://thenewstack.io/accelerating-eks-image-pulls/) — Large-image optimizations need a workload with large layers.
18. [BuildKit performance build trace OpenTelemetry buildctl debug](https://github.com/moby/buildkit/blob/master/README.md) — Instrument the solver before replacing its execution model.
19. [Docker buildx provenance default docker exporter single platform documentation](https://docs.docker.com/build/building/variables/) — Control build arguments and metadata settings across comparison arms.
20. [Buildkit source local filesync metadata dockerignore context transfer](https://github.com/moby/buildkit/blob/master/frontend/dockerfile/docs/reference.md?plain=1) — Respect the Dockerfile and its context rules when staging files.
21. [Slacker Fast Distribution Docker Containers OSDI paper image bytes](https://www.usenix.org/system/files/conference/fast16/fast16-papers-harter.pdf#page=2) — Measure how much of a base image a build reads before adopting lazy loading.
22. [Starlight fast container provisioning WAN academic paper](https://www.usenix.org/conference/nsdi22/presentation/chen-jun-lin) — Overlap independent transfers and execution, counting all bytes needed for the export.
23. [eStargz lazy pulling benchmarking containerd blog](https://blogs.oracle.com/cloud-infrastructure/testing-estargz-lazy-pulling) — Seekable layers need suitable image publication or conversion.
24. [SOCI snapshotter lazy loading tradeoffs AWS image index](https://github.com/awslabs/soci-snapshotter/blob/main/docs/considerations.md) — Index availability and remote page misses limit the applicability of lazy loading.
25. [DADI block level image service paper Alibaba](https://www.usenix.org/conference/atc20/presentation/li-huiba) — Block-level access may help read-sparse workloads.
26. [Dragonfly Nydus container image acceleration RAFS paper](https://github.com/dragonflyoss/nydus) — A new image format entails distribution and compatibility work.
27. [FastCDC container layer deduplication registry paper](https://ieeexplore.ieee.org/abstract/document/9055082/) — Chunking pays off when a matching content store exists.
28. [FaaSNet scalable container provisioning paper](https://arxiv.org/abs/2105.11229) — Peer distribution needs multiple consumers for the same data.
29. [Wharf accelerating container images file system paper P2P](https://research.ibm.com/publications/wharf-sharing-docker-images-in-a-distributed-file-system) — A shared image filesystem changes the cold-storage assumption.
30. [Docker registry workload characterization paper layer reuse](https://research.ibm.com/publications/improving-docker-registry-design-based-on-production-workload-analysis) — Registry reuse statistics do not imply a single empty builder can reuse layers.
31. [virtiofs metadata performance shared filesystem cache DAX Linux kernel](https://kvm-forum.qemu.org/2019/virtio-fs_%20A%20Shared%20File%20System%20for%20Virtual%20Machines.pdf#page=15) — Host round trips can dominate metadata-heavy directory walks.
32. [virtiofs small files performance benchmark macos docker linux](https://www.jeffgeerling.com/blog/2022/new-docker-mac-virtiofs-file-sync-4x-faster/) — Test large source trees separately from few-file builds.
33. [Virtiofs shared file system FUSE overhead academic paper](https://atlarge-research.com/pdfs/2023-systor-dpfs.pdf#page=3) — Evaluate file access costs per operation before adding an extra copy.
34. [Linux overlayfs performance copy_up kernel documentation metadata](https://kernel.org/doc/html/latest/filesystems/overlayfs.html) — Copy-up matters when a build modifies large lower-layer files.
35. [ext4 lazy inode initialization journal performance kernel docs](https://www.kernel.org/doc/html/latest/admin-guide/ext4.html) — Keep write ordering and durability intact on exported files.
36. [Linux tmpfs memory pressure docker build linux kernel documentation](https://cdn.kernel.org/doc/html/latest/filesystems/tmpfs.html) — Memory-backed writes compete with compilers for RAM.
37. [Apple VZDiskImageStorageDeviceAttachment caching mode synchronization performance](https://developer.apple.com/documentation/virtualization/vzdiskimagestoragedeviceattachment/init%28diskimage%3Acachingmode%3Asynchronizationmode%3A%29) — Disk caching and synchronization are independent configuration choices.
38. [Linux erofs container images overlayfs read only startup kernel docs](https://docs.kernel.org/filesystems/erofs.html) — Read-only filesystem support could shrink builder bootstrap costs.
39. [Firecracker microVM startup overhead NSDI paper](https://www.usenix.org/system/files/nsdi20-paper-agache.pdf#page=11) — Measure the boot fraction before investing in a faster VM.
40. [Catalyzer serverless startup on demand restore paper](https://ipads.sjtu.edu.cn/_media/publications/duasplos20.pdf#page=5) — Initialization snapshots could include tools but must exclude project state.
41. [REAP serverless snapshot prefetch cold start paper](https://ustiugov.github.io/assets/files/REAP_ASPLOS21.pdf#page=7) — Page prefetch needs representative traces and a separate cold baseline.
42. [SEUSS serverless snapshots cold start paper](https://arxiv.org/abs/1910.01558) — Prepared environments raise isolation and state-reset questions.
43. [Build systems a la carte paper dependency graph parallelism](https://simon.peytonjones.org/build-systems-a-la-carte/) — Focus on the longest dependency chain rather than the sum of stages.
44. [BOLT container build optimization dockerfile parallel stages paper build time](https://mechtaev.com/files/fse22.pdf#page=10) — Reordering build work requires preserving command dependencies.
45. [BuildKit LLB concurrent graph solver docker docs](https://docs.docker.com/build/buildkit) — BuildKit already schedules independent work concurrently.
46. [Parallel gzip compression pigz independent blocks zlib manual](https://www.zlib.net/pigz/pigz.pdf#page=1) — Block-based gzip is a candidate for CPU-heavy exports.
47. [Go klauspost pgzip parallel compression throughput performance benchmark](https://github.com/klauspost/pgzip) — Parallel compression trades CPU for elapsed time.
48. [Cloudflare zstd gzip compression speed blog benchmark](https://blog.cloudflare.com/cache-transcoding/) — Compare size and speed at different compression levels.
49. [containerd image layer decompression unpigz performance blog](https://github.com/containerd/containerd/issues/13559) — Input decompression and output compression require separate measurements.
50. [Linux TCP initial window RFC 6928 latency small transfers](https://www.rfc-editor.org/rfc/rfc6928.html) — Connection startup affects short transfers. Do not infer throughput from a single request.
