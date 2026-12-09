"""Project file (`qnxboot.json`) loading and defaults."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional


DEFAULT_CONFIG = "qnxboot.json"


class ProjectError(RuntimeError):
    pass


@dataclass
class QemuConfig:
    cpu: str = "max"
    memory_mb: int = 1024
    smp: int = 2
    binary: Optional[str] = None
    share: Optional[str] = None
    extra_args: List[str] = field(default_factory=list)

    def argv(self, qemu: str, ifs: Path, share: Optional[str]) -> List[str]:
        args = [qemu]
        if share:
            args += ["-L", share]
        args += [
            "-cpu", self.cpu,
            "-m", str(self.memory_mb),
            "-smp", str(self.smp),
            "-nographic",
            "-no-reboot",
            "-kernel", str(ifs),
        ]
        args += list(self.extra_args)
        return args


@dataclass
class RunConfig:
    timeout_s: float = 45.0
    expect: List[str] = field(default_factory=list)
    allow_skip: List[str] = field(default_factory=list)
    metrics_max: Dict[str, float] = field(default_factory=dict)
    metrics_min: Dict[str, float] = field(default_factory=dict)


@dataclass
class Project:
    root: Path
    name: str
    app: str
    sources: List[Path]
    cc_flags: List[str]
    buildfile_in: Optional[Path]
    ifs: Path
    sdp_env: Optional[str]
    qemu: QemuConfig
    run: RunConfig
    raw: Dict[str, Any] = field(default_factory=dict)

    @property
    def build_dir(self) -> Path:
        return self.root / "build"

    @property
    def report_path(self) -> Path:
        return self.build_dir / "report.json"

    def rel(self, path: Path) -> str:
        try:
            return str(path.relative_to(self.root))
        except ValueError:
            return str(path)


def find_project(start: Path) -> Path:
    start = start.resolve()
    for candidate in [start, *start.parents]:
        if (candidate / DEFAULT_CONFIG).is_file():
            return candidate
    raise ProjectError(
        f"No {DEFAULT_CONFIG} found in {start} or any parent directory.\n"
        "Run `qnxboot new <dir>` to create a project."
    )


def load_project(path: Optional[Path] = None) -> Project:
    root = Path(path).resolve() if path else find_project(Path.cwd())
    if root.is_file():
        root = root.parent
    cfg_path = root / DEFAULT_CONFIG
    if not cfg_path.is_file():
        raise ProjectError(f"{cfg_path} not found")

    try:
        raw = json.loads(cfg_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ProjectError(f"{cfg_path}: invalid JSON ({exc})") from exc

    name = raw.get("name") or root.name
    app = raw.get("app") or name
    sources = [root / s for s in raw.get("sources", [])]
    if not sources:
        auto = sorted((root / "src").glob("*.c"))
        sources = auto
    if not sources:
        raise ProjectError(f"{cfg_path}: no sources listed and no src/*.c found")

    buildfile = raw.get("buildfile")
    buildfile_in = root / buildfile if buildfile else (
        root / "buildfile.in" if (root / "buildfile.in").is_file() else None
    )

    q = raw.get("qemu", {})
    r = raw.get("run", {})
    qemu = QemuConfig(
        cpu=q.get("cpu", "max"),
        memory_mb=int(q.get("memory_mb", 1024)),
        smp=int(q.get("smp", 2)),
        binary=q.get("binary"),
        share=q.get("share"),
        extra_args=list(q.get("extra_args", [])),
    )
    run = RunConfig(
        timeout_s=float(r.get("timeout_s", 45)),
        expect=list(r.get("expect", [])),
        allow_skip=list(r.get("allow_skip", [])),
        metrics_max={k: float(v) for k, v in (r.get("metrics_max") or {}).items()},
        metrics_min={k: float(v) for k, v in (r.get("metrics_min") or {}).items()},
    )

    ifs_value = raw.get("ifs", f"build/{app}.ifs")
    return Project(
        root=root,
        name=name,
        app=app,
        sources=sources,
        cc_flags=list(raw.get("cc_flags", ["-static", "-O2"])),
        buildfile_in=buildfile_in,
        ifs=root / ifs_value,
        sdp_env=raw.get("sdp_env") or raw.get("sdp", {}).get("env"),
        qemu=qemu,
        run=run,
        raw=raw,
    )
