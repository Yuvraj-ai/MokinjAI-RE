# Sandbox isolation options for Mokinjay: gVisor, stricter seccomp, lighter alternatives

Read-only investigation. No tracked file was edited and nothing was installed on the host. Tested items are labelled **[TESTED]**, items taken from published sources **[SOURCE]**, my reasoning **[INFERENCE]** and opinion **[OPINION]**.

## 1. Summary answer

1. **Docker's default seccomp profile already blocks most of the "kernel attack surface" syscalls you listed.** [TESTED] On this host (Docker 29.10.1, runc, kernel 7.3.6) the default profile, inside a container with `--cap-drop ALL`, returned EPERM for `io_uring_setup`, `keyctl`, `userfaultfd`, `bpf`, `perf_event_open`, `unshare(CLONE_NEWUSER)` and `clone(CLONE_NEWUSER)`. The `AF_PACKET` socket was blocked too. Only **`ptrace`** and **`AF_NETLINK` sockets** were still allowed. Docker's own docs list `io_uring_*` as blocked ([Docker seccomp docs](https://docs.docker.com/engine/security/seccomp/)). Your owner's "strict seccomp" worry is mostly already addressed by what is in place.
2. **A deny-list added on top of the default profile costs nothing measurable and broke nothing I tried.** [TESTED] Adding denies for `ptrace`, `process_vm_*`, `kcmp`, `pidfd_getfd`, `name_to_handle_at`, `vmsplice`, and restricting `socket()` to AF_UNIX/AF_INET/AF_INET6 produced identical results to the default profile on pandas, openpyxl, python-docx, pypdf, subprocess, threads, asyncio, mmap, memfd_create and ctypes. Timing differences were within noise (section 4.3). **LibreOffice was not tested** (not in the image; installing it would need network and a new image).
3. **gVisor is the only option here that removes the host kernel from the container's syscall path, but it is a host install plus runtime change, and its documented costs fall on file-I/O- and syscall-heavy work.** [SOURCE] CPU-bound code runs natively. Dangerzone runs LibreOffice under gVisor in production, so LibreOffice is known to work there. [TESTED] I did not install or run it (you forbade that), so I have no Mokinjay-specific number.
4. **Everything in your "lighter" list except gVisor, Kata, Firecracker and Sysbox either costs near zero or is a host setting.** Ranked recommendation in section 6. The short version: finish the flags in flight, add a small deny-list seccomp profile, add in-process Landlock + seccomp for the LibreOffice process (Stirling-PDF's approach), keep the host kernel and runc patched, and decide on gVisor as a separate, optional step.
5. **Two things to fix in the flags in flight.** [TESTED] `--ipc none` removes `/dev/shm`, which breaks `multiprocessing.Pool` (`FileNotFoundError`). Docker's default private IPC with a `noexec,nosuid,nodev` tmpfs on `/dev/shm` works. Also, bubblewrap/nsjail inside the container is not an option under the default seccomp (userns creation is denied, shown above) without loosening the profile.

## 2. Current configuration (evidence from the repo)

- `/home/imyuvi/projects/mokinjay project/mokinjay project/backend/app/services/sandbox/docker_backend.py`, `DockerBackend._run_command` (line 196): `docker run -d --rm`, `--memory`, `--memory-swap` (pinned to memory), `--cpus`, `--network`, `--user`, two `--tmpfs` (`/app/work`, `/app/output`, `mode=1777`), `-v ipc:rw`, `-v data:ro`, `--workdir`, optional `--read-only`, command `sleep <max_run>`. There is no `--security-opt` and no `--cap-drop`, so the default seccomp profile and Docker's default capability set apply today.
- `docker/Dockerfile.sandbox`: `python:3.12-slim` + pandas, openpyxl, python-docx, pypdf; kernel at `/app/kernel.py`; the kernel runs via `docker exec` in the same container.
- Host used for tests: Docker 29.10.1, runc 1.x (`Runtimes: io.containerd.runc.v2 runc`), cgroup v2, kernel `7.3.6-3-cachyos`, active LSMs `capability,landlock,lockdown,yama,bpf` (**no AppArmor, no SELinux** on this dev host). `kernel.io_uring_disabled=0`, `kernel.unprivileged_userns_clone=1`. The production host may differ; AppArmor results below must be re-checked there.

## 3. Question 1: gVisor (runsc)

### 3.1 How it works [SOURCE]
- gVisor is an "application kernel" written in Go. The Sentry reimplements the Linux syscall interface in user space; the app's syscalls are intercepted and the host kernel only sees the Sentry's small, filtered syscall set. A separate Gofer process (and, since 2023, "directfs" fd passing) handles host file access ([Performance guide](https://gvisor.dev/docs/architecture_guide/performance/), [Systrap release post](https://gvisor.dev/blog/2023/04/28/systrap-release/), [Directfs post](https://gvisor.dev/blog/2023/06/27/directfs/)).
- Dangerzone's write-up says the Sentry runs with a strict seccomp filter that blocks opening files, sockets and exec, and that gVisor is continuously fuzzed with Syzkaller ([gVisor blog: Dangerzone](https://gvisor.dev/blog/2024/09/23/safe-ride-into-the-dangerzone/)).

### 3.2 Platforms [SOURCE]
- **systrap** (default since mid-2023): works on most machines with no virtualization. Traps syscalls with a seccomp-generated SIGSYS and a shared-memory handoff to the Sentry, then patches `mov; syscall` sequences into a jump on x86_64 ([platforms](https://gvisor.dev/docs/user_guide/platforms/), [Systrap post](https://gvisor.dev/blog/2023/04/28/systrap-release/)).
- **KVM**: lowest syscall cost, needs `/dev/kvm` access; the docs recommend bare metal, and say that inside a VM systrap often beats KVM, and nested virtualization is "not recommended for production" ([platforms](https://gvisor.dev/docs/user_guide/platforms/), [Production guide](https://gvisor.dev/docs/user_guide/production/)).
- **ptrace**: deprecated, expected to be removed.

### 3.3 Published overhead [SOURCE]
| Workload | Published result | Source |
|---|---|---|
| Raw syscall (`getpid`, worst case) | native 62 ns, native+KPTI 236 ns, runsc-KVM 830 ns, runsc-ptrace 6249 ns (Xeon E5-2650 v2, KVM/ptrace platforms; systrap not in this table) | [Ant Group](https://gvisor.dev/blog/2021/12/02/running-gvisor-in-production-at-scale-in-ant/) |
| Same, "syscalls that take several microseconds" | interception cost is small relative to the call | same |
| CPU-bound code (sysbench cpu, TensorFlow training) | no runtime cost, code runs natively | [Performance guide](https://gvisor.dev/docs/architecture_guide/performance/) |
| Memory access | no added cost once mapped | same |
| Disk I/O (fio) | disk becomes the bottleneck; small fixed overhead across the sandbox boundary | same |
| Many small file operations (Apache serving a 100 kB file from the image) | "predictably poor", attributed to VFS serialization | same |
| stat microbenchmark with directfs | more than 2x faster than before directfs | [Directfs post](https://gvisor.dev/blog/2023/06/27/directfs/) |
| Real workloads with directfs on systrap | 12% less run time than before directfs; 17% less Ruby load time | same |
| Production fleet at Ant (KVM-based) | 70% of apps under 1% overhead, 25% under 3% | [Ant Group](https://gvisor.dev/blog/2021/12/02/running-gvisor-in-production-at-scale-in-ant/) |
| Startup | most of the time is Docker's own; docs suggest `runsc do` or direct OCI to avoid it | [Performance guide](https://gvisor.dev/docs/architecture_guide/performance/) |

The Performance guide's figures are charts, so I could not extract a number for "Python/pandas" or "file-I/O-heavy" from text. The academic study ([HotCloud 2019, "The True Cost of Containing"](https://www.usenix.org/conference/hotcloud19/presentation/young)) covers network throughput, Gofer file-open overhead, startup, memory and syscalls, on the old ptrace/Gofer design. I could not read its numbers (PDF not fetchable here) and it predates systrap and directfs, so I do not quote it. The gVisor Production guide says I/O-heavy and network-heavy workloads degrade, while CPU-bound data pipelines see minimal or no overhead ([Production guide](https://gvisor.dev/docs/user_guide/production/)). **No published benchmark for pandas or LibreOffice conversion exists in what I found.** Anyone choosing gVisor should measure Mokinjay's own jobs.

### 3.4 Incompatibilities [SOURCE]
- Syscall table (amd64): `io_uring_setup`/`io_uring_enter` partial, `io_uring_register` unimplemented, `rseq` "not supported on all platforms", `uprobe`, `fspick`, `io_pgetevents` unimplemented ([syscall compatibility](https://gvisor.dev/docs/user_guide/compatibility/linux/amd64/)). Dangerzone says apps using exotic kernel features may not work, "in practice, the majority of applications do not suffer from this" ([gVisor blog: Dangerzone](https://gvisor.dev/blog/2024/09/23/safe-ride-into-the-dangerzone/)).
- **LibreOffice works under gVisor in Dangerzone** (`docs.dangerzone.rocks`: conversion "runs under gVisor", [How Dangerzone works](https://docs.dangerzone.rocks/dev/explanation/how-dangerzone-works/)). The image was "not altered at all" for the gVisor integration.
- Python C extensions run as native x86_64 code in the app (no emulation), so numpy/pandas wheels are not affected by CPU emulation [SOURCE: Performance guide, "CPU performance"]. Specific `/proc` differences were not in the pages I fetched; treat `/proc` and `/sys` content as an incompatibility risk to test. [OPINION]
- Dangerzone issues show operational friction: SELinux enforcing broke nested gVisor (#880); Orbstack/Colima runtimes produced "Unspecified error" (#908/#865); LibreOffice hang handling was a recurring problem (#878). These are Dangerzone's nested-in-Podman setup and do not map one-to-one to a native `--runtime=runsc` install. [SOURCE: GitHub issues, titles only]

### 3.5 Host and Docker requirements [SOURCE]
- Linux 5.6+, x86_64 or ARM64. Install the `runsc` apt package (Docker is auto-configured) or the tarball plus `sudo /usr/local/bin/runsc install` and `systemctl reload docker`; then `docker run --runtime=runsc`. Some releases use a multi-file layout (`gvisor-bin/` next to `runsc`). The binary must be readable by all users ([install](https://gvisor.dev/docs/user_guide/install/)).
- Platform is a `--platform` runtime arg in `/etc/docker/daemon.json`; changing it needs a Docker restart ([platforms](https://gvisor.dev/docs/user_guide/platforms/)).
- Licence: Apache 2.0 ([gVisor blog: Dangerzone](https://gvisor.dev/blog/2024/09/23/safe-ride-into-the-dangerzone/)).
- Not verified here: how Mokinjay's existing flags (`--tmpfs ... size=`, `--read-only`, bind-mounted unix socket at `/app/ipc`, `docker exec` of the kernel, `--memory` accounting) behave under runsc. The unix-socket bind mount between host and Sentry is the item I would test first. [OPINION]

### 3.6 Who uses it [SOURCE]
- **Dangerzone** (Freedom of the Press Foundation) since 0.7.0: gVisor inside a Podman container, for LibreOffice document conversion. The outer container needs the `SYS_CHROOT` capability and a seccomp profile that allows `ptrace` ([gVisor blog](https://gvisor.dev/blog/2024/09/23/safe-ride-into-the-dangerzone/)).
- **Modal** sandboxes: gVisor by default; **E2B**: Firecracker microVMs ([E2B comparison](https://e2b.dev/resources/best-code-execution-sandboxes-for-ai-agents), [Northflank](https://northflank.com/blog/e2b-vs-modal)). Vendor pages; the claims are not independent. **Google Cloud Run / GKE Sandbox** use gVisor (GKE Sandbox is named in the [Directfs post](https://gvisor.dev/blog/2023/06/27/directfs/)). I did not fetch a Cloud Run page; the Cloud Run gVisor claim is from general knowledge. [OPINION]

## 4. Question 2: a stricter seccomp profile

### 4.1 How Stirling-PDF does it [SOURCE]
Pull request [Stirling-Tools/Stirling-PDF#8150](https://github.com/Stirling-Tools/Stirling-PDF/pull/8150) (merged), file `docker/base/lo-sandbox.c`, function `install_seccomp`. It is **not** a full allow-list. It is a small classic-BPF filter installed by a launcher that then execs `soffice`:
- kills the process on a foreign architecture or x32 syscall;
- `socket`/`socketpair`: only `AF_UNIX`, otherwise `EAFNOSUPPORT`;
- `io_uring_setup/enter/register`, `ptrace`, `process_vm_readv/writev`: `EPERM`;
- everything else allowed. It runs **on top of** Docker's own default profile.
It is paired with **Landlock** (read/execute only on the paths LibreOffice opens, "traced across real conversions"; write only to profile/temp dirs; ABI 4+ denies TCP; ABI 6+ scopes abstract sockets and signals), an environment allow-list, a dedicated uid, and a hardening `.xcd` that turns off macros and link updates. The launcher has modes `off|enforce|required`; `required` refuses to start without Landlock ABI 6 (Linux 6.12+). Debian trixie ships Linux 6.12, which matches. [INFERENCE from Debian release data, not fetched]

### 4.2 Generating profiles [SOURCE, not run]
Options are `strace -c -f` on real workloads, the OCI `oci-seccomp-bpf-hook`, and SlimToolkit (docker-slim) profile generation. I did not run them (no installs). All three produce an **allow-list from observed syscalls**, which is the high-maintenance form: every library upgrade or untested document type can call a syscall never observed, and the failure mode is EPERM or a killed process at run time. The deny-list form (below) has the opposite failure mode: it only breaks programs that need a denied call. [OPINION]

### 4.3 What I tested [TESTED]
Profile built from Docker's current `default.json` (moby/profiles main, 18,182 bytes, 62 syscall rules) by a 20-line Python script, then used with `--security-opt seccomp=<file>`:
- **deny.json**: default minus `ptrace, process_vm_readv, process_vm_writev, name_to_handle_at, kcmp, pidfd_getfd, vmsplice, userfaultfd, keyctl, add_key, request_key, io_uring_*, bpf, perf_event_open, unshare, setns, mount, umount2, open_by_handle_at` (most were already denied; the new effective denies are ptrace, process_vm_*, name_to_handle_at, vmsplice, kcmp, pidfd_getfd).
- **deny-sockets.json**: deny.json plus `socket()` allowed only for families 0–2 (UNSPEC, UNIX, INET) and 10 (INET6). Drops AF_NETLINK and the other families Docker allows.

Container flags used for every run: `--network none --read-only --user 65534:65534 --memory 1g --memory-swap 1g --cpus 2 --cap-drop ALL --security-opt no-new-privileges --pids-limit 256 --tmpfs /tmp:size=256m,noexec,nosuid,nodev`, image `mokinjay-sandbox:1` (existing, pandas 3.0.6).

**What the default profile already blocks** (probe by raw syscall with ctypes, default profile, `--cap-drop ALL`):

| Probe | Default profile | deny.json | deny-sockets.json |
|---|---|---|---|
| `io_uring_setup` | EPERM | EPERM | EPERM |
| `userfaultfd` | EPERM | EPERM | EPERM |
| `keyctl` | EPERM | EPERM | EPERM |
| `bpf`, `perf_event_open` | EPERM | EPERM | EPERM |
| `unshare(CLONE_NEWUSER)`, `clone(CLONE_NEWUSER)` | EPERM | EPERM | EPERM |
| `socket(AF_PACKET)` | EPERM | EPERM | EPERM |
| `ptrace(PTRACE_TRACEME)` | **ALLOWED** | EPERM | EPERM |
| `process_vm_readv` | EINVAL (reached the kernel) | EPERM | EPERM |
| `socket(AF_NETLINK)` | **ALLOWED** | **ALLOWED** | EPERM |

With `--security-opt seccomp=unconfined`, the same probes showed `io_uring_setup`, `ptrace` and `unshare(NEWUSER)` ALLOWED, confirming the default profile (not the kernel or capabilities) is what blocks them.

**Compatibility, identical under all three profiles:** pandas (500k-row groupby, sort, CSV round trip), openpyxl write 20k rows + `read_excel`, python-docx write/read, pypdf write/read 50 pages, `socketpair`, `AF_INET` socket creation, `getaddrinfo('localhost')`, `subprocess.run(['sh','-c',...])`, `threading`, `asyncio.run`, `mmap`, `memfd_create`, `ctypes.CDLL(None)`, `multiprocessing` fork Pool (see below). Nothing broke because of the extra denies.

**Overhead.** Three repetitions each, `--ipc private`, whole workload (about 2 s):

| Profile | total_s (3 runs) | `getppid` x1M (s) | open/read/close x100k (s) |
|---|---|---|---|
| seccomp unconfined | 1.98, 2.01, 1.96 | 0.104, 0.107, 0.109 | 0.119, 0.119, 0.120 |
| Docker default | 1.97, 2.01, 2.01 | 0.111, 0.110, 0.110 | 0.123, 0.122, 0.121 |
| deny-sockets | 1.96, 2.00, 1.96 | 0.110, 0.112, 0.108 | 0.124, 0.122, 0.120 |

Docker's default seccomp costs about 5 to 6% on a bare `getppid` loop (about 0.006 s per million calls, roughly 6 ns each) and about 2 to 3% on open/read/close; the custom deny-list is indistinguishable from the default. On the whole workload, differences are inside run-to-run noise (about 3%). **The gap between "default" and "deny-list" is not measurable; the gap between "unconfined" and "default" is already small.**

**One real breakage found, unrelated to the profile:** `--ipc none` made `multiprocessing.Pool` fail with `FileNotFoundError` (no `/dev/shm`, Python needs POSIX semaphores). With Docker's default private IPC it passed, and it also passed with `--tmpfs /dev/shm:size=64m,noexec,nosuid,nodev`. Agent-written code using `multiprocessing` or `concurrent.futures.ProcessPoolExecutor` would break under `--ipc none`. LibreOffice does not need SysV/POSIX shm across processes in headless mode as far as I know, but that is untested. [OPINION]

### 4.4 Maintenance cost and failure modes [OPINION, informed by 4.1–4.3]
- A deny-list derived from Docker's `default.json` must be regenerated when Docker updates its default (Docker's docs show it changed: AF_ALG and AF_VSOCK denied for CVE-2026-31431, [Docker docs](https://docs.docker.com/engine/security/seccomp/)). If you pin a snapshot of `default.json`, you stop receiving those fixes. The in-process Stirling style (a filter added by a launcher on top of Docker's) avoids this, because Docker's default keeps updating underneath.
- The profile applies per container, so it also affects the Python kernel. An in-process filter only affects the process it is installed in (LibreOffice), which narrows the blast radius.

## 5. Question 3: lighter alternatives

Terms: "blocks" is kernel-escape protection gained. "Speed" is measured where I could and sourced otherwise. Licence is for the tool itself.

| Option | What it blocks | Speed cost | What can break | Host / deployment needs | Licence |
|---|---|---|---|---|---|
| **A. Docker default seccomp (in place)** | `io_uring`, `keyctl`, `bpf`, `perf_event_open`, `userfaultfd`, userns creation, `mount`, `AF_ALG`, `AF_VSOCK`, kernel-module calls, about 60 syscalls ([Docker docs](https://docs.docker.com/engine/security/seccomp/)). | [TESTED] 5–6% on a pure-syscall loop, 2–3% on open/read/close, not visible on the workload. | Almost nothing. | None. | Apache 2.0 (Moby) |
| **B. Deny-list on top of default** (ptrace, process_vm_*, kcmp, pidfd_getfd, name_to_handle_at, vmsplice, socket families) | Closes the two real gaps left by A: `ptrace` and `AF_NETLINK` sockets, plus a few rarely-used syscalls. | [TESTED] None measurable. | [TESTED] Nothing in Python/pandas/openpyxl/docx/pypdf. Debuggers (`gdb`, `strace`) inside the sandbox. LibreOffice [NOT TESTED]: it uses unix sockets and pipes; `getifaddrs`-style netlink use is the one thing to check. | One JSON file passed with `--security-opt seccomp=`. Regenerate when Docker's default changes. | n/a |
| **C. `--cap-drop ALL`, `no-new-privileges`, non-root, read-only root, `--pids-limit`, ulimits (in flight)** | Removes the capability-gated parts of the default profile, so `CAP_SYS_ADMIN`-gated syscalls stay off; limits fork bombs. Red Hat lists non-root plus `noNewPrivileges` as a mitigation for the Nov 2025 runc bugs ([Red Hat CVE-2025-31133](https://access.redhat.com/security/cve/cve-2025-31133)). | [TESTED] none visible. | `--ipc none` breaks `multiprocessing` [TESTED]. | None. | n/a |
| **D. AppArmor / SELinux** (Docker's default AppArmor profile; SELinux `container_t`) | Blocks writes to masked `/proc`/`/sys` paths and denies AF_ALG/AF_VSOCK via `socket(2)` and `socketcall(2)` ([Docker docs](https://docs.docker.com/engine/security/seccomp/)). | Negligible [SOURCE: general, not benchmarked here]. | Nested gVisor under enforcing SELinux broke in Dangerzone (#880). | **This dev host has neither LSM active** [TESTED: `/sys/kernel/security/lsm`]. The production OS decides: Debian/Ubuntu ship AppArmor, RHEL/Fedora ship SELinux. Check there. | n/a |
| **E. Landlock, in-process** (the launcher applies it before `exec soffice`) | Restricts the process's own file access. A compromised LibreOffice cannot read `/etc`, other documents, the Docker socket, or `/proc/<other>` paths outside the allow-list. Stirling-PDF ships it for LibreOffice. | [TESTED] none observable. | [TESTED] Python under Landlock still imports pandas; the path allow-list has to be right for LibreOffice (Stirling "traced across real conversions"). A wrong list shows as permission errors. | Kernel 5.13+ (ABI 1); [TESTED] works inside a container with `--cap-drop ALL`, `no-new-privileges`, default seccomp (kernel ABI 11 here). Stirling's `required` mode wants ABI 6 (kernel 6.12+). No root, no daemon change. | Landlock is in the kernel (GPL-2.0 kernel code, user API is free to use) |
| **F. In-process seccomp deny-list in a launcher** (Stirling style) | Same as B but only for LibreOffice, and killing foreign-arch syscalls. | None. | Only the launcher's own list. | A small C or Python launcher (about 500 lines in Stirling's `lo-sandbox.c`, including Landlock). | Stirling-PDF is MIT for core code [not verified here]; write your own, do not copy |
| **G. userns-remap (Docker daemon)** | Container "root" becomes an unprivileged high UID on the host; makes the runc `/proc` write bugs unexploitable for non-root ([Docker docs](https://docs.docker.com/engine/security/userns-remap/), [Red Hat](https://access.redhat.com/security/cve/cve-2025-31133)). | Small (UID translation; not benchmarked here). | Host volumes need re-owned files (your `/app/ipc` and `/app/data` bind mounts), `--privileged` and host networking are incompatible; enabling hides existing images and containers under a new `/var/lib/docker/<uid>.<gid>/`; docs advise a fresh Docker install. | Daemon-wide `daemon.json` change plus `/etc/subuid`/`subgid`; a Docker restart; image rebuild or reload. | Apache 2.0 |
| **H. Rootless Docker / Podman** | No root daemon at all, so a runc or kernel escape lands as an unprivileged host user ([Docker docs](https://docs.docker.com/engine/security/userns-remap/) note linking to rootless mode). | Some overhead on file I/O and networking [SOURCE: general knowledge, not benchmarked here]. | Resource limits need cgroup v2 delegation; bind-mount ownership; your sweeper and `docker exec` flow would run against a per-user daemon. | A separate daemon install and per-user setup. Larger deployment change than G. | Apache 2.0 |
| **I. bubblewrap / nsjail / minijail around LibreOffice, inside the container** | Fresh namespaces, mount view, seccomp for the one process. | Small. | [TESTED] `unshare`/`clone(NEWUSER)` are denied by Docker's default profile, so these tools cannot create the user namespace without loosening seccomp (and usually AppArmor). That weakens the outer container for a gain E+F already give. | Needs a profile loosening on the container. | bubblewrap LGPL-2.0; nsjail Apache 2.0; minijail BSD (from general knowledge, not fetched) |
| **J. Host hardening: patched kernel, patched runc/Docker, `kernel.io_uring_disabled=2`, unprivileged userns off** | Closes the kernel bug classes themselves. `io_uring_disabled` is available since Linux 6.6 ([Phoronix](https://www.phoronix.com/news/Linux-6.6-sysctl-IO_uring)); Google reported 60% of kCTF VRP submissions exploited io_uring and disabled it on ChromeOS, Android and its servers ([Google Security Blog via search, summary](https://security.googleblog.com/search?hl=es_MX&max-results=10&updated-max=2023-06-16T13:10:00-04:00)). | None. | `io_uring_disabled=2` breaks software on the same host that uses io_uring (databases such as MariaDB fall back to libaio, per a Server Fault report). Disabling unprivileged userns breaks rootless Podman/Docker and Chrome sandboxes on the host. | sysctl and package updates. Host is yours. | n/a |
| **K. gVisor (runsc)** | The container no longer calls the host kernel; Sentry reimplements about the whole syscall surface in memory-safe Go. Stops kernel-bug classes the seccomp deny-list cannot (bugs in allowed syscalls such as `splice`, `socket`/netlink, `mmap`, `futex`, filesystem code). | See 3.3; CPU-bound near zero, file-I/O-heavy and syscall-heavy visibly slower; **no Mokinjay numbers** (not installed). | Partially implemented syscalls and `/proc`; nested-runtime and LSM interactions (Dangerzone issues). | Install runsc, change Docker runtime config, restart/reload Docker; test the unix-socket bind mount and `docker exec` flow. | Apache 2.0 |
| **L. Kata Containers / Firecracker / Sysbox** (contrast only) | Kata and Firecracker run a guest kernel in a hardware-virtualized microVM, so a guest kernel bug does not reach the host kernel ([Fly.io comparison](https://fly.io/learn/firecracker-vs-gvisor/)). Sysbox improves isolation with user namespaces and procfs/sysfs emulation but still shares the host kernel (general knowledge, not fetched). | Boot and memory per VM; syscall path is near native inside the guest. Not measured here. | Needs `/dev/kvm` (Kata, Firecracker). Sysbox needs host kernel features and a patched runtime. | Largest changes: VM runtime, kernel images, nested-virt limits if the host is itself a VM. | Kata Apache 2.0; Firecracker Apache 2.0; Sysbox Apache 2.0 |

### 5.1 Which recent escapes each option would or would not have stopped
Mapping from the CVE's mechanism to the option; the "would stop" is an inference from the mechanism unless a source says so. None of this was exploit-tested.

| CVE (class) | Mechanism [SOURCE] | Stopped by | Not stopped by |
|---|---|---|---|
| **CVE-2024-21626** (runc, Jan 2024) | runc ≤1.1.11 leaks an fd so a container process gets a working directory in the host filesystem ([GHSA-xr7r-f8xq-vfvv](https://github.com/advisories/GHSA-xr7r-f8xq-vfvv)). Fixed in runc 1.1.12. | **Patching runc.** gVisor (does not use runc's container setup path for the sandboxed process; inference). | Seccomp deny-list, Landlock, AppArmor. Those restrict syscalls and files after start; this bug is in how runc sets up the container. |
| **CVE-2025-31133 / 52565 / 52881** (runc, Nov 2025) | Symlink and mount races let a container bypass runc's `/proc` write restrictions ([Red Hat](https://access.redhat.com/security/cve/cve-2025-31133)). | Per Red Hat: user namespaces with an unmapped host root; non-root in the container plus `noNewPrivileges`; the default AppArmor profile, **except** that CVE-2025-52881 bypasses LSM labels. Patching runc. | Seccomp deny-lists (not a syscall problem). Your in-flight flags `--user` non-root and `no-new-privileges` already match Red Hat's second mitigation. |
| **CVE-2022-0185** (kernel fsconfig heap overflow) | Needs `CAP_SYS_ADMIN` in a user namespace; exploit enters one with `unshare` ([CrowdStrike](https://www.crowdstrike.com/en-us/blog/cve-2022-0185-kubernetes-container-escape-using-linux-kernel-exploit/), [Aqua](https://www.aquasec.com/blog/cve-2022-0185-linux-kernel-container-escape-in-kubernetes/)). | **Docker default seccomp** (denies `unshare` and `clone(CLONE_NEWUSER)`; [TESTED] both EPERM). Cap-drop ALL. gVisor. | Nothing in your stack is relevant if seccomp stays on; `--security-opt seccomp=unconfined` would re-open it. |
| **CVE-2022-0492** (cgroup v1 `release_agent`) | Missing capability check in cgroup v1 `release_agent` writes ([Unit 42](https://unit42.paloaltonetworks.com/cve-2022-0492-cgroups/)). | Default seccomp and AppArmor block the exploit path (HackerNoon summary); cgroup v2 host (this host is cgroup v2). | n/a here. |
| **io_uring bug class** (many CVEs) | 60% of Google kCTF VRP submissions in 2022 exploited io_uring ([Google Security Blog](https://security.googleblog.com/search?hl=es_MX&max-results=10&updated-max=2023-06-16T13:10:00-04:00)). | **Docker default seccomp** [TESTED: EPERM]. `kernel.io_uring_disabled=2` on the host. gVisor (partial implementation). In-process seccomp deny. | n/a if default seccomp stays. A bug in an allowed syscall of the same class (a different subsystem) would not be covered. |
| **Dirty Pipe, CVE-2022-0847** (kernel 5.8–5.16.10) | Pipe-buffer flag bug via `splice` lets any process overwrite page-cache data of read-only files, including shared image layers ([Aqua](https://www.aquasec.com/blog/cve-2022-0847-dirty-pipe-linux-vulnerability/), [Palo Alto](https://www.paloaltonetworks.com/blog/cloud-security/dirty-pipe-linux-vulnerability/)). | **Patching the kernel.** gVisor (own pipes; inference). | Docker default seccomp: [TESTED] `splice` and `tee` are unconditionally allowed (also `vmsplice` before my deny). Landlock, AppArmor, cap-drop. A seccomp deny of `splice` would stop it but is untested for LibreOffice. |
| **CVE-2024-1086** (nf_tables use-after-free) | Needs user namespaces and netfilter access ([Red Hat](https://access.redhat.com/security/cve/CVE-2024-1086)). | Default seccomp (no userns creation) [TESTED]; AF_NETLINK denial (deny-sockets) is a second barrier [INFERENCE]; unprivileged userns off on the host. gVisor. | Unneeded if `unshare`/userns stay blocked and the kernel is patched. |

## 6. Recommendation (opinion, ranked by protection per unit of cost and risk)

1. **Keep Docker's default seccomp on and finish the in-flight flags.** It is the biggest part of the protection already in hand, with a measured cost of a few percent on pure syscall loops and nothing on real work. Add the flags: `--cap-drop ALL`, `--security-opt no-new-privileges`, `--pids-limit`, ulimits, tmpfs `noexec,nosuid,nodev`. **Change `--ipc none` to Docker's default private IPC plus a size-limited `noexec,nosuid,nodev` tmpfs on `/dev/shm`**, because `--ipc none` breaks `multiprocessing` (tested).
2. **Patch discipline on the host: kernel, Docker, runc.** The recent runc escapes (CVE-2024-21626, CVE-2025-31133/52565/52881) and Dirty Pipe were fixed by updates, not by seccomp or Landlock. This costs nothing at run time. Also set `kernel.io_uring_disabled=2` if nothing else on the production host uses io_uring (Docker already blocks it for the containers).
3. **A small deny-list profile (option B) or, better, an in-process filter (option F) for the LibreOffice process only.** Deny `ptrace`, `process_vm_*`, and restrict sockets to AF_UNIX (Stirling's choice). Measured cost zero. It closes the two gaps in Docker's default that I found by test (`ptrace`, `AF_NETLINK`). Prefer the in-process form: it keeps tracking Docker's updates to the default profile and does not affect the Python kernel.
4. **Landlock for the LibreOffice launcher (option E).** It limits what a compromised LibreOffice can read or write if a document exploit lands. Works unprivileged inside the container (tested). The cost is the effort of tracing LibreOffice's paths, which Stirling-PDF did; budget a day or two plus a regression test with Writer, Calc and Impress documents. Add a "required/enforce/off" switch as Stirling does, so a kernel without Landlock degrades with a log line, not an outage.
5. **Run LibreOffice as a separate uid and with macros and active content disabled** (Stirling's hardening `.xcd`). This reduces the chance of the first exploit step; it is not kernel protection, but it is the cheapest layer.
6. **Defer gVisor.** It is the only option that addresses "a kernel bug in an allowed syscall", but it needs a host install, a Docker runtime change, and a test pass for the unix-socket bind mount, `docker exec`, tmpfs and memory accounting. Its documented cost is on file-I/O- and syscall-heavy code, and nobody has published numbers for pandas or LibreOffice. If the owner wants it, run a one-hour benchmark on a staging host with Mokinjay's real jobs before deciding.
7. **userns-remap or rootless** is worth it if you can adopt it at host setup time, not on an existing Docker install; it neutralises the runc `/proc` bug family for container root, but you already run non-root with no-new-privileges, which Red Hat lists as an equivalent mitigation for that family.
8. **Skip Kata, Firecracker and Sysbox** unless the threat model grows to hostile multi-tenant code at scale. Skip bubblewrap/nsjail inside the container (needs seccomp loosening).

## 7. Tested versus taken from sources

**Tested here (host kernel 7.3.6, Docker 29.10.1, image `mokinjay-sandbox:1`):**
- Which of 20 listed syscalls Docker's default profile allows (read from the current `default.json` in moby/profiles, plus raw-syscall probes inside a container).
- The deny-list and deny-sockets profiles on pandas, openpyxl, python-docx, pypdf, subprocess, threads, asyncio, mmap, memfd_create, ctypes, unix/inet sockets, `getaddrinfo`, `multiprocessing` fork Pool.
- Overhead: 3 reps of default vs custom vs unconfined; `getppid` x1M, open/read/close x100k, and a 2 s mixed workload. Machine was not idle-isolated, so treat differences under about 3% as noise.
- `--ipc none` breaks `multiprocessing` and `/dev/shm` tmpfs fixes it.
- Landlock works (ABI 11) inside a container with `--cap-drop ALL --security-opt no-new-privileges`, default seccomp, non-root; a ruleset restricting reads to `/usr`, `/lib` and `/tmp` denied `/etc/passwd` and still allowed `import pandas`.
- Unprivileged `unshare`/`clone(NEWUSER)` is denied by default seccomp, so bubblewrap/nsjail cannot run there unchanged.
- The dev host has no AppArmor or SELinux active.

**Not tested (taken from sources or inference):** anything about gVisor on this repo; LibreOffice under any profile; speed of rootless/userns-remap/AppArmor; Kata, Firecracker, Sysbox; whether any CVE exploit actually fails under an option (mapped from mechanism only); `strace`, `oci-seccomp-bpf-hook`, SlimToolkit (not run). The HotCloud 2019 paper's numbers were not readable here and are not used.

## 8. Open choices for the owner
1. Is the production host's LSM AppArmor, SELinux or none? (decides whether option D is available.)
2. Can the production host kernel be at 6.12+ (Debian trixie default) so Landlock ABI 6 is available, and is `io_uring_disabled=2` acceptable for other software on that host?
3. Seccomp: global deny-list profile for every sandbox container (B) or only for the LibreOffice process (F)? I recommend F; B is simpler to ship.
4. Is `multiprocessing` / `ProcessPoolExecutor` in agent code a feature to keep? If yes, drop `--ipc none` for a private IPC plus shm tmpfs.
5. Do you want gVisor evaluated on staging with real jobs (approval needed for a host install), or deferred?
6. Is adopting userns-remap/rootless realistic for the production Docker host?

## 9. Cleanup record
- Containers created: only `docker run --rm` containers named `sbx-research-*` (all exited and auto-removed). `docker ps -a --filter name=sbx-research` returned none.
- Images created or pulled: **none**. All runs used the existing `mokinjay-sandbox:1`.
- Scratch files: `/tmp/seccomp-research/` (moby `default.json`, `deny.json`, `deny-sockets.json`, test scripts, outputs, a copy of Stirling's `lo-sandbox.c`). Removed at the end of the investigation.
- Tracked files in the repo: not modified. Only this report was written.

### Appendix: profile builder (for reproduction)
Load `default.json` from [moby/profiles](https://github.com/moby/profiles/blob/main/seccomp/default.json). For each rule in `syscalls`, remove names in the deny set: `ptrace, process_vm_readv, process_vm_writev, name_to_handle_at, kcmp, pidfd_getfd, vmsplice, userfaultfd, keyctl, add_key, request_key, io_uring_setup, io_uring_enter, io_uring_register, bpf, perf_event_open, unshare, setns, mount, umount2, open_by_handle_at`, then drop empty rules. For the sockets variant, keep only the `socket` rules for address families 0 to 2 (the `< 3` rule) and 10, and drop the per-family rules for all other families (including 16, AF_NETLINK). Pass with `--security-opt seccomp=/path/profile.json`.
