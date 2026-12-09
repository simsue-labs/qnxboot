# The failure catalog

Every rule in this file was written *after* reproducing the failure on a real
QNX 8.0 image. The excerpts are copied from the captured consoles in
[`tests/fixtures/`](../tests/fixtures) — the same files the unit tests replay.

```
qnxboot diagnose build/serial.log          # what went wrong?
qnxboot diagnose build/mkifs.log --kind build
qnxboot test                               # or let the run diagnose itself
```

Rules live in `qnxbootkit/diagnose.py` as data (`RULES`), not as branching code.
Adding a signature means adding a `Rule(...)` with the console text, the cause
and the fix.

Severities: `error` fails the run, `warn` is reported, `info` documents a
harmless line so nobody chases it again.

---

## boot-silent — silence after `Booting from ROM..`

```
Booting from ROM..
```

| | |
|---|---|
| rule | `qnxboot.boot-silent` (error) |
| fixture | `tests/fixtures/boot-silent.log` |
| reproduced with | `qnxboot run --cpu qemu64` |

**Cause.** QEMU's default CPU model (`qemu64`) is missing features `startup-x86`
needs; the firmware hands off, the startup does not print a single line, and the
console sits there.

**Fix.** `-cpu max` (or `-cpu host` under KVM):

```bash
qnxboot run --cpu max
```

**How to be sure it is this and not a bad image.** With `-cpu max` the same IFS
prints `non UEFI or UEFI+CSM boot` immediately. If it still prints nothing, the
image is not a multiboot image — check `[virtual=x86_64,multiboot]`.

---

## ipl-disk — the disk IPL loader stops on a dot

```
QNX v1.2d Boot Loader: .
```

| | |
|---|---|
| rule | `qnxboot.ipl-disk` (error) |
| fixture | `tests/fixtures/ipl-stall.log` |
| reproduced with | `mkqnximage --type=qemu --build` then booting the 121 MB disk image |

**Cause.** A disk image built by `mkqnximage` boots through the IPL loader,
which needs a BIOS disk path that QEMU's TCG mode does not provide reliably.

**Fix.** Use the multiboot IFS and `-kernel`, which is what `mkifs` +
`[virtual=x86_64,multiboot]` and qnxboot do. `mkqnximage` is still useful for
building the filesystem; it is not the boot path in CI.

---

## missing-library — `ldd:FATAL`

```
ldd:FATAL: Could not load library libgcc_s.so.1
```

| | |
|---|---|
| rule | `qnxboot.missing-library` (error) |
| fixture | `tests/fixtures/missing-lib.log` |
| reproduced with | dynamic build (`cc_flags` without `-static`), buildfile without `lib/libgcc_s.so.1` |

**Cause.** The program is dynamically linked and the IFS does not carry a
library it needs. `libc.so` alone is not enough: GCC-generated code calls into
`libgcc_s.so.1`.

**Fix.** Either

```
# qnxboot.json
"cc_flags": ["-static", "-O2"]
```

or add the library to the buildfile:

```
lib/libc.so
lib/libgcc_s.so.1
```

Both were verified: adding `lib/libgcc_s.so.1` turns the 9-failing run into
10/10 with no other change.

---

## no-startup-script — `bootimage: unable to find startup script`

```
bootimage: unable to find startup script

Shutdown[1] S/C/F=5/4/3 C/D=ffff800000002050/ffff8000000e20c0 user persona
QNX Version 8.0.0 Release 2026/10/30-09:10:05EDT
...
x86_64 context[ffff800004ecedf0]:
```

| | |
|---|---|
| rule | `qnxboot.no-startup-script` (error) + `qnxboot.kernel-fault` (error) |
| fixture | `tests/fixtures/no-startup-script.log` |
| reproduced with | buildfile with the `[+script] startup-script` block removed |

**Cause.** `procnto` loads the image, looks for `startup-script`, does not find
it, and faults in `bootimage_init`. From the outside this looks like a kernel
crash; the first line of the dump is the actual answer.

**Fix.** Add the block:

```
[+script] startup-script = {
    /proc/boot/your_app
}
```

**Note.** The fault is reported as a second finding (`kernel-fault`). That is
intentional: a register dump is a symptom, and the catalog separates the
symptom from the cause.

---

## missing-utility — `Unable to start`

```
Unable to start "/proc/boot/qnxkit_agent" (2)
```

| | |
|---|---|
| rule | `qnxboot.missing-utility` (warn, only when nothing else ran) |
| reproduced with | `[search=...]` missing the build directory, or `usr/bin/` entry not packed |

**Cause.** A line in `startup-script` names a file the image does not contain.
`(2)` is `ENOENT`. The kernel logs it and **carries on**, so the boot looks
successful and your program simply never runs. The same message appears for
missing shell utilities (`echo`, `sleep`, `pidin`) in images built without them.

