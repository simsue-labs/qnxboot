# qnxboot

**Boot-level smoke tests and diagnostics for QNX 8.0 images.**

Build a QNX IFS with `mkifs`, boot it headless in QEMU, and get a structured
pass/fail report instead of a black console. When the boot fails, `qnxboot`
tells you *why* — every diagnostic rule in this repository is a failure
signature measured on a real QNX 8.0 image, with the fix that made it boot.

![qnxboot test output](docs/images/report.png)

```console
$ qnxboot test
# qnxboot report - selfcheck

**PASS**  |  boot `ok`  |  image `build/qnxkit_agent.ifs` (2,424,900 B)  |  wall 1.46 s

| probe | status | measurements |
|---|---|---|
| `boot` | ok | agent=qnxkit_agent, version=1.1.0 |
| `uname` | ok | sysname=QNX, release=8.0.0, machine=x86pc |
| `smp` | ok | online=2, configured=2 |
| `clock` | ok | req_ms=20.0, actual_ms=22.3, clock=CLOCK_MONOTONIC |
| `ipc` | ok | msgs=2000, rtt_us_avg=12.39, rtt_us_max=575.49 |
| `pthread` | ok | threads=2, iterations=50000, count=100000, ms=583.7 |
| `mem` | ok | bytes=8388608, mbps=3737, checksum_ok=1 |
| `ifs` | ok | mount=/proc/boot, artifact=qnxkit_agent |
| `resmgr` | ok | path=/dev/qnxkit, read_bytes=62, self_open=1 |
| `sched` | ok | policy=2, priority=10 |
```

A failed boot looks like this instead:

```console
$ qnxboot test
**FAIL**  |  boot `no-summary`
### [error] A shared library is missing from the IFS
- cause: The image was built dynamically (no -static) and the buildfile does not include
  a library the program needs, typically libgcc_s.so.1 or libc.so.
- fix:   Either link statically (qcc -static in cc_flags) or add the library to the
  buildfile, e.g. lib/libgcc_s.so.1 next to lib/libc.so.
  > ldd:FATAL: Could not load library libgcc_s.so.1
```

## Why

QNX images fail quietly. A wrong CPU model, a missing shared library, a buildfile
entry that `[+optional]` silently dropped, a startup script that calls `echo` in an
image that has no `echo` — all of them produce the same thing on the console:
**nothing**, or a register dump, or one line buried under BIOS output. On a
target board you find out with a serial cable and an afternoon; in CI you find out
when a release is already late.

`qnxboot` makes the boot itself the test:

1. **Guest half** — a small agent (`qnxkit_agent`) that runs as the first thing in
   the image and proves the kernel works: SMP, clocks, Neutrino IPC, pthreads,
   memory, the IFS mount, a resource manager. It prints one machine-readable line
   per probe.
2. **Host half** — a CLI that compiles with `qcc`, packs the image with `mkifs`,
   boots it in QEMU, reads the serial console, asserts the probes, and writes
   JSON / JUnit XML / Markdown.
3. **Diagnosis** — when the boot fails, the host matches the console against a
   catalog of measured failure signatures and prints the cause and the fix.

## Quickstart

