# Architecture

```
                 host (Linux, Python 3.9+, no deps)                  guest (QNX 8.0, x86_64)
 ┌──────────────────────────────────────────────────────┐      ┌──────────────────────────┐
 │ qnxboot test                                          │      │  IFS                     │
 │  1. qcc  ─────────────► build/usr/bin/<app>           │      │   startup-x86            │
 │  2. mkifs ────────────► build/<app>.ifs ──────────────┼─────►│   procnto-smp-instr      │
 │  3. qemu -kernel -nographic ── serial console ────────┼─────►│   [+script] ─► agent     │
 │  4. parse  "QNXKIT 1 probe=…" lines                   │◄─────┤   agent prints probes    │
 │  5. assert, diagnose, report                          │      │   agent prints summary   │
 └──────────────────────────────────────────────────────┘      └──────────────────────────┘
        │
        ├─ build/report.json     (schema qnxboot/report/1)
        ├─ build/report.md
        ├─ build/junit.xml
        ├─ build/serial.log      (raw console, always kept)
        ├─ build/buildfile       (what mkifs actually read)
        └─ build/mkifs.log       (mkifs -v output)
```

## Why this shape

**The guest owns the truth.** A host-side test can only see the console. Putting
the probes inside the image means the assertions are about the kernel that is
actually running, not about a file hash or a build log.

**The protocol is text, on the console.** No network, no shared memory, no
driver. Anything that can print can be a probe, and the same output works over
a serial cable on a real board. It also degrades well: when the boot fails, the
console is the only thing left, and it is exactly what the tool reads.

**Diagnosis is data.** The rules in `diagnose.py` are `(patterns → cause → fix)`
records. A new failure mode is a new record plus a captured log, not a new code
path, and every rule is unit-tested against the console that produced it.

**No dependencies on the host.** Python standard library only. A CI runner needs
the SDP, QEMU and Python — nothing else to install, nothing to break.

## Components

| file | responsibility |
|---|---|
| `qnxbootkit/env.py` | find `qnxsdp-env.sh`, derive `QNX_HOST`/`QNX_TARGET`, locate `qcc`/`mkifs`/QEMU, check the licence file; every failure is an actionable message |
| `qnxbootkit/project.py` | `qnxboot.json` → a typed `Project` (sources, flags, buildfile template, IFS path, QEMU settings, assertions) |
| `qnxbootkit/build.py` | render the buildfile, run `qcc` and `mkifs -v`, verify the binary was really packed, hash the image, write `manifest.json` |
| `qnxbootkit/runner.py` | launch QEMU in its own process group, read the serial stream, stop at a complete summary line, strip ANSI, parse records |
| `qnxbootkit/diagnose.py` | the failure catalog + context checks (SMP mismatch, skipped probes) |
| `qnxbootkit/report.py` | assertions, JSON/JUnit/Markdown output |
| `examples/selfcheck/` | the 10-probe reference agent and its project file |
| `tests/` | 16 unit tests over captured real logs |

## The run loop, precisely

1. Start QEMU with `start_new_session=True` so the whole process group can be
   terminated (`SIGTERM`, then `SIGKILL` after 5 s).
2. `select()` on the pipe with a 50 ms slice; append every chunk.
3. When the accumulated text matches `QNXKIT 1 summary status=<s>…\n` — a
   **complete line**, not a prefix — remember the time and keep reading for
   300 ms. Cutting the VM at `QNXKIT 1 summary s` loses the status; that bug is
   why the match is line-anchored.
4. Terminate the VM, decode the buffer, strip ANSI/CR, write `serial.log`.
5. Parse records; evaluate assertions; run diagnosis if anything failed.

Timeouts are the fallback: if no summary appears within `run.timeout_s`, the run
is `timeout`, the log is still captured, and the diagnostics explain what the
console shows.

## Record grammar

```
QNXKIT 1 probe=<name> status=ok|fail|skip [key=value]*
QNXKIT 1 summary status=OK|FAIL total=<n> passed=<n> failed=<n> skipped=<n> elapsed_ms=<n>
```

- values contain no whitespace (the guest must keep them token-safe);
- `1` is a protocol version, so a future format can coexist in the log;
- unknown keys are preserved: metrics are free-form and assertions address them
  as `probe.field`.

## Exit codes

| code | meaning |
|---|---|
| 0 | boot passed and every assertion held |
| 1 | boot failed, a probe failed, or a metric is out of bounds |
| 2 | environment or project problem (no SDP, no QEMU, bad config) |
| 3 | build failed (compile, mkifs, or the app was not packed) |

## Extension points

- **New probe** — print a `probe=` line from your service; add its name to
  `run.expect`. Nothing in the host tool changes.
- **New assertion** — `metrics_min` / `metrics_max` on any emitted field.
- **New failure signature** — add a `Rule` and a fixture log.
- **New target architecture** — a buildfile template and a QEMU `-machine`
  setting; the parser, assertions and diagnostics are architecture-agnostic.

## What is deliberately not here

- **No application-level testing.** It boots the platform; a unit-test
  framework for user code is out of scope.
- **No hardware abstraction layer.** QEMU's `-kernel` path is the supported one;
  IPL/board boot is documented but not wrapped.
- **No dashboard.** The JSON schema is stable so a dashboard can be built on
  top, but the tool stays a CLI that a pipeline can call.