**Fix.** Check the image contents with `mkifs -v` (qnxboot keeps the output in
`build/mkifs.log`), then either fix the path or the `[search=]` line. qnxboot's
build step now refuses to produce an image whose own binary was dropped:

```
build fails with stage "pack":
qnxboot: the app did not make it into the image: mkifs reported
'usr/bin/qnxkit_agent' missing.
```

---

## license — no valid QNX licence

```
*********************************************************
You don't have a valid license for this product. QNX functionality will be disabled.
*********************************************************
license check failed
```

| | |
|---|---|
| rule | `qnxboot.license` (error, build) |
| fixture | `tests/fixtures/build-license.log` |
| reproduced with | `HOME=/tmp/nolic qcc …` |

**Cause.** `qcc` looks for an activated licence in `$HOME/.qnx/license/licenses`.
A licence activated by the QNX Software Center CLI is sometimes written to a
different prefix (a literal `?` directory next to the install), so activation
"succeeds" and compilation still fails.

**Fix.**

```bash
qnxsoftwarecenter_clt -addLicenseKey <KEY>
mkdir -p ~/.qnx/license
cp <install>/.../licenses ~/.qnx/license/licenses
qnxboot env | grep license      # license  /home/you/.qnx/license/licenses ok
```

---

## compile-error — the compiler said no

```
bad.c:2:32: error: expected ';' before 'return'
```

| | |
|---|---|
| rule | `qnxboot.compile-error` (error, build) |
| fixture | `tests/fixtures/build-compile-error.log` |

**Cause.** Ordinary compiler error. The rule exists so a build failure produces
the same shape of report as a boot failure, with the first error line quoted
instead of a 200-line log.

---

## bios-missing — QEMU cannot find its firmware

```
qemu-system-x86_64: Could not open '/usr/share/qemu/bios-256k.bin': No such file or directory
```

| | |
|---|---|
| rule | `qnxboot.bios-missing` (error) |

**Cause.** Relocated or bundled QEMU builds keep the BIOS ROMs outside the
compiled-in prefix.

**Fix.** `qnxboot run --qemu-share /path/with/bios-256k.bin`, or set
`QNXBOOT_QEMU_SHARE`. `qnxboot env` prints the directory it will use.

---

## kernel-load — QEMU cannot load the IFS

| | |
|---|---|
| rule | `qnxboot.kernel-load` (error) |

Typical text: `qemu-system-x86_64: -kernel …: could not load kernel`.
The file is missing, truncated, or not a multiboot image. Rebuild and check the
image starts with the multiboot header (built with `[virtual=x86_64,multiboot]`).

---

## smp-mismatch — fewer CPUs than requested

```
probe=smp online=1 configured=1     (with -smp 4)
```

| | |
|---|---|
| rule | `qnxboot.smp-mismatch` (warn) |

**Cause.** The image uses a single-CPU kernel (`procnto-instr`) or a startup
without SMP. Boot still succeeds, so only an assertion catches it.

**Fix.** `procnto-smp-instr` in the boot line (qnxboot's template does this) and
`-mr` as in the recipe.

---

## Harmless lines: do not chase these

### pcid-warning

```
System behaves poorly without PCID support.
```

Rule `qnxboot.pcid-warning` (**info**). This line appears on **every successful
boot** under QEMU TCG — including the 10/10 run in
`tests/fixtures/pass.log`. TCG does not implement PCID; the startup warns once
and continues. It is not the failure, and removing it is not the fix. (Use KVM
with `-cpu host` if the warning bothers you.)

### acpi

```
ACPI table not found (0x4746434d)
```

Rule `qnxboot.acpi` (**info**). The multiboot handoff does not pass an ACPI
table; the kernel falls back to legacy enumeration. Harmless on QEMU.

---

## Writing a new rule

```python
Rule(
    id="qnxboot.my-signature",
    severity="error",
    title="What the engineer sees",
    any_of=[r"(?i)unique console text"],
    none_of=[r"QNXKIT 1 probe="],          # don't fire on healthy boots
    cause="Why it happens, in one paragraph.",
    fix="The command or edit that fixes it.",
    docs="docs/DIAGNOSTICS.md#my-signature",
)
```

Guidelines learned the hard way while writing this catalog:

1. **Match text, not vibes.** A rule keyed on "no output" fires on every
   timeout; key it on the last line the firmware printed.
2. **Use `none_of` to keep healthy boots quiet.** `Unable to start "x"` also
   appears in logs where everything worked; restrict it to runs with no probes.
3. **Put the fix in the rule.** A diagnosis without an action is a log line.
4. **Add the fixture.** Every rule here ships with the console that produced
   it, and a unit test that replays it — otherwise the rule rots silently.
