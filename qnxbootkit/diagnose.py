"""Turn a serial log (or a build log) into an explanation.

A QNX boot failure is usually silent: the console shows a few lines from the
loader and then nothing, or the image boots into a kernel with no output at
all.  Each rule below is a failure signature measured on real QNX 8.0 images,
paired with the fix that actually worked.  Rules are data, not code, so the
list can be extended without touching the engine.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional

SEVERITY_ORDER = {"error": 0, "warn": 1, "info": 2}


@dataclass
class Rule:
    id: str
    severity: str
    title: str
    cause: str
    fix: str
    docs: str
    kind: str = "run"  # run | build | any
    all_of: List[str] = field(default_factory=list)
    any_of: List[str] = field(default_factory=list)
    none_of: List[str] = field(default_factory=list)
    when: Optional[str] = None  # context predicate, e.g. "no_records"


@dataclass
class Finding:
    id: str
    severity: str
    title: str
    cause: str
    fix: str
    docs: str
    evidence: List[str] = field(default_factory=list)

    def as_dict(self) -> Dict:
        return {
            "id": self.id,
            "severity": self.severity,
            "title": self.title,
            "cause": self.cause,
            "fix": self.fix,
            "docs": self.docs,
            "evidence": self.evidence,
        }


RULES: List[Rule] = [
    Rule(
        id="qnxboot.boot-silent",
        severity="error",
        title="Firmware handed off but the QNX startup printed nothing",
        all_of=[r"Booting from ROM"],
        none_of=[r"non UEFI", r"QNXKIT 1 probe="],
        cause=(
            "The image is a valid multiboot file (QEMU got that far) but startup-x86 produced "
            "no output. On QEMU's default 'qemu64' CPU model the startup stops before the "
            "kernel takes over; it boots normally with -cpu max."
        ),
        fix=(
            "Run with -cpu max:  qnxboot run --cpu max  (or --cpu host under KVM). "
            "If that still prints nothing, check that the image was built with "
            "[virtual=x86_64,multiboot]."
        ),
        docs="docs/DIAGNOSTICS.md#boot-silent",
    ),
    Rule(
        id="qnxboot.pcid-warning",
        severity="info",
        title="PCID is not emulated: expected warning under QEMU TCG",
        any_of=[r"behaves poorly without PCID"],
        cause=(
            "TCG does not implement PCID, so startup-x86 warns once. Measured on QEMU 10.0.13: "
            "the same warning appears on every successful -cpu max boot, so it is not the failure."
        ),
        fix="Nothing to do. Use KVM with -cpu host if the warning matters for a performance run.",
        docs="docs/DIAGNOSTICS.md#pcid",
    ),
    Rule(
        id="qnxboot.ipl-disk",
        severity="error",
        title="Boot stopped in the disk IPL loader",
        all_of=[r"QNX v1\.2d Boot Loader"],
        none_of=[r"QNXKIT 1 probe="],
        cause=(
            "A disk image built by mkqnximage uses the IPL boot loader, which needs a "
            "BIOS/disk path that QEMU's TCG mode does not provide reliably. The loader "
            "prints one dot and hangs."
        ),
        fix=(
            "Boot the multiboot image instead: build with mkifs ([virtual=x86_64,multiboot]) "
            "and pass it with -kernel. qnxboot always uses that path."
        ),
        docs="docs/DIAGNOSTICS.md#ipl",
    ),
    Rule(
        id="qnxboot.missing-library",
        severity="error",
        title="A shared library is missing from the IFS",
        any_of=[
            r"(?i)could not load library",
            r"(?i)unable to load library",
            r"(?i)ldd:\s*fatal",
            r"(?i)dlopen.*(failed|error)",
            r"(?i)Library .* not found",
        ],
        cause=(
            "The image was built dynamically (no -static) and the buildfile does not "
            "include a library the program needs, typically libgcc_s.so.1 or libc.so."
        ),
        fix=(
            "Either link statically (qcc -static in cc_flags) or add the library to the "
            "buildfile, e.g. lib/libgcc_s.so.1 next to lib/libc.so."
        ),
        docs="docs/DIAGNOSTICS.md#missing-lib",
    ),
    Rule(
        id="qnxboot.missing-utility",
        severity="warn",
        title="startup-script could not start a program",
        when="no_records",
        any_of=[r'Unable to start "([^"]+)"'],
        cause=(
            "A line in startup-script names a file the image does not contain: usually the "
            "application itself (wrong path or [+optional] silently dropped it) or a shell "
            "utility such as echo or sleep. The kernel reports 'Unable to start' and boots on, "
            "so the failure is easy to miss."
        ),
        fix=(
            "Check the path in startup-script against the image contents (mkifs -v lists "
            "them), fix the [search=...] line so the binary is packed, or install the utility."
        ),
        docs="docs/DIAGNOSTICS.md#missing-util",
    ),
    Rule(
        id="qnxboot.no-startup-script",
        severity="error",
        title="The image has no startup script",
        any_of=[r"bootimage: unable to find startup script"],
        cause=(
            "procnto loads the IFS, looks for the [+script] startup-script entry, does not "
            "find it, and faults in bootimage_init. The console ends in a register dump."
        ),
        fix=(
            "Add a startup-script block to the buildfile whose first line is the absolute "
            "in-image path of your program, e.g. /proc/boot/app."
        ),
        docs="docs/DIAGNOSTICS.md#startup-script",
    ),
    Rule(
        id="qnxboot.kernel-fault",
        severity="error",
        title="The kernel faulted during boot",
        any_of=[r"Shutdown\[\d+\] S/C/F="],
        cause=(
            "startup-x86 or procnto hit a fault before the system came up. The S/C/F codes "
            "and the register dump above name the faulting component."
        ),
        fix=(
            "Match the dump against docs/DIAGNOSTICS.md; the most common causes are a missing "
            "startup-script (see above) and a boot line that names a file not in the image."
        ),
        docs="docs/DIAGNOSTICS.md#kernel-fault",
    ),
    Rule(
        id="qnxboot.no-startup-script-heuristic",
        severity="error",
        title="Kernel booted but no startup-script ran",
        all_of=[r"non UEFI or UEFI\+CSM boot"],
        none_of=[r"QNXKIT 1 probe=", r"bootimage: unable to find startup script"],
        cause=(
            "The startup handed control to the kernel, but nothing printed a probe. Either "
            "the startup-script line does not resolve inside the image, or it starts a "
            "program that exits silently."
        ),
        fix=(
            "Check that startup-script calls an absolute path present in the image "
            "(mkifs -v lists image contents) and that the program prints to stdout."
        ),
        docs="docs/DIAGNOSTICS.md#startup-script",
    ),
    Rule(
        id="qnxboot.agent-aborted",
        severity="error",
        title="The self-check agent stopped before printing its summary",
        all_of=[r"QNXKIT 1 probe="],
        none_of=[r"QNXKIT 1 summary"],
        cause=(
            "Probes started, so the image is healthy enough to run the agent, but a probe "
            "blocked or crashed the process. The last printed probe names the culprit."
        ),
        fix=(
            "Read the last probe line in the log, then run that probe alone with "
            "`qnxboot run --only <probe>` to isolate it."
        ),
        docs="docs/DIAGNOSTICS.md#agent-aborted",
    ),
    Rule(
        id="qnxboot.license",
        severity="error",
        title="qcc refused to build: no valid QNX license",
        any_of=[
            r"(?i)don't have a valid license",
            r"(?i)no valid license",
            r"(?i)license (has )?expired",
            r"(?i)license key (not found|is invalid)",
        ],
        kind="build",
        cause=(
            "The SDP toolchain found no activated license for this user. Activation is "
            "per-machine: the license file must live in $HOME/.qnx/license/licenses."
        ),
        fix=(
            "Activate the license once: qnxsoftwarecenter_clt -addLicenseKey <KEY>, then "
            "copy the generated licenses file to $HOME/.qnx/license/licenses."
        ),
        docs="docs/DIAGNOSTICS.md#license",
    ),
    Rule(
        id="qnxboot.mkifs-missing-path",
        severity="error",
        title="mkifs cannot find a boot file",
        any_of=[
            r"(?i)mkifs:.*(unable to (find|open)|no such file|cannot (find|open))",
            r"(?i)unable to open ['\"].*['\"]",
        ],
        kind="build",
        cause=(
            "The [search=...] path does not contain the startup/kernel/boot file the "
            "buildfile names, usually because the bootfiles package is not installed or "
            "QNX_TARGET points at a different SDP."
        ),
        fix=(
            "Check `qnxboot env` (it lists the search path and the startup-* files it can "
            "see), or install com.qnx.qnx800.target.base.bootfiles with the QNX Software Center."
        ),
        docs="docs/DIAGNOSTICS.md#mkifs",
    ),
    Rule(
        id="qnxboot.compile-error",
        severity="error",
        title="The compiler rejected the source",
        any_of=[r"(?m)^[^\n:]+:\d+:\d+: error:", r"(?m)^[^\n:]+:\d+: error:"],
        kind="build",
        cause="qcc (QNX GCC) reported at least one error while compiling the project sources.",
        fix="The first error line above is the one to fix; later lines are usually fallout.",
        docs="docs/DIAGNOSTICS.md#compile",
    ),
    Rule(
        id="qnxboot.bios-missing",
        severity="error",
        title="QEMU cannot find its firmware files",
        any_of=[
            r"(?i)could not open.*(bios|romfile|vgarom)",
            r"(?i)failed to find romfile",
            r"(?i)Could not find.*(bios|pxe)",
        ],
        cause=(
            "This QEMU build keeps its BIOS/vga ROM files outside the default prefix "
            "(common in bundled or relocated installs). -L was not set or is wrong."
        ),
        fix="Pass the directory that contains bios-256k.bin: qnxboot run --qemu-share /path/to/share.",
        docs="docs/DIAGNOSTICS.md#bios",
    ),
    Rule(
        id="qnxboot.kernel-load",
        severity="error",
        title="QEMU could not load the IFS",
        any_of=[r"(?i)could not load (kernel|multiboot)", r"(?i)invalid multiboot", r"(?i)error loading"],
        cause="The -kernel file is not a multiboot IFS, is truncated, or does not exist.",
        fix=(
            "Rebuild with `qnxboot build` and check that the image is built with "
            "[virtual=x86_64,multiboot] and is at least a few hundred kilobytes."
        ),
        docs="docs/DIAGNOSTICS.md#kernel",
    ),
    Rule(
        id="qnxboot.acpi",
        severity="info",
        title="ACPI table not found (expected under QEMU multiboot)",
        any_of=[r"ACPI table not found"],
        cause="The multiboot startup does not receive an ACPI table from this firmware path.",
        fix="Nothing to do; the kernel falls back to legacy enumeration. Recorded for completeness.",
        docs="docs/DIAGNOSTICS.md#acpi",
    ),
]


def _matches(text: str, patterns: Iterable[str]) -> List[str]:
    hits: List[str] = []
    for pattern in patterns:
        for match in re.finditer(pattern, text):
            line_start = text.rfind("\n", 0, match.start()) + 1
            line_end = text.find("\n", match.end())
            if line_end < 0:
                line_end = len(text)
            line = text[line_start:line_end].strip()
            if line and line not in hits:
                hits.append(line)
    return hits


def _context_ok(rule: Rule, context: Dict) -> bool:
    if not rule.when:
        return True
    if rule.when == "no_records":
        return not context.get("has_records", False)
    if rule.when == "has_records":
        return bool(context.get("has_records"))
    return True


def diagnose(text: str, kind: str = "run", context: Optional[Dict] = None) -> List[Finding]:
    context = context or {}
    findings: List[Finding] = []
    for rule in RULES:
        if rule.kind not in ("any", kind):
            continue
        if not _context_ok(rule, context):
            continue
        hits: List[str] = []
        if rule.all_of:
            all_hit = True
            for pattern in rule.all_of:
                pattern_hits = _matches(text, [pattern])
                if not pattern_hits:
                    all_hit = False
                    break
                hits.extend(h for h in pattern_hits if h not in hits)
            if not all_hit:
                continue
        if rule.any_of:
            any_hits = _matches(text, rule.any_of)
            if not any_hits:
                continue
            hits.extend(h for h in any_hits if h not in hits)
        if rule.none_of and _matches(text, rule.none_of):
            continue
        findings.append(
            Finding(
                id=rule.id,
                severity=rule.severity,
                title=rule.title,
                cause=rule.cause,
                fix=rule.fix,
                docs=rule.docs,
                evidence=hits[:6],
            )
        )

    findings.extend(_context_findings(context))
    findings.sort(key=lambda f: SEVERITY_ORDER.get(f.severity, 9))
    return findings


def _context_findings(context: Dict) -> List[Finding]:
    out: List[Finding] = []
    records = context.get("records") or {}
    requested_smp = context.get("requested_smp")
    smp = records.get("smp", {}) if isinstance(records, dict) else {}
    if requested_smp and smp:
        try:
            online = int(smp.get("online", "0"))
        except (TypeError, ValueError):
            online = 0
        if online and online < int(requested_smp):
            out.append(
                Finding(
                    id="qnxboot.smp-mismatch",
                    severity="warn",
                    title=f"Only {online} of {requested_smp} vCPUs came online",
                    cause=(
                        "The image booted with fewer CPUs than QEMU was given. The kernel may "
                        "be a single-CPU build, or the SMP startup was not used."
                    ),
                    fix="Build with procnto-smp-instr and pass -mr in the boot line (the qnxboot template does both).",
                    docs="docs/DIAGNOSTICS.md#smp",
                    evidence=[f"probe=smp online={online} configured={smp.get('configured', '?')}"],
                )
            )
    skipped = context.get("skipped") or []
    if skipped:
        out.append(
            Finding(
                id="qnxboot.skipped-probes",
                severity="info",
                title="Some probes were skipped",
                cause="A probe could not run in this image (usually a feature the image does not include).",
                fix="Pass --fail-on-skip if a skipped probe must fail the run in your pipeline.",
                docs="docs/DIAGNOSTICS.md#skip",
                evidence=[f"skipped: {', '.join(skipped)}"],
            )
        )
    return out
