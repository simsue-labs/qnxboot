# Evidence

Every file here was captured from a real run on 2026-12-09, with:

- QNX SDP 8.0, kernel release `8.0.0` (2026/10/30), `x86_64-pc-nto-qnx8.0.0-gcc 12.2.0`
- QEMU 10.0.13, TCG (no KVM), host: 4 vCPU container, Debian userland
- `qnxboot 1.1.0`

| file | what it shows |
|---|---|
| `01-pass-selfcheck-smp2.log` | raw serial console of the reference image, 10/10 probes, `-smp 2` |
| `01-pass-selfcheck-report.json` | the report the same run produced (`schema qnxboot/report/1`) |
| `02-fail-boot-silent-qemu64.log` | console with `-cpu qemu64`: nothing after `Booting from ROM..` |
| `03-fail-missing-lib.log` | dynamic build without `libgcc_s.so.1`: `ldd:FATAL: Could not load library libgcc_s.so.1` |
| `04-fix-missing-lib-pass.log` | the same dynamic build after adding `lib/libgcc_s.so.1` to the buildfile: 10/10 |
| `05-fail-no-startup-script.log` | buildfile without `[+script]`: `bootimage: unable to find startup script` + kernel fault dump |
| `06-fail-disk-ipl-stall.log` | `mkqnximage` disk image under TCG: stuck at `QNX v1.2d Boot Loader:` |
| `07-matrix-smp1-2.md` / `.csv` | the same image booted with 1 and 2 vCPUs |

The same logs are replayed by the unit tests in `tests/` (`tests/fixtures/`) so
the diagnostic rules cannot silently rot.

Host paths inside `01-pass-selfcheck-report.json` are normalised to
`$PROJECT` / `$SDP` / `/usr/bin/qemu-system-x86_64`; everything else is the
report exactly as written by the run.
