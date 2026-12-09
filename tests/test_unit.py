"""Unit tests for the console parser and the diagnostics engine.

Run with:  python3 -m unittest discover -s tests -v
No QNX installation or QEMU is needed: every fixture under tests/fixtures was
captured from a real boot (or a real qcc/mkifs failure) and is replayed here.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from qnxbootkit.diagnose import diagnose  # noqa: E402
from qnxbootkit.report import build_report, evaluate, to_markdown, write_junit  # noqa: E402
from qnxbootkit.runner import parse_records, strip_ansi  # noqa: E402
from qnxbootkit.project import load_project  # noqa: E402

FIXTURES = Path(__file__).parent / "fixtures"


def read(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8", errors="replace")


def ids(findings) -> set:
    return {f.id for f in findings}


def errors(findings) -> list:
    return [f for f in findings if f.severity == "error"]


class ConsoleParsingTests(unittest.TestCase):
    def test_pass_log_has_all_probes_and_summary(self):
        records, summary, _ = parse_records(read("pass.log"))
        names = [r.name for r in records]
        self.assertEqual(
            names,
            ["boot", "uname", "smp", "clock", "ipc", "pthread", "mem", "ifs", "resmgr", "sched"],
        )
        self.assertIsNotNone(summary)
        self.assertEqual(summary.status, "ok")
        self.assertEqual(summary.fields["passed"], "10")
        self.assertEqual(summary.fields["failed"], "0")

    def test_metric_fields_are_parsed(self):
        records, _, _ = parse_records(read("pass.log"))
        ipc = next(r for r in records if r.name == "ipc")
        self.assertGreater(float(ipc.fields["rtt_us_avg"]), 0)
        smp = next(r for r in records if r.name == "smp")
        self.assertEqual(smp.fields["online"], "2")

    def test_ansi_is_stripped(self):
        raw = "\x1b[2J\x1b[10;35H QNXKIT 1 probe=boot status=ok\x1bc"
        self.assertEqual(strip_ansi(raw).strip(), "QNXKIT 1 probe=boot status=ok")

    def test_crlf_serial_output_is_tolerated(self):
        records, summary, _ = parse_records(read("pass.log").replace("\n", "\r\n"))
        self.assertEqual(len(records), 10)
        self.assertEqual(summary.status, "ok")


class DiagnoseRunTests(unittest.TestCase):
    def test_clean_boot_has_no_errors(self):
        findings = diagnose(read("pass.log"), context={"has_records": True, "has_summary": True})
        self.assertEqual(errors(findings), [])
        # the PCID and ACPI lines are explained as info, not as failures
        self.assertIn("qnxboot.pcid-warning", ids(findings))

    def test_silent_boot_points_at_cpu_model(self):
        findings = diagnose(read("boot-silent.log"), context={"has_records": False})
        self.assertIn("qnxboot.boot-silent", ids(findings))
        finding = next(f for f in findings if f.id == "qnxboot.boot-silent")
        self.assertIn("-cpu max", finding.fix)
        self.assertTrue(finding.evidence)

    def test_missing_library_names_the_library(self):
        findings = diagnose(read("missing-lib.log"), context={"has_records": False})
        self.assertIn("qnxboot.missing-library", ids(findings))
        finding = next(f for f in findings if f.id == "qnxboot.missing-library")
        self.assertIn("libgcc_s.so.1", " ".join(finding.evidence))

    def test_missing_startup_script(self):
        findings = diagnose(read("no-startup-script.log"), context={"has_records": False})
        self.assertIn("qnxboot.no-startup-script", ids(findings))
        self.assertIn("qnxboot.kernel-fault", ids(findings))

    def test_disk_ipl_stall(self):
        findings = diagnose(read("ipl-stall.log"), context={"has_records": False})
        self.assertIn("qnxboot.ipl-disk", ids(findings))

    def test_skipped_probe_is_reported(self):
        findings = diagnose(
            read("pass.log"),
            context={"has_records": True, "has_summary": True, "skipped": ["resmgr"]},
        )
        self.assertIn("qnxboot.skipped-probes", ids(findings))

    def test_smp_mismatch(self):
        findings = diagnose(
            read("pass.log"),
            context={
                "has_records": True,
                "has_summary": True,
                "requested_smp": 4,
                "records": {"smp": {"online": "2"}},
            },
        )
        self.assertIn("qnxboot.smp-mismatch", ids(findings))


class DiagnoseBuildTests(unittest.TestCase):
    def test_license_failure(self):
        findings = diagnose(read("build-license.log"), kind="build")
        self.assertIn("qnxboot.license", ids(findings))
        self.assertIn("addLicenseKey", next(f for f in findings if f.id == "qnxboot.license").fix)

    def test_compile_error(self):
        findings = diagnose(read("build-compile-error.log"), kind="build")
        self.assertIn("qnxboot.compile-error", ids(findings))
        self.assertTrue(any("error:" in line for line in findings[0].evidence))

    def test_run_rules_do_not_fire_on_build_logs(self):
        findings = diagnose(read("build-compile-error.log"), kind="build")
        self.assertNotIn("qnxboot.boot-silent", ids(findings))


class ReportTests(unittest.TestCase):
    def setUp(self):
        self.project = load_project(ROOT / "examples" / "selfcheck")
        self.records, self.summary, _ = parse_records(read("pass.log"))

    def test_evaluate_accepts_a_good_boot(self):
        from qnxbootkit.runner import RunResult

        result = RunResult(
            ok=True,
            records=self.records,
            summary=self.summary,
            text=read("pass.log"),
            exit_code=0,
            elapsed_s=1.5,
            cmd=["qemu-system-x86_64"],
        )
        checks, failures = evaluate(self.project, result)
        self.assertEqual(failures, [])
        self.assertTrue(all(c["ok"] for c in checks))

    def test_report_json_and_junit(self):
        from qnxbootkit.runner import RunResult

        result = RunResult(
            ok=True,
            records=self.records,
            summary=self.summary,
            text=read("pass.log"),
            exit_code=0,
            elapsed_s=1.5,
            cmd=["qemu-system-x86_64"],
            summary_ms=900.0,
        )
        checks, _ = evaluate(self.project, result)
        report = build_report(self.project, None, result, checks, [])
        self.assertEqual(report["result"], "PASS")
        self.assertEqual(len(report["probes"]), 10)
        self.assertIn("PASS", to_markdown(report))

        junit = ROOT / "build" / "test-junit.xml"
        write_junit(report, junit)
        import xml.etree.ElementTree as ET

        tree = ET.parse(junit)
        self.assertEqual(tree.getroot().tag, "testsuite")
        self.assertEqual(tree.getroot().get("failures"), "0")


if __name__ == "__main__":
    unittest.main()
