import argparse, sys, unittest
from pathlib import Path
from c6_checks import ROOT, require, write, audit_tree


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--output", required=True, type=Path)
    p.add_argument("--fix-only", action="store_true")
    a = p.parse_args()
    out = a.output.resolve()
    require(not out.is_relative_to(ROOT), "external output required")
    out.mkdir(parents=True, exist_ok=False)
    suite = unittest.defaultTestLoader.discover(
        str(ROOT / "tests/unit"),
        pattern="test_balanced_soak_fixture.py" if a.fix_only else "test_reliability_checks.py",
    )
    r = unittest.TextTestRunner(verbosity=2).run(suite)
    ok = r.wasSuccessful() and r.testsRun == (12 if a.fix_only else 22) and not r.skipped
    architecture = audit_tree(ROOT) if a.fix_only else {"status": "NOT_RUN"}
    if a.fix_only:
        write(out / "static-audit.json", architecture)
        ok = ok and architecture["status"] == "PASS"
    write(
        out / "unit_report.json",
        {
            "status": "PASS" if ok else "FAIL",
            "tests": r.testsRun,
            "failures": len(r.failures) + len(r.errors),
            "skipped": len(r.skipped),
            "architecture": architecture["status"],
        },
    )
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
