"""qnxboot command line interface."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
from pathlib import Path
from typing import Dict, List, Optional

from . import __version__
from .build import build as build_project
from .diagnose import diagnose
from .env import EnvironmentProblem, find_qemu, find_qemu_share, load_sdp, qemu_version
from .project import Project, ProjectError, load_project
from .report import build_report, evaluate, to_markdown, write_json, write_junit
from .runner import RunResult, run as run_qemu

EXIT_OK = 0
EXIT_TEST_FAILED = 1
EXIT_ENV = 2
EXIT_BUILD = 3


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="qnxboot",
        description="Boot-level smoke tests and diagnostics for QNX 8.0 images.",
        epilog="Docs: docs/CODELAB.md (tutorial) and docs/DIAGNOSTICS.md (failure signatures).",
    )
    parser.add_argument("--version", action="version", version=f"qnxboot {__version__}")
    parser.add_argument("-p", "--project", help="project directory (default: search upward)")
    sub = parser.add_subparsers(dest="command", required=True)

    p_env = sub.add_parser("env", help="show the QNX SDP / QEMU environment")
    p_env.add_argument("--sdp-env")
    p_env.add_argument("--json", action="store_true")

    p_new = sub.add_parser("new", help="create a project from a template")
    p_new.add_argument("directory")
    p_new.add_argument("--template", default="hello")
    p_new.add_argument("--force", action="store_true")

    p_build = sub.add_parser("build", help="compile with qcc and pack an IFS with mkifs")
    p_build.add_argument("--sdp-env")
    p_build.add_argument("--json", action="store_true")

    p_run = sub.add_parser("run", help="boot the IFS in QEMU and capture the serial console")
    p_run.add_argument("--sdp-env")
    p_run.add_argument("--cpu", help="override qemu -cpu (default: project setting)")
    p_run.add_argument("--smp", type=int, help="override qemu -smp")
    p_run.add_argument("--memory-mb", type=int)
    p_run.add_argument("--qemu")
    p_run.add_argument("--qemu-share")
    p_run.add_argument("--timeout", type=float)
    p_run.add_argument("--log", help="write the raw console to this path")
    p_run.add_argument("--only", action="append", help="expect/print only this probe (repeatable)")
    p_run.add_argument("--json", action="store_true")

    p_test = sub.add_parser("test", help="build + boot + evaluate + report (CI entry point)")
    p_test.add_argument("--sdp-env")
    p_test.add_argument("--cpu")
    p_test.add_argument("--smp", type=int)
    p_test.add_argument("--qemu")
    p_test.add_argument("--qemu-share")
    p_test.add_argument("--timeout", type=float)
    p_test.add_argument("--log", default=None)
    p_test.add_argument("--junit", default=None)
    p_test.add_argument("--json-out", default=None)
    p_test.add_argument("--md", default=None)
    p_test.add_argument("--quiet", action="store_true")
    p_test.add_argument("--json", action="store_true")

    p_diag = sub.add_parser("diagnose", help="explain a serial or build log")
    p_diag.add_argument("log")
    p_diag.add_argument("--kind", choices=["run", "build"], default="run")
    p_diag.add_argument("--json", action="store_true")

    p_matrix = sub.add_parser("matrix", help="boot the same image with several vCPU counts")
    p_matrix.add_argument("--smp", default="1,2,4")
    p_matrix.add_argument("--sdp-env")
    p_matrix.add_argument("--qemu")
    p_matrix.add_argument("--qemu-share")
    p_matrix.add_argument("--out", default=None)
    p_matrix.add_argument("--json", action="store_true")

    p_report = sub.add_parser("report", help="print a saved report.json as Markdown")
    p_report.add_argument("report")

    args = parser.parse_args(argv)

    try:
        if args.command == "env":
            return cmd_env(args)
        if args.command == "new":
            return cmd_new(args)
        if args.command == "diagnose":
            return cmd_diagnose(args)
        if args.command == "report":
            return cmd_report(args)
        if args.command == "build":
            return cmd_build(args)
        if args.command == "run":
            return cmd_run(args)
        if args.command == "test":
            return cmd_test(args)
        if args.command == "matrix":
            return cmd_matrix(args)
    except EnvironmentProblem as exc:
        print(f"qnxboot: environment problem\n{exc}", file=sys.stderr)
        return EXIT_ENV
    except ProjectError as exc:
        print(f"qnxboot: {exc}", file=sys.stderr)
        return EXIT_ENV
    except KeyboardInterrupt:
        print("qnxboot: interrupted", file=sys.stderr)
        return 130
    return EXIT_ENV


# --------------------------------------------------------------------- env
def cmd_env(args) -> int:
    sdp = load_sdp(args.sdp_env)
    qemu = find_qemu()
    share = find_qemu_share()
    license_file = Path(os.path.expanduser("~/.qnx/license/licenses"))
    data = {
        "sdp": sdp.describe(),
        "qemu": {"binary": qemu, "version": qemu_version(qemu), "share": share},
        "license": {"path": str(license_file), "present": license_file.is_file()},
    }
    if args.json:
        print(json.dumps(data, indent=2))
        return EXIT_OK

    print(f"qnxboot {__version__}")
    print(f"  SDP          {sdp.root}")
    print(f"  env script   {sdp.env_script}")
    print(f"  toolchain    {sdp.version or 'unknown'}")
    print(f"  mkifs        {sdp.mkifs}")
    print(f"  target       {sdp.target}")
    print(f"  search       {':'.join(sdp.search_paths)}")
    print(f"  bootfiles    {', '.join(sdp.bootfiles) or 'NOT FOUND (install target.base.bootfiles)'}")
    print(f"  license      {license_file} {'ok' if license_file.is_file() else 'MISSING'}")
    print(f"  qemu         {qemu}")
    print(f"  qemu version {qemu_version(qemu)}")
    print(f"  qemu share   {share or 'not found (pass --qemu-share)'}")
    problems = []
    if not sdp.bootfiles:
        problems.append("no startup-x86* in the search path: mkifs will fail")
    if not license_file.is_file():
        problems.append("no $HOME/.qnx/license/licenses: qcc will refuse to compile")
    if not share:
        problems.append("no bios-256k.bin found: QEMU needs -L <dir>")
    for problem in problems:
        print(f"  ! {problem}")
    return EXIT_OK if not problems else EXIT_ENV


# --------------------------------------------------------------------- new
def cmd_new(args) -> int:
    destination = Path(args.directory)
    template = Path(__file__).parent / "templates" / args.template
    if not template.is_dir():
        available = ", ".join(sorted(p.name for p in (Path(__file__).parent / "templates").iterdir()))
        print(f"qnxboot: unknown template '{args.template}' (available: {available})", file=sys.stderr)
        return EXIT_ENV
    if destination.exists() and any(destination.iterdir()) and not args.force:
        print(f"qnxboot: {destination} is not empty (use --force)", file=sys.stderr)
        return EXIT_ENV
    destination.mkdir(parents=True, exist_ok=True)
    for source in template.rglob("*"):
        if source.is_dir():
            continue
        target = destination / source.relative_to(template)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
    # rename the config name field to the project directory
    cfg_path = destination / "qnxboot.json"
    if cfg_path.is_file():
        cfg = json.loads(cfg_path.read_text())
        cfg["name"] = destination.name
        cfg["app"] = cfg.get("app", destination.name)
        cfg_path.write_text(json.dumps(cfg, indent=2) + "\n")
    print(f"created {destination} (template: {args.template})")
    print(f"  next: qnxboot -p {destination} test")
    return EXIT_OK


# ---------------------------------------------------------------- diagnose
def cmd_diagnose(args) -> int:
    path = Path(args.log)
    if not path.is_file():
        print(f"qnxboot: {path} not found", file=sys.stderr)
        return EXIT_ENV
    text = path.read_text(encoding="utf-8", errors="replace")
    has_records = "QNXKIT 1 probe=" in text
    findings = diagnose(
        text,
        kind=args.kind,
        context={"has_records": has_records, "has_summary": "QNXKIT 1 summary" in text},
    )
    if args.json:
        print(json.dumps([f.as_dict() for f in findings], indent=2))
    else:
        if not findings:
            print("no known failure signature matched")
        for finding in findings:
            print(f"[{finding.severity}] {finding.title}  ({finding.id})")
            print(f"  cause: {finding.cause}")
            print(f"  fix:   {finding.fix}")
            for line in finding.evidence[:4]:
                print(f"  > {line}")
            print()
    return EXIT_OK if not any(f.severity == "error" for f in findings) else EXIT_TEST_FAILED


# ------------------------------------------------------------------ report
def cmd_report(args) -> int:
    path = Path(args.report)
    if not path.is_file():
        print(f"qnxboot: {path} not found", file=sys.stderr)
        return EXIT_ENV
    print(to_markdown(json.loads(path.read_text(encoding="utf-8"))))
    return EXIT_OK


# ------------------------------------------------------------------- build
def cmd_build(args) -> int:
    project = load_project(Path(args.project) if args.project else None)
    sdp = load_sdp(args.sdp_env, project.sdp_env)
    result = build_project(project, sdp)
    payload = result.manifest(project)
    if args.json:
        print(json.dumps(payload, indent=2))
    if not result.ok:
        print(f"BUILD FAILED ({result.stage})", file=sys.stderr)
        findings = diagnose(result.log, kind="build", context={})
        for finding in findings:
            print(f"[{finding.severity}] {finding.title}", file=sys.stderr)
            print(f"  fix: {finding.fix}", file=sys.stderr)
            for line in finding.evidence[:4]:
                print(f"  > {line}", file=sys.stderr)
        return EXIT_BUILD
    print(f"built {project.rel(result.ifs)}  {result.ifs_size:,} B  sha256 {result.sha256[:16]}...")
    print(f"  qcc {result.compile_ms:.0f} ms, mkifs {result.mkifs_ms:.0f} ms")
    return EXIT_OK


# --------------------------------------------------------------------- run
def _apply_overrides(project: Project, args) -> None:
    if getattr(args, "cpu", None):
        project.qemu.cpu = args.cpu
    if getattr(args, "smp", None):
        project.qemu.smp = args.smp
    if getattr(args, "memory_mb", None):
        project.qemu.memory_mb = args.memory_mb
    if getattr(args, "qemu", None):
        project.qemu.binary = args.qemu
    if getattr(args, "qemu_share", None):
        project.qemu.share = args.qemu_share
    if getattr(args, "timeout", None):
        project.run.timeout_s = args.timeout


def _run_project(project: Project, log_path: Optional[Path]) -> RunResult:
    qemu = find_qemu(project.qemu.binary)
    share = find_qemu_share(project.qemu.share)
    argv = project.qemu.argv(qemu, project.ifs.resolve(), share)
    return run_qemu(
        argv,
        timeout_s=project.run.timeout_s,
        env=project.raw.get("qemu", {}).get("env"),
        cwd=project.root,
        log_path=log_path,
    )


def cmd_run(args) -> int:
    project = load_project(Path(args.project) if args.project else None)
    if not project.ifs.is_file():
        print(f"qnxboot: {project.rel(project.ifs)} not found; run `qnxboot build` first", file=sys.stderr)
        return EXIT_BUILD
    _apply_overrides(project, args)
    log_path = Path(args.log) if args.log else project.build_dir / "serial.log"
    result = _run_project(project, log_path)

    records = result.records
    if args.only:
        wanted = set(args.only)
        records = [r for r in records if r.name in wanted]

    if args.json:
        print(json.dumps(
            {
                "status": result.status,
                "elapsed_s": round(result.elapsed_s, 2),
                "summary_ms": result.summary_ms,
                "probes": [{"name": r.name, "status": r.status, "metrics": r.fields} for r in records],
            },
            indent=2,
        ))
    else:
        for record in records:
            metrics = " ".join(f"{k}={v}" for k, v in record.fields.items())
            print(f"{record.name:10s} {record.status:5s} {metrics}")
        print(f"boot {result.status} in {result.elapsed_s:.2f} s  (console: {log_path})")

    if not result.ok:
        findings = diagnose(
            result.text,
            kind="run",
            context={
                "has_records": bool(result.records),
                "has_summary": result.summary is not None,
                "requested_smp": project.qemu.smp,
                "records": {r.name: r.fields for r in result.records},
            },
        )
        for finding in findings:
            if finding.severity == "info":
                continue
            print(f"[{finding.severity}] {finding.title}", file=sys.stderr)
            print(f"  cause: {finding.cause}", file=sys.stderr)
            print(f"  fix:   {finding.fix}", file=sys.stderr)
        return EXIT_TEST_FAILED
    return EXIT_OK


# -------------------------------------------------------------------- test
def cmd_test(args) -> int:
    project = load_project(Path(args.project) if args.project else None)
    _apply_overrides(project, args)
    sdp = load_sdp(args.sdp_env, project.sdp_env)

    build = build_project(project, sdp)
    if not build.ok:
        report = build_report(
            project,
            build,
            None,
            [{"name": "build", "ok": False, "detail": build.stage}],
            diagnose(build.log, kind="build", context={}),
        )
        write_json(report, Path(args.json_out) if args.json_out else project.report_path)
        print(f"BUILD FAILED ({build.stage}) - see {project.rel(project.build_dir / 'mkifs.log')}",
              file=sys.stderr)
        for finding in report["findings"]:
            print(f"[{finding['severity']}] {finding['title']}\n  fix: {finding['fix']}", file=sys.stderr)
        return EXIT_BUILD

    log_path = Path(args.log) if args.log else project.build_dir / "serial.log"
    result = _run_project(project, log_path)
    checks, failures = evaluate(project, result)
    findings = diagnose(
        result.text,
        kind="run",
        context={
            "has_records": bool(result.records),
            "has_summary": result.summary is not None,
            "requested_smp": project.qemu.smp,
            "records": {r.name: r.fields for r in result.records},
            "skipped": [r.name for r in result.records if r.status == "skip"],
        },
    )
    report = build_report(project, build, result, checks, findings)
    report["artifacts"] = {
        "serial_log": project.rel(log_path),
        "buildfile": project.rel(build.buildfile),
        "ifs": project.rel(project.ifs),
    }

    json_path = Path(args.json_out) if args.json_out else project.report_path
    write_json(report, json_path)
    md_path = Path(args.md) if args.md else project.build_dir / "report.md"
    md_path.write_text(to_markdown(report), encoding="utf-8")
    junit_path = Path(args.junit) if args.junit else project.build_dir / "junit.xml"
    write_junit(report, junit_path)

    if args.json:
        print(json.dumps(report, indent=2))
    elif not args.quiet:
        print(to_markdown(report))
        print(f"artifacts: {project.rel(json_path)}, {project.rel(md_path)}, {project.rel(junit_path)}")

    if report["result"] != "PASS":
        for failure in failures:
            print(f"FAILED: {failure}", file=sys.stderr)
        return EXIT_TEST_FAILED
    return EXIT_OK


# ------------------------------------------------------------------ matrix
def cmd_matrix(args) -> int:
    project = load_project(Path(args.project) if args.project else None)
    sdp = load_sdp(args.sdp_env, project.sdp_env)
    _apply_overrides(project, args)
    build = build_project(project, sdp)
    if not build.ok:
        print(f"BUILD FAILED ({build.stage})", file=sys.stderr)
        return EXIT_BUILD

    smp_values = [int(v) for v in str(args.smp).split(",") if v.strip()]
    rows: List[Dict] = []
    for smp in smp_values:
        project.qemu.smp = smp
        log_path = project.build_dir / f"serial-smp{smp}.log"
        result = _run_project(project, log_path)
        checks, failures = evaluate(project, result)
        report = build_report(project, build, result, checks, diagnose(
            result.text,
            kind="run",
            context={
                "has_records": bool(result.records),
                "has_summary": result.summary is not None,
                "requested_smp": smp,
                "records": {r.name: r.fields for r in result.records},
            },
        ))
        ipc_rec = next((r for r in result.records if r.name == "ipc"), None)
        smp_rec = next((r for r in result.records if r.name == "smp"), None)
        try:
            ipc = float(ipc_rec.fields.get("rtt_us_avg", 0)) if ipc_rec else 0.0
        except ValueError:
            ipc = 0.0
        try:
            online = int(smp_rec.fields.get("online", 0)) if smp_rec else 0
        except ValueError:
            online = 0
        rows.append(
            {
                "smp_requested": smp,
                "smp_online": online,
                "result": report["result"],
                "boot_s": round(result.elapsed_s, 2),
                "to_summary_ms": result.summary_ms,
                "ipc_rtt_us_avg": ipc,
                "log": project.rel(log_path),
            }
        )

    out = Path(args.out) if args.out else project.build_dir / "matrix.md"
    lines = [
        f"# qnxboot matrix - {project.name}",
        "",
        "| vCPUs requested | online | result | boot s | to summary ms | IPC RTT us |",
        "|---|---|---|---|---|---|",
    ]
    for row in rows:
        lines.append(
            f"| {row['smp_requested']} | {row['smp_online']} | {row['result']} | "
            f"{row['boot_s']} | {row['to_summary_ms']} | {row['ipc_rtt_us_avg']} |"
        )
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    csv_path = out.with_suffix(".csv")
    csv_path.write_text(
        "smp_requested,smp_online,result,boot_s,to_summary_ms,ipc_rtt_us_avg\n"
        + "\n".join(
            f"{r['smp_requested']},{r['smp_online']},{r['result']},{r['boot_s']},{r['to_summary_ms']},{r['ipc_rtt_us_avg']}"
            for r in rows
        )
        + "\n",
        encoding="utf-8",
    )

    if args.json:
        print(json.dumps(rows, indent=2))
    else:
        print("\n".join(lines))
        print(f"artifacts: {out}, {csv_path}")
    return EXIT_OK if all(r["result"] == "PASS" for r in rows) else EXIT_TEST_FAILED


if __name__ == "__main__":
    sys.exit(main())
