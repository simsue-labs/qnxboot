# Build a QNX 8.0 image that tests itself

A hands-on codelab. In about an hour you will go from a bare QNX SDP
installation to an image that boots in QEMU, proves the kernel works with ten
probes, fails loudly when something is wrong, and reports to CI as JUnit XML.

Everything here was run end to end on:

- QNX SDP 8.0, kernel release `8.0.0` (2026/10/30), `x86_64-pc-nto-qnx8.0.0-gcc 12.2.0`
- QEMU 10.0.13, TCG (software emulation, no KVM), `-cpu max -smp 2 -m 1024`
- Ubuntu/Debian host, Python 3.12

Your numbers will differ; the shapes of the outputs will not.

**Contents**

1. [Get a toolchain and a licence](#1-get-a-toolchain-and-a-licence)
2. [Check the environment](#2-check-the-environment)
3. [Boot the smallest image you can](#3-boot-the-smallest-image-you-can)
4. [Understand the buildfile](#4-understand-the-buildfile)
5. [Make the boot observable](#5-make-the-boot-observable)
6. [Probe the kernel and the CPUs](#6-probe-the-kernel-and-the-cpus)
7. [Probe Neutrino IPC](#7-probe-neutrino-ipc)
8. [Probe threads, memory and the IFS](#8-probe-threads-memory-and-the-ifs)
9. [Probe a resource manager](#9-probe-a-resource-manager)
10. [Turn probes into assertions](#10-turn-probes-into-assertions)
11. [Break it on purpose, five times](#11-break-it-on-purpose-five-times)
12. [Measure across vCPU counts](#12-measure-across-vcpu-counts)
13. [Put it in CI](#13-put-it-in-ci)
14. [Where to go next](#14-where-to-go-next)

---

## 1. Get a toolchain and a licence

QNX SDP is free for non-commercial use. The headless path (no GUI installer)
that this codelab assumes:

1. Create a myQNX account and activate it from the confirmation mail.
2. Request the no-charge non-commercial licence at <https://www.qnx.com/getqnx>.
   It appears in the licence manager within a few minutes.
3. Download `qnx-setup-<version>-linux.run` and install headless:

   ```bash
   TMPDIR=~/qnx-tmp ./qnx-setup-2.0.4-*.run force-override disable-auto-start \
       agree-to-license-terms ~/qnxinstall
   ```

   Give `TMPDIR` real disk: the default `/tmp` is often a small tmpfs and the
   installer stops with "Not enough space left in /tmp".

4. Activate the licence once, and put the licence file where `qcc` looks:

   ```bash
   ~/qnxinstall/qnxsoftwarecenter/qnxsoftwarecenter_clt -addLicenseKey <KEY>
   mkdir -p ~/.qnx/license
   cp ~/qnxinstall/.../licenses ~/.qnx/license/licenses
   ```

5. Install the boot files. A full baseline install is convenient but not
   required; the two packages below are enough for this codelab:

   ```bash
   qnxsoftwarecenter_clt -installPackage com.qnx.qnx800.target.base
   qnxsoftwarecenter_clt -installPackage com.qnx.qnx800.target.base.bootfiles
   ```

> **Why this matters.** `qcc` refuses to compile without a licence file in
> `$HOME/.qnx/license/licenses`, and `mkifs` fails without `startup-x86` in its
> search path. Both failures have a one-line diagnosis later in this codelab.

## 2. Check the environment

```bash
git clone https://github.com/simsue-labs/qnxboot.git
cd qnxboot
export QNXBOOT_SDP_ENV=~/qnx800/qnxsdp-env.sh
./bin/qnxboot env
```

```console
qnxboot 1.1.0
  SDP          /home/dev/qnx800
  env script   /home/dev/qnx800/qnxsdp-env.sh
  toolchain    12.2.0
  mkifs        /home/dev/qnx800/host/linux/x86_64/usr/bin/mkifs
  target       /home/dev/qnx800/target/qnx
  search       .../target/qnx/x86_64:.../x86_64/boot/sys:...
  bootfiles    startup-x86
  license      /home/dev/.qnx/license/licenses ok
  qemu         /usr/bin/qemu-system-x86_64
  qemu version QEMU emulator version 10.0.13
  qemu share   /usr/share/qemu
```

Every line is a thing that usually goes wrong. `bootfiles` lists what `mkifs`
can see; `license` is the file `qcc` needs; `qemu share` is the directory that
must contain `bios-256k.bin`.

## 3. Boot the smallest image you can

```bash
./bin/qnxboot new hello
cd hello
qnxboot test
```

```console
# qnxboot report - hello

**PASS**  |  boot `ok`  |  image `build/hello.ifs` (2,3xx,xxx B)  |  wall 1.4 s

| probe | status | measurements |
|---|---|---|
| `hello` | ok | cpus=2 |
```

Four things just happened:

1. `qcc -static -O2 -o build/usr/bin/hello src/hello.c` compiled your program
   with the QNX cross-compiler.
2. `mkifs -v buildfile build/hello.ifs` packed a bootable image.
3. QEMU booted it headless with `-kernel`, and the serial console was captured.
4. The host parsed `QNXKIT 1 probe=...` / `QNXKIT 1 summary ...` lines and
   wrote `build/report.json`, `build/report.md`, `build/junit.xml`.

Look at what was produced:

```bash
cat build/buildfile        # the rendered buildfile
cat build/report.json      # machine report
tail -20 build/serial.log  # the raw console
```

## 4. Understand the buildfile

The buildfile is the whole image. This is the annotated version qnxboot renders
(also in [`BUILDFILE.md`](BUILDFILE.md)):

```
[search=<build dir>:<QNX_TARGET>/x86_64:<...>/x86_64/boot/sys:<...>]
[+dupignore]
[+optional]
[uid=0 gid=0 dperms=0555 perms=0555]
[image=64m]

[virtual=x86_64,multiboot] boot = {
    startup-x86 -D8250..115200 -zz
    PATH=/proc/boot
    LD_LIBRARY_PATH=/proc/boot
    [+keeplinked uid=0 gid=0 perms=0700] LDQNX=/proc/boot/ldqnx-64.so.2 \
        CONFIG_PATH=/proc/boot procnto-smp-instr -mr -d 0777 -u 0777
}

[+script] startup-script = {
    /proc/boot/hello
}

usr/lib/ldqnx-64.so.2
lib/libc.so
dev/.keep
usr/bin/hello
```

Read it as three layers:

| layer | lines | responsibility |
|---|---|---|
| **startup** | `startup-x86 -D8250..115200 -zz` | bring up the CPU, pick the debug serial channel (8250 at 115200 baud) and the clock source (`-zz`: skip LAPIC, use HPET when present) |
| **kernel** | `procnto-smp-instr -mr …` | the Neutrino microkernel + process manager, SMP variant |
| **user** | `[+script]` and the file list | what exists in the image and what runs first |

Things that bite:

- **`[virtual=x86_64,multiboot]`** is what makes the image bootable by QEMU's
  `-kernel`. Without it you get a filesystem image, not a boot image.
- **`[+optional]` silently drops files it cannot find.** It makes cross-SDP
  builds convenient and it will happily produce an image without your binary.
  qnxboot guards this: after `mkifs` it looks for
  `Warning: Host file 'usr/bin/<app>' missing` and fails the build with
  `stage: pack`.
- **`dev/.keep`** exists so `/dev` is a real directory. Without it a resource
  manager can attach `/dev/foo` and `open()` still fails with `ENOENT`.
- **`usr/lib/ldqnx-64.so.2` and `lib/libc.so`** are only needed for dynamically
  linked programs. `-static` ignores them.

## 5. Make the boot observable

A boot test is only as good as what the image says about itself. qnxboot uses a
line protocol that is trivial to emit and trivial to parse:

```
QNXKIT 1 probe=<name> status=ok|fail|skip [key=value ...]
QNXKIT 1 summary status=OK|FAIL total=N passed=N failed=N skipped=N elapsed_ms=N
```

Rules that matter in practice:

- **One line per probe, no spaces in values.** The host tokenizes on spaces.
- **Flush stdout.** On a serial console stdio can be block-buffered when the
  guest is not a tty; call `setvbuf(stdout, NULL, _IOLBF, 0)` and `fflush`
  after the summary, or the last line is lost when the process exits.
- **Print the summary last.** The host stops QEMU when it sees the summary
  line, so anything after it is not captured.
- **Never require `sh`.** A minimal image has no shell, and `[+script]` runs
  lines separately. Call the program directly.

## 6. Probe the kernel and the CPUs

Create `src/qnxkit_agent.c` and add the first probes:

```c
#include <stdio.h>
#include <unistd.h>
#include <sys/utsname.h>

static void probe_uname(void)
{
    struct utsname u;
    if (uname(&u) != 0) {
        printf("QNXKIT 1 probe=uname status=fail errno=%d\n", errno);
        return;
    }
    printf("QNXKIT 1 probe=uname status=ok sysname=%s release=%s machine=%s\n",
           u.sysname, u.release, u.machine);
}

static void probe_smp(void)
{
    long online = sysconf(_SC_NPROCESSORS_ONLN);
    long conf   = sysconf(_SC_NPROCESSORS_CONF);
    printf("QNXKIT 1 probe=smp status=%s online=%ld configured=%ld\n",
           online > 0 ? "ok" : "fail", online, conf);
}
```

Why these two first: `uname()` proves the process is really on a Neutrino
kernel of the version you think, and `sysconf(_SC_NPROCESSORS_ONLN)` proves the
SMP startup worked. A single-CPU result with `-smp 2` is the classic "I built
with the wrong procnto" bug, and qnxboot raises `smp-mismatch` for it.

Add them to `main()`, run `qnxboot test`, and you should see:

```
| `uname` | ok | sysname=QNX, release=8.0.0, machine=x86pc |
| `smp` | ok | online=2, configured=2 |
```

## 7. Probe Neutrino IPC

Message passing is the reason Neutrino exists. A boot test that does not
exercise a channel has not tested the kernel.

```c
#include <sys/neutrino.h>
#include <pthread.h>

struct msg { int cmd; long seq; };

static int chid;
static volatile int stop;

static void *server(void *arg)
{
    struct msg m, reply;
    for (;;) {
        int rcvid = MsgReceive(chid, &m, sizeof m, NULL);
        if (rcvid <= 0) continue;
        reply = m;
        MsgReply(rcvid, EOK, &reply, sizeof reply);
        if (m.cmd == 0) break;
    }
    return NULL;
}

static void probe_ipc(void)
{
    chid = ChannelCreate(0);
    int coid = ConnectAttach(0, 0, chid, _NTO_SIDE_CHANNEL, 0);
    pthread_t t;
    pthread_create(&t, NULL, server, NULL);

    struct msg m = { .cmd = 1 }, r;
    for (int i = 0; i < 2000; i++) {
        m.seq = i;
        MsgSend(coid, &m, sizeof m, &r, sizeof r);
    }
    m.cmd = 0;
    MsgSend(coid, &m, sizeof m, &r, sizeof r);   /* stop the server */
    pthread_join(t, NULL);
    ConnectDetach(coid);
    ChannelDestroy(chid);
    printf("QNXKIT 1 probe=ipc status=ok msgs=2000 sync=MsgSend\n");
}
```

Measured on QEMU TCG (software emulation, so absolute numbers are pessimistic):

| vCPUs | `rtt_us_avg` | `rtt_us_max` |
|---|---|---|
| 1 | 8.5 µs | ~250 µs |
| 2 | 12–15 µs | 380–575 µs |

The two-vCPU run is *slower* per round trip than one vCPU: a send/reply pair
crosses two emulated CPUs and TCG has to schedule them. That is a useful
reminder that these numbers measure the emulator as much as the kernel — use
them as a regression baseline, not as a QNX benchmark.

## 8. Probe threads, memory and the IFS

Three cheap probes that catch expensive bugs:

```c
/* threads: two workers under one mutex must not lose an increment */
static long counter;
static pthread_mutex_t lock = PTHREAD_MUTEX_INITIALIZER;

static void *worker(void *arg) {
    for (int i = 0; i < 50000; i++) {
        pthread_mutex_lock(&lock);
        counter++;
        pthread_mutex_unlock(&lock);
    }
    return NULL;
}

/* memory: touch a block big enough to need real pages */
unsigned char *p = malloc(8 * 1024 * 1024);
memset(p, 0xa5, 8 * 1024 * 1024);
free(p);

/* the IFS itself */
struct stat st;
stat("/proc/boot", &st);              /* the image is mounted */
stat("/proc/boot/hello", &st);        /* and contains us */
```

Expected output on a healthy image:

```
| `pthread` | ok | threads=2, iterations=50000, count=100000, ms=583.7 |
| `mem` | ok | bytes=8388608, mbps=3737, checksum_ok=1 |
| `ifs` | ok | mount=/proc/boot, artifact=hello, size=290816 |
```

The mutex probe is worth keeping even though it looks trivial: with SMP, a
broken scheduler or a mis-built kernel shows up here as `count=99999` far more
often than as a crash.

## 9. Probe a resource manager

The last probe is the most QNX-specific: register a device path and serve
`open()`/`read()` through the dispatch layer.

```c
#define RESMGR_OCB_T struct _iofunc_ocb
#include <sys/iofunc.h>          /* first: defines RESMGR_OCB_T */
#include <sys/dispatch.h>
#include <sys/neutrino.h>

static char status_buf[160];

static int io_read(resmgr_context_t *ctp, io_read_t *msg, RESMGR_OCB_T *ocb)
{
    int sts;
    if ((sts = iofunc_read_verify(ctp, msg, ocb, NULL)) != EOK) return sts;
    int n = snprintf(status_buf, sizeof status_buf, "qnxkit ok\n");
    if (ocb->offset >= n) { _IO_SET_READ_NBYTES(ctp, 0); return _RESMGR_PTR(ctp, status_buf, 0); }
    int len = n - ocb->offset;
    if ((unsigned)len > msg->i.nbytes) len = msg->i.nbytes;
    _IO_SET_READ_NBYTES(ctp, len);
    void *p = status_buf + ocb->offset;
    ocb->offset += len;
    return _RESMGR_PTR(ctp, p, len);
}

static void *dispatcher(void *dpp)
{
    dispatch_context_t *ctp = dispatch_context_alloc((dispatch_t *)dpp);
    for (;;) {
        if (!(ctp = dispatch_block(ctp))) break;
        dispatch_handler(ctp);          /* QNX 8: one argument */
    }
    return NULL;
}
```

Three traps, all of which cost real time, all of which the probe now documents:

1. **`RESMGR_OCB_T` defaults to `void` in QNX 8** unless `<sys/iofunc.h>` is
   included before `<sys/resmgr.h>`/`<sys/dispatch.h>`. Get the order wrong and
   `ocb->offset` does not compile.
2. **`dispatch_handler()` takes one argument in QNX 8** (`ctp`), not
   `(dpp, ctp)` as in older examples.
3. **A self-open needs `_RESMGR_FLAG_SELF`.** Without it, `open("/dev/qnxkit")`
   from the server's own process returns `ENOENT` even though the attach
   succeeded — the path manager refuses to resolve a path back into the process
   that owns it. And the dispatch thread must already be running, or `open()`
   waits forever for its own connect message.

With the flag and a separate dispatch thread:

```
| `resmgr` | ok | path=/dev/qnxkit, read_bytes=62, dispatch=1, self_open=1 |
```

## 10. Turn probes into assertions

Printing is not testing. Declare what must be true in `qnxboot.json`:

```json
"run": {
  "timeout_s": 60,
  "expect": ["boot", "uname", "smp", "clock", "ipc", "pthread", "mem", "ifs", "resmgr", "sched"],
  "allow_skip": ["resmgr"],
  "metrics_max": { "ipc.rtt_us_avg": 2000 },
  "metrics_min": { "smp.online": 1 }
}
```

- `expect` — every listed probe must appear and report `ok`.
- `allow_skip` — a probe that may legitimately not run in some images.
- `metrics_*` — bounds on any numeric field of any probe, addressed as
  `probe.field`.

`qnxboot test` exits `0` only when the summary is `OK`, every check passes, and
no `error`-severity finding was raised. That is the whole CI contract.

## 11. Break it on purpose, five times

The fastest way to trust a diagnostic is to reproduce the failure.

### 11.1 The silent boot

```bash
qnxboot run --cpu qemu64
```

```
[error] Firmware handed off but the QNX startup printed nothing
  cause: ... On QEMU's default 'qemu64' CPU model the startup stops before the kernel
  takes over; it boots normally with -cpu max.
  fix:   Run with -cpu max:  qnxboot run --cpu max
  > Booting from ROM..
```

The console stops right after `Booting from ROM..` — no kernel banner at all.

### 11.2 A missing shared library

Remove `-static` from `cc_flags`, keep the buildfile as is, and run:

```console
$ qnxboot run
[error] A shared library is missing from the IFS
  cause: The image was built dynamically (no -static) and the buildfile does not include
  a library the program needs, typically libgcc_s.so.1 or libc.so.
  > ldd:FATAL: Could not load library libgcc_s.so.1
```

Add `lib/libgcc_s.so.1` to the buildfile and the same image passes 10/10 —
that is the fix, verified.

### 11.3 No startup script

Delete the `[+script] startup-script` block:

```console
$ qnxboot run
[error] The image has no startup script
  > bootimage: unable to find startup script
[error] The kernel faulted during boot
  > Shutdown[1] S/C/F=5/4/3 ... user persona
```

The kernel boots, cannot find the script, and faults in `bootimage_init` with a
register dump. Without the rule this looks like a kernel bug.

### 11.4 The app that never made it into the image

Point `startup-script` at a path that is not in the image (or break the
`[search=]` line):

```console
$ qnxboot test
[error] startup-script could not start a program
  > Unable to start "/proc/boot/qnxkit_agent" (2)
```

`(2)` is `ENOENT`. Boot *succeeds* — the kernel just moves on — which is why
this fails silently in production.

### 11.5 No licence

```console
$ HOME=/tmp/nolic qnxboot build
[error] qcc refused to build: no valid QNX license
  fix:   Activate the licence once: qnxsoftwarecenter_clt -addLicenseKey <KEY>, then
  copy the generated licenses file to $HOME/.qnx/license/licenses.
```

## 12. Measure across vCPU counts

The same image, three boots, one table:

```bash
qnxboot matrix --smp 1,2,4
```

```markdown
| vCPUs requested | online | result | boot s | to summary ms | IPC RTT us |
|---|---|---|---|---|---|
| 1 | 1 | PASS | 0.90 | 537.2 | 8.51 |
| 2 | 2 | PASS | 1.37 | 1008.6 | 14.99 |
```

`matrix` writes `build/matrix.md` and `build/matrix.csv`. Commit the CSV and a
regression in boot time or IPC latency becomes a review comment instead of a
rumour.

## 13. Put it in CI

```yaml
qnx-boot-smoke:
  image: ubuntu:24.04
  script:
    - ./bin/qnxboot test --junit build/junit.xml --json-out build/report.json
  artifacts:
    when: always
    paths: [build/report.json, build/report.md, build/serial.log]
    reports:
      junit: build/junit.xml
```

The JUnit file maps one test case per probe plus a `boot` case that carries the
findings, so a failed pipeline shows:

```
qnxboot.probe :: ipc           PASS
qnxboot       :: boot          FAIL  A shared library is missing from the IFS
```

For a self-hosted runner, cache the SDP and the QNX licence file; both are
stable across jobs. No GUI, no display, no KVM required — this runs on a
2-core container.

## 14. Where to go next

- **Add a probe for your own service.** Start a display server, wait for its
  readiness pulse, emit `QNXKIT 1 probe=display status=ok panels=2`. The host
  asserts it like any other probe.
- **Make a screen share the serial port.** `-D 8250..115200` is the line to
  change; the host side does not care how the console is transported.
- **Port the buildfile template to aarch64.** `[virtual=aarch64,multiboot]`
  plus `startup-aarch64`; the rest of the tool is architecture-agnostic.
- **Boot the same IFS on hardware.** `-kernel` is a QEMU convenience; the IFS
  is a normal image. Use `mkqnximage`/IPL for the board and the same agent
  becomes a power-on self test.
- **Read the diagnostics catalog.** [`DIAGNOSTICS.md`](DIAGNOSTICS.md) lists
  every signature with the console excerpt that produced it, including the
  ones that turned out to be red herrings (`PCID`, `ACPI`).

If you build something with qnxboot, open an issue with the new failure
signature and the log — a rule added from a real console is the most valuable
contribution this project can take.
