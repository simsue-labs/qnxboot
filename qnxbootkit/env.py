"""Discovery of the QNX SDP installation and the host tools it provides.

Everything here answers one question: *can this machine build a QNX image
right now, and with which paths?*  The answers are cached in an `Sdp` object
so the rest of the tool never shells out just to find out where `mkifs` is.
"""

from __future__ import annotations

import glob
import os
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional


class EnvironmentProblem(RuntimeError):
    """The host is not able to build or boot QNX images."""


SDP_ENV_CANDIDATES = [
    "$QNXBOOT_SDP_ENV",
    "$QNX_SDP_ENV",
    "/opt/qnx800/qnxsdp-env.sh",
    "/opt/qnx/qnx800/qnxsdp-env.sh",
    "$HOME/qnx800/qnxsdp-env.sh",
]


def _expand(p: str) -> str:
    return os.path.expanduser(os.path.expandvars(p))


def find_sdp_env(explicit: Optional[str] = None, project_value: Optional[str] = None) -> Path:
    """Find qnxsdp-env.sh: explicit flag, project config, env vars, then globs."""
    for candidate in (explicit, project_value):
        if candidate:
            path = Path(_expand(candidate))
            if path.is_file():
                return path
            raise EnvironmentProblem(
                f"QNX SDP environment script not found: {path}\n"
                "Install QNX SDP 8.0 (https://www.qnx.com/getqnx) or point --sdp-env at qnxsdp-env.sh."
            )

    for candidate in SDP_ENV_CANDIDATES:
        path = Path(_expand(candidate))
        if path.is_file():
            return path

    for pattern in ("/opt/qnx*/**/qnxsdp-env.sh", "/usr/local/qnx*/**/qnxsdp-env.sh"):
        hits = sorted(glob.glob(pattern, recursive=True))
        if hits:
            return Path(hits[0])

    raise EnvironmentProblem(
        "No QNX SDP found. qnxboot needs the SDP's qnxsdp-env.sh.\n"
        "  - install QNX SDP 8.0, then\n"
        "  - set QNXBOOT_SDP_ENV=/path/to/qnxsdp-env.sh, or\n"
        "  - run: qnxboot env --sdp-env /path/to/qnxsdp-env.sh"
    )


@dataclass
class Sdp:
    env_script: Path
    root: Path
    host_bin: Path
    target: Path
    version: str = ""
    qcc: str = "qcc"
    mkifs: str = "mkifs"
    bootfiles: List[str] = field(default_factory=list)

    @property
    def search_paths(self) -> List[str]:
        """mkifs search path, in the order the SDP itself uses."""
        t = self.target
        candidates = [
            f"{t}/x86_64",
            f"{t}/x86_64/boot/sys",
            f"{t}/x86_64/lib",
            f"{t}/x86_64/usr/lib",
            str(t),
        ]
        return [p for p in candidates if Path(p).exists()]

    def describe(self) -> dict:
        return {
            "env_script": str(self.env_script),
            "root": str(self.root),
            "host_bin": str(self.host_bin),
            "target": str(self.target),
            "version": self.version,
            "search_paths": self.search_paths,
            "bootfiles": self.bootfiles,
        }


def _probe_output(sdp: Sdp, arguments: List[str]) -> str:
    """Run a command inside the SDP environment and return stdout+stderr."""
    cmd = 'source "$1" >/dev/null 2>&1; shift; "$@"'
    try:
        proc = subprocess.run(
            ["bash", "-c", cmd, "qnxboot-env", str(sdp.env_script), *arguments],
            capture_output=True,
            text=True,
            timeout=60,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return (proc.stdout or "") + (proc.stderr or "")


def load_sdp(explicit: Optional[str] = None, project_value: Optional[str] = None) -> Sdp:
    env_script = find_sdp_env(explicit, project_value)
    root = env_script.parent
    out = _probe_output(
        Sdp(env_script=env_script, root=root, host_bin=Path(""), target=Path("")),
        ["bash", "-c", 'echo "HOST=$QNX_HOST"; echo "TARGET=$QNX_TARGET"'],
    )
    host = target = ""
    for line in out.splitlines():
        if line.startswith("HOST="):
            host = line[5:].strip()
        elif line.startswith("TARGET="):
            target = line[7:].strip()
    if not host or not target:
        raise EnvironmentProblem(
            f"Could not source {env_script}. Run it manually in bash and check it exports QNX_HOST/QNX_TARGET."
        )

    sdp = Sdp(
        env_script=env_script,
        root=root,
        host_bin=Path(host) / "usr" / "bin",
        target=Path(target),
        qcc=str(Path(host) / "usr" / "bin" / "qcc"),
        mkifs=str(Path(host) / "usr" / "bin" / "mkifs"),
    )

    version_out = _probe_output(sdp, ["bash", "-c", "qcc --version 2>&1 | head -2"])
    for line in version_out.splitlines():
        if "Version:" in line:
            sdp.version = line.split("Version:")[-1].strip().rstrip()
            break
    sdp.bootfiles = sorted(
        p.name for p in Path(sdp.search_paths[1]).glob("startup-x86*")
    ) if len(sdp.search_paths) > 1 else []
    return sdp


def find_qemu(project_binary: Optional[str] = None) -> str:
    for candidate in (project_binary, os.environ.get("QNXBOOT_QEMU"), "qemu-system-x86_64"):
        if not candidate:
            continue
        if "/" in candidate:
            if Path(candidate).is_file() and os.access(candidate, os.X_OK):
                return candidate
            continue
        found = shutil.which(candidate)
        if found:
            return found
    raise EnvironmentProblem(
        "qemu-system-x86_64 not found. Install QEMU (>= 6) or set QNXBOOT_QEMU=/path/to/qemu-system-x86_64."
    )


def qemu_version(qemu: str) -> str:
    try:
        out = subprocess.run([qemu, "--version"], capture_output=True, text=True, timeout=30)
        return (out.stdout or out.stderr).splitlines()[0].strip()
    except (OSError, subprocess.SubprocessError):
        return "unknown"


def find_qemu_share(explicit: Optional[str] = None) -> Optional[str]:
    """Directory holding bios-256k.bin, passed to QEMU as -L."""
    candidates = [explicit] if explicit else []
    candidates += [
        os.environ.get("QNXBOOT_QEMU_SHARE"),
        "/usr/share/qemu",
        "/usr/local/share/qemu",
        "/usr/share/seabios",
    ]
    for candidate in candidates:
        if candidate and (Path(candidate) / "bios-256k.bin").is_file():
            return str(candidate)
    return None


def shell_in_sdp(sdp: Sdp, command: str, cwd: Optional[Path] = None, timeout: int = 300) -> subprocess.CompletedProcess:
    """Run a shell command with the SDP environment sourced."""
    wrapped = f'source "{sdp.env_script}" >/dev/null 2>&1; {command}'
    return subprocess.run(
        ["bash", "-c", wrapped],
        cwd=str(cwd) if cwd else None,
        capture_output=True,
        text=True,
        timeout=timeout,
    )
