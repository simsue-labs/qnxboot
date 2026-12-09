"""Boot an IFS in QEMU headless and turn the serial console into records."""

from __future__ import annotations

import os
import re
import signal
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional

ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]|\x1b[()][A-Za-z0-9]|\x1bc|\x1b[=>]")
PROBE_RE = re.compile(r"^QNXKIT 1 probe=(\S+) status=(\S+)(?:\s+(.*))?$")
SUMMARY_RE = re.compile(r"^QNXKIT 1 summary status=(\S+)(?:\s+(.*))?$")
KV_RE = re.compile(r"([A-Za-z_][\w.\-]*)=(\S+)")


@dataclass
class Record:
    name: str
    status: str
    fields: Dict[str, str] = field(default_factory=dict)
    line: str = ""
    at_ms: float = 0.0


@dataclass
class RunResult:
    ok: bool
    records: List[Record]
    summary: Optional[Record]
    text: str
    exit_code: Optional[int]
    elapsed_s: float
    cmd: List[str]
    timed_out: bool = False
    first_record_ms: Optional[float] = None
    summary_ms: Optional[float] = None
    error: str = ""

    @property
    def status(self) -> str:
        if self.error:
            return "error"
        if self.summary is None:
            return "timeout" if self.timed_out else "no-summary"
        return self.summary.status.upper()


def strip_ansi(text: str) -> str:
    return ANSI_RE.sub("", text)


def parse_records(text: str) -> tuple[List[Record], Optional[Record], List[float]]:
    """Parse QNXKIT records out of a captured console log."""
    records: List[Record] = []
    summary: Optional[Record] = None
    times: List[float] = []
    for raw in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        line = strip_ansi(raw).strip()
        match = PROBE_RE.match(line)
        if match:
            fields = dict(KV_RE.findall(match.group(3) or ""))
            records.append(
                Record(name=match.group(1), status=match.group(2).lower(), fields=fields, line=line)
            )
            continue
        match = SUMMARY_RE.match(line)
        if match:
            fields = dict(KV_RE.findall(match.group(2) or ""))
            summary = Record(name="summary", status=match.group(1).lower(), fields=fields, line=line)
    return records, summary, times


def run(
    argv: List[str],
    timeout_s: float,
    env: Optional[Dict[str, str]] = None,
    cwd: Optional[Path] = None,
    log_path: Optional[Path] = None,
) -> RunResult:
    """Start QEMU, stream its serial console, and stop at the summary record."""
    child_env = dict(os.environ)
    if env:
        child_env.update({k: os.path.expandvars(os.path.expanduser(str(v))) for k, v in env.items()})

    started = time.monotonic()
    proc = subprocess.Popen(
        argv,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        stdin=subprocess.DEVNULL,
        env=child_env,
        cwd=str(cwd) if cwd else None,
        start_new_session=True,
    )

    chunks: List[bytes] = []
    timed_out = False
    saw_summary_at: Optional[float] = None
    stop_after: Optional[float] = None
    deadline = started + timeout_s

    assert proc.stdout is not None
    fd = proc.stdout.fileno()
    while True:
        now = time.monotonic()
        if now > deadline:
            timed_out = True
            break
        # select with a short slice so the sentinel is noticed promptly
        import select

        ready, _, _ = select.select([fd], [], [], 0.05)
        if ready:
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            chunks.append(chunk)
            if saw_summary_at is None:
                joined = strip_ansi(b"".join(chunks).decode("utf-8", "replace"))
                # wait for the whole line: the serial device may deliver it in
                # pieces, and cutting the VM at "summary s" loses the status.
                if re.search(r"QNXKIT 1 summary status=\S+[^\n]*\n", joined):
                    saw_summary_at = time.monotonic()
                    stop_after = saw_summary_at + 0.3
        if stop_after is not None and time.monotonic() >= stop_after:
            break
        if proc.poll() is not None and not ready:
            break

    timed_out = timed_out and saw_summary_at is None
    _terminate(proc)
    elapsed = time.monotonic() - started
    proc.stdout.close()
    text = strip_ansi(b"".join(chunks).decode("utf-8", "replace"))

    if log_path:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        log_path.write_text(text, encoding="utf-8")

    records, summary, _ = parse_records(text)
    first_ms = None
    if records:
        # the guest emits boot .. first probe quickly; slice by marker position
        idx = text.find("QNXKIT 1 probe=")
        first_ms = round(elapsed * 1000 * (idx / max(len(text), 1)), 1) if idx >= 0 else None
    summary_ms = round((saw_summary_at - started) * 1000, 1) if saw_summary_at else None

    return RunResult(
        ok=bool(summary and summary.status == "ok"),
        records=records,
        summary=summary,
        text=text,
        exit_code=proc.returncode,
        elapsed_s=elapsed,
        cmd=argv,
        timed_out=timed_out,
        first_record_ms=first_ms,
        summary_ms=summary_ms,
    )


def _terminate(proc: subprocess.Popen) -> None:
    if proc.poll() is not None:
        return
    try:
        os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
    except (ProcessLookupError, PermissionError):
        proc.terminate()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            proc.kill()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass
