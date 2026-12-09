"""Prove critical assertions reject realistic defects, without editing the checkout."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]


def main():
    original = (ROOT / "scanner.py").read_text(encoding="utf-8")
    cases = [
        ("description mention becomes inventory", "tests.test_listing_evidence.InclusionContractTest.test_screenshot_history_is_not_inventory_or_damage",
         "def part_detail_lines(part, listing, key, require_inclusion=False):",
         "def part_detail_lines(part, listing, key, require_inclusion=False):\n    return detail_lines(listing, key)"),
        ("description exclusions ignored", "tests.test_listing_evidence.InclusionContractTest.test_description_exclusion_overrides_title_in_scanner_and_desk",
         "def part_excluded(part, listing):", "def part_excluded(part, listing):\n    return False"),
    ]
    with tempfile.TemporaryDirectory(prefix="pc-desk-mutation-") as folder:
        tmp = Path(folder)
        for label, test, before, after in cases:
            assert original.count(before) == 1
            path = tmp / "scanner.py"
            path.write_text(original.replace(before, after), encoding="utf-8")
            code = ("import importlib.util,sys,unittest; "
                    "spec=importlib.util.spec_from_file_location('scanner',sys.argv[1]); "
                    "m=importlib.util.module_from_spec(spec);sys.modules['scanner']=m;spec.loader.exec_module(m); "
                    "suite=unittest.defaultTestLoader.loadTestsFromName(sys.argv[2]); "
                    "r=unittest.TextTestRunner().run(suite);sys.exit(not r.wasSuccessful())")
            result = subprocess.run([sys.executable, "-B", "-c", code, str(path), test], cwd=ROOT,
                                    capture_output=True, text=True, timeout=30)
            assert result.returncode == 1 and "FAIL: test_" in result.stderr, (label, result.stdout, result.stderr)
            print(f"Detected mutation: {label}")
        (tmp / "tests").mkdir()
        (tmp / "static").mkdir()
        shutil.copyfile(ROOT / "tests/test_money_contracts.js", tmp / "tests/test_money_contracts.js")
        model = (ROOT / "static/desk-model.js").read_text(encoding="utf-8")
        before = "Math.floor((n + 1e-8) * 100) / 100"
        assert model.count(before) == 1
        (tmp / "static/desk-model.js").write_text(model.replace(before, "Math.ceil((n + 1e-8) * 100) / 100"), encoding="utf-8")
        result = subprocess.run(["node", str(tmp / "tests/test_money_contracts.js")], capture_output=True,
                                text=True, timeout=30)
        assert result.returncode == 1 and "AssertionError" in result.stderr, result.stderr
        print("Detected mutation: offer ceiling rounded up")
    assert (ROOT / "scanner.py").read_text(encoding="utf-8") == original
    print("3 targeted mutations detected; checkout unchanged.")


if __name__ == "__main__":
    main()