Requirements: Linux x86_64, Python 3.9+, QEMU ≥ 6, QNX SDP 8.0 with an activated
licence (the free [QNX Everywhere](https://www.qnx.com/getqnx) non-commercial
licence is enough), and the `target.base` + `target.base.bootfiles` packages.

```bash
git clone https://github.com/simsue-labs/qnxboot.git
cd qnxboot

export QNXBOOT_SDP_ENV=/opt/qnx800/qnxsdp-env.sh   # or pass --sdp-env
./bin/qnxboot env                                  # does the machine have everything?
./bin/qnxboot -p examples/selfcheck test           # build, boot, assert, report
```

`qnxboot env` answers the question that usually costs the first hour:

```console
$ qnxboot env
  SDP          /opt/qnx800
  toolchain    12.2.0
  mkifs        /opt/qnx800/host/linux/x86_64/usr/bin/mkifs
  bootfiles    startup-x86
  license      /home/ci/.qnx/license/licenses ok
  qemu         /usr/bin/qemu-system-x86_64
  qemu share   /usr/share/qemu
```

Create your own project:

```bash
qnxboot new my-image      # scaffold: src/hello.c, buildfile.in, qnxboot.json
cd my-image
qnxboot test
```

## The record protocol

The guest prints one line per probe, and the host parses only these lines — so
your own `printf` debugging never breaks the report:

```
QNXKIT 1 probe=ipc status=ok msgs=2000 rtt_us_avg=12.39 rtt_us_max=575.49 sync=MsgSend
QNXKIT 1 summary status=OK total=10 passed=10 failed=0 skipped=0 elapsed_ms=713.5
```

Adopting it in an existing BSP takes three lines of C:

```c
printf("QNXKIT 1 probe=display status=%s panels=%d\n", ok ? "ok" : "fail", n);
printf("QNXKIT 1 summary status=OK total=1 passed=1 failed=0 skipped=0 elapsed_ms=0\n");
```

`qnxboot run` exits 0 on a passing summary, 1 on a failed boot, 2 on an
environment problem, 3 on a build failure — so a CI job needs no glue.

## What it checks

| probe | QNX API exercised | what a failure means |
|---|---|---|
| `boot` | startup-script execution | the image did not run our program |
| `uname` | `uname()` | wrong kernel or wrong target |
| `smp` | `sysconf(_SC_NPROCESSORS_*)` | SMP startup not used, or vCPU mismatch |
| `clock` | `clock_gettime`, `nanosleep` | timer/clock broken |
| `ipc` | `ChannelCreate`, `ConnectAttach`, `MsgSend/MsgReceive/MsgReply` | Neutrino IPC broken |
| `pthread` | `pthread_create`, mutexes | threading/SMP broken |
| `mem` | `malloc`, page faults | memory map broken |
| `ifs` | `/proc/boot` | the IFS is not mounted as expected |
| `resmgr` | `resmgr_attach`, `dispatch_*`, `open/read` | path manager / resmgr layer broken |
| `sched` | `pthread_getschedparam` | scheduler policy unexpected |

Assertions live in `qnxboot.json`: required probes, allowed skips, and metric
bounds (`"metrics_max": {"ipc.rtt_us_avg": 2000}`).

## What it diagnoses

| signature | rule | what it means |
|---|---|---|
| silence after `Booting from ROM..` | `boot-silent` | `-cpu qemu64` cannot run startup; use `-cpu max` |
| `QNX v1.2d Boot Loader: .` | `ipl-disk` | disk IPL boot hangs under TCG; use the multiboot `-kernel` path |
| `ldd:FATAL: Could not load library …` | `missing-library` | the library is not in the IFS |
| `Unable to start "/proc/boot/app" (2)` | `missing-utility` | the startup script names a file the image does not contain |
| `bootimage: unable to find startup script` | `no-startup-script` | the buildfile has no `[+script]` block |
| `Shutdown[1] S/C/F=…` | `kernel-fault` | procnto faulted during boot (dump included) |
| `You don't have a valid license` | `license` | activation missing in `$HOME/.qnx/license/licenses` |
| `Warning: Host file 'usr/bin/app' missing` | build fails early | `[+optional]` dropped your binary |
| `ACPI table not found` | `acpi` (info) | expected under QEMU multiboot |
| `behaves poorly without PCID` | `pcid-warning` (info) | expected under TCG; not the failure |

Full list, with captured console excerpts: [`docs/DIAGNOSTICS.md`](docs/DIAGNOSTICS.md).

## Commands

```
qnxboot env                 check SDP, licence, bootfiles, QEMU
qnxboot new DIR             scaffold a project from the hello template
qnxboot build               qcc + mkifs, verify the app really got packed
qnxboot run                 boot an existing IFS, print probes and findings
qnxboot test                build + run + assert + report (CI entry point)
qnxboot diagnose LOG        explain a saved serial or build log
qnxboot matrix --smp 1,2,4  boot the same image at several vCPU counts
qnxboot report FILE         render report.json as Markdown
```

Useful flags: `--cpu`, `--smp`, `--timeout`, `--qemu`, `--qemu-share`,
`--log`, `--junit`, `--json-out`, `--sdp-env`, `--only`.

## CI

```yaml
# .gitlab-ci.yml / any runner with the SDP installed
qnx-boot:
  script:
    - ./bin/qnxboot test --junit build/junit.xml --json-out build/report.json
  artifacts:
    when: always
    paths: [build/report.json, build/report.md, build/serial.log, build/junit.xml]
    reports: { junit: build/junit.xml }
```

Example workflows: [`ci/`](ci). The report is stable JSON (`schema:
qnxboot/report/1`) so a dashboard can chart boot time and IPC latency across
commits.

## Repository layout

```
bin/qnxboot                 launcher (no install needed)
qnxbootkit/                 host tool
  env.py                    SDP / QEMU discovery
  build.py                  qcc + mkifs, packed-app verification
  runner.py                 headless QEMU run, serial capture, record parsing
  diagnose.py               failure-signature rules (the knowledge)
  report.py                 JSON / JUnit / Markdown
  project.py                qnxboot.json
examples/selfcheck/         reference image: the 10-probe agent
tests/                      unit tests + real captured logs as fixtures
docs/CODELAB.md             step-by-step tutorial
docs/DIAGNOSTICS.md         every failure signature, with evidence
docs/BUILDFILE.md           annotated QNX 8 multiboot buildfile
docs/ARCHITECTURE.md        design, protocol, extension points
```

## Measured on

- QNX SDP 8.0 (kernel release 8.0.0, 2026/10/30), `x86_64-pc-nto-qnx8.0.0-gcc 12.2.0`
- QEMU 10.0.13, TCG (no KVM), `-cpu max -smp 2 -m 1024`
- Static image 2,424,900 B, agent probes finish in ~0.7 s, whole run ~1.5 s

## Limits, stated honestly

- x86_64 only. The buildfile is generated for `[virtual=x86_64,multiboot]`;
  aarch64 needs a second template (roadmap).
- QEMU only. It complements, and does not replace, booting on real hardware.
- It tests the *platform*, not your application logic. Add probes for your own
  services — that is the point of the record protocol.
- The diagnostic catalog covers failures this project has actually reproduced;
  unknown failures still produce the raw log plus a clear failure, never a
  guessed cause.

## Licence

MIT. QNX is a trademark of BlackBerry Limited. This project is not affiliated
with or endorsed by BlackBerry/QNX.
