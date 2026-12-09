"""Report assembly: JSON for machines, JUnit for CI, Markdown for humans."""

from __future__ import annotations

import json
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Dict, List, Optional

from . import __version__
from .build import BuildResult
from .diagnose import Finding
from .project import Project
from .runner import RunResult


def evaluate(project: Project, run: RunResult) -> tuple[List[Dict], List[str]]:
    """Apply the project's expectations and return (checks, failures)."""
    checks: List[Dict] = []
    failures: List[str] = []
    by_name = {r.name: r for r in run.records}

    for name in project.run.expect:
        record = by_name.get(name)
        if record is None:
            checks.append({"name": f"probe:{name}", "ok": False, "detail": "missing from console"})
            failures.append(f"probe '{name}' never reported")
            continue
        ok = record.status == "ok" or (record.status == "skip" and name in project.run.allow_skip)
        checks.append({"name": f"probe:{name}", "ok": ok, "detail": record.status})
        if not ok:
            failures.append(f"probe '{name}' reported {record.status}")

    for metric, maximum in project.run.metrics_max.items():
        value = _metric(run, metric)
        ok = value is not None and value <= maximum
        checks.append({"name": f"max:{metric}", "ok": ok, "detail": f"{value} <= {maximum}"})
        if not ok:
            failures.append(f"{metric}={value} exceeds {maximum}")

    for metric, minimum in project.run.metrics_min.items():
        value = _metric(run, metric)
        ok = value is not None and value >= minimum
        checks.append({"name": f"min:{metric}", "ok": ok, "detail": f"{value} >= {minimum}"})
        if not ok:
            failures.append(f"{metric}={value} below {minimum}")

    summary_ok = bool(run.summary and run.summary.status == "ok")
    checks.append({"name": "summary", "ok": summary_ok, "detail": run.status})
    if not summary_ok:
        failures.append(f"agent summary: {run.status}")
    return checks, failures


def _metric(run: RunResult, dotted: str) -> Optional[float]:
    probe, _, field = dotted.partition(".")
    for record in run.records:
        if record.name == probe and field in record.fields:
            try:
                return float(record.fields[field])
            except ValueError:
                return None
    return None


def build_report(
    project: Project,
    build: Optional[BuildResult],
    run: Optional[RunResult],
    checks: List[Dict],
    findings: List[Finding],
    extra: Optional[Dict] = None,
) -> Dict:
    records = [
        {
            "name": r.name,
            "status": r.status,
            "metrics": r.fields,
            "line": r.line,
        }
        for r in (run.records if run else [])
    ]
    passed = bool(run and run.ok and all(c["ok"] for c in checks) and not any(
        f.severity == "error" for f in findings
    ))
    report = {
        "schema": "qnxboot/report/1",
        "tool": {"name": "qnxboot", "version": __version__},
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "project": project.name,
        "result": "PASS" if passed else "FAIL",
        "build": build.manifest(project) if build else None,
        "boot": {
            "status": run.status if run else None,
            "elapsed_s": round(run.elapsed_s, 2) if run else None,
            "to_summary_ms": run.summary_ms if run else None,
            "timed_out": run.timed_out if run else None,
            "qemu": {"argv": run.cmd if run else None, "cpu": project.qemu.cpu, "smp": project.qemu.smp},
        },
        "probes": records,
        "checks": checks,
        "findings": [f.as_dict() for f in findings],
        "artifacts": {},
    }
    if extra:
        report.update(extra)
    return report


def write_json(report: Dict, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")


def write_junit(report: Dict, path: Path, suite_name: Optional[str] = None) -> None:
    suite = ET.Element(
        "testsuite",
        {
            "name": suite_name or f"qnxboot::{report['project']}",
            "tests": str(len(report["probes"]) + 1),
            "failures": str(sum(1 for c in report["checks"] if not c["ok"])),
            "errors": "0",
            "time": str(report["boot"].get("elapsed_s") or 0),
            "timestamp": report["generated_at"],
        },
    )
    props = ET.SubElement(suite, "properties")
    for key in ("ifs", "sha256", "cpu", "smp"):
        value = (
            report["build"].get(key) if report["build"] and key in report["build"]
            else report["boot"]["qemu"].get(key)
        )
        if value:
            ET.SubElement(props, "property", {"name": key, "value": str(value)})

    for probe in report["probes"]:
        case = ET.SubElement(
            suite,
            "testcase",
            {"classname": "qnxboot.probe", "name": probe["name"]},
        )
        if probe["status"] == "fail":
            failure = ET.SubElement(case, "failure", {"message": "probe failed"})
            failure.text = probe["line"]
        elif probe["status"] == "skip":
            ET.SubElement(case, "skipped", {"message": "skipped in this image"})
        output = ET.SubElement(case, "system-out")
        output.text = probe["line"]

    case = ET.SubElement(suite, "testcase", {"classname": "qnxboot", "name": "boot"})
    if report["result"] != "PASS":
        message = "; ".join(
            [f["title"] for f in report["findings"] if f["severity"] == "error"]
            or [c["name"] for c in report["checks"] if not c["ok"]]
            or ["boot did not pass"]
        )
        failure = ET.SubElement(case, "failure", {"message": message})
        failure.text = "\n".join(
            f"[{f['severity']}] {f['title']}\n  cause: {f['cause']}\n  fix: {f['fix']}"
            for f in report["findings"]
        )

    tree = ET.ElementTree(suite)
    path.parent.mkdir(parents=True, exist_ok=True)
    ET.indent(tree, space="  ")
    tree.write(path, encoding="utf-8", xml_declaration=True)


def to_markdown(report: Dict) -> str:
    lines: List[str] = []
    icon = "PASS" if report["result"] == "PASS" else "FAIL"
    lines.append(f"# qnxboot report - {report['project']}")
    lines.append("")
    boot = report["boot"]
    build = report.get("build") or {}
    lines.append(f"**{icon}**  |  boot `{boot['status']}`  |  "
                 f"image `{build.get('ifs', '?')}` "
                 f"({build.get('ifs_size', 0):,} B)  |  wall {boot['elapsed_s']} s")
    lines.append("")
    if build:
        lines.append(f"qcc {build.get('compile_ms')} ms, mkifs {build.get('mkifs_ms')} ms, "
                     f"sha256 `{build.get('sha256', '')[:16]}...`")
        lines.append("")
    lines.append("| probe | status | measurements |")
    lines.append("|---|---|---|")
    for probe in report["probes"]:
        metrics = ", ".join(f"{k}={v}" for k, v in probe["metrics"].items())
        lines.append(f"| `{probe['name']}` | {probe['status']} | {metrics} |")
    lines.append("")
    if report["findings"]:
        lines.append("## Findings")
        lines.append("")
        for finding in report["findings"]:
            lines.append(f"### [{finding['severity']}] {finding['title']}")
            lines.append(f"- cause: {finding['cause']}")
            lines.append(f"- fix: {finding['fix']}")
            if finding["evidence"]:
                lines.append("- evidence:")
                for item in finding["evidence"][:4]:
                    lines.append(f"  - `{item}`")
            lines.append("")
    return "\n".join(lines)
