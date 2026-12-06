"""
Copyright (c) Contributors to the Open 3D Engine Project.
For complete copyright and license terms please see the LICENSE at the root of this distribution.

SPDX-License-Identifier: Apache-2.0 OR MIT
"""

"""Fork-only evidence gate for actual Windows O3DE Editor tests."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
BASE = "b0c6bb95e3e76e09c49c6df1ffa45613e0cdc1df"
FIX = "24c86d73e8ad521d0c6c1d146b0ac234a36fd6de"
EDITOR_TESTS = "AutomatedTesting/Gem/PythonTests/editor"
EXPECTED = {
    "test_EditorWorkflow_GamePreviewModesDoNotLeak": "Failed: Cancelled fullscreen request does not leak",
    "test_EditorWorkflow_Issue1367SplitLayout": "Failed: Rejected fullscreen request does not leak after layout change",
    "test_EditorWorkflow_Issue1367SimulationTransition": None,
    "test_EditorWorkflow_EditorCameraReturnsToOriginalPositionWhenLeavingGameMode": None,
    "test_EditorWorkflow_EditorCameraReturnsToOriginalPositionWhenLeavingFullscreenGameMode": None,
}
RESULTS = ROOT / "issue-1367-results"


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT, text=True).strip()


def native_paths():
    paths = git("diff", "--name-only", BASE, FIX, "--", "Code/Editor").splitlines()
    if len(paths) != 9:
        raise RuntimeError(f"Expected nine production files, found {paths}")
    return paths


def verify_source(phase):
    expected = BASE if phase == "baseline" else FIX
    for path in native_paths():
        if git("hash-object", path) != git("rev-parse", f"{expected}:{path}"):
            raise RuntimeError(f"{phase}: unexpected source blob: {path}")
    # Never replace the regression with an easier test on the baseline.
    for path in git("diff", "--name-only", BASE, FIX, "--", EDITOR_TESTS).splitlines():
        if git("hash-object", path) != git("rev-parse", f"{FIX}:{path}"):
            raise RuntimeError(f"Unexpected regression test blob: {path}")


def provenance():
    subprocess.run(["git", "merge-base", "--is-ancestor", BASE, FIX], cwd=ROOT, check=True)
    subprocess.run(["git", "merge-base", "--is-ancestor", FIX, "HEAD"], cwd=ROOT, check=True)
    subprocess.run(["git", "diff", "--check", BASE, "HEAD"], cwd=ROOT, check=True)
    allowed = {".github/workflows/issue-1367-verification.yml", "scripts/verify-issue-1367.py",
               f"{EDITOR_TESTS}/TestSuite_Issue1367Verification.py",
               f"{EDITOR_TESTS}/EditorScripts/EditorWorkflow_Issue1367SplitLayout.py",
               f"{EDITOR_TESTS}/EditorScripts/EditorWorkflow_Issue1367SimulationTransition.py"}
    changed = set(git("diff", "--name-only", FIX, "HEAD").splitlines())
    if changed != allowed:
        raise RuntimeError(f"Unexpected verification-only changes: {changed ^ allowed}")
    verify_source("fixed")
    remaining = subprocess.run(["git", "grep", "-n", "ed_previewGameInFullscreen_once", "HEAD", "--", "Code"],
                               cwd=ROOT, capture_output=True, text=True)
    if remaining.returncode != 1:
        raise RuntimeError(f"Expected no old CVar in Code: {remaining.stdout} {remaining.stderr}")
    print(f"Verified fixed production blobs and regression test provenance: {git('rev-parse', 'HEAD')}")


def restore_baseline():
    verify_source("fixed")
    subprocess.run(["git", "restore", f"--source={BASE}", "--", *native_paths()], cwd=ROOT, check=True)
    verify_source("baseline")


def run_tests(phase, build_dir):
    verify_source(phase)
    output = RESULTS / phase
    output.mkdir(parents=True, exist_ok=False)
    report = output / "pytest.xml"
    log = output / "pytest.log"
    command = [
        sys.executable, "-B", "-m", "pytest", "-v", "--tb=short",
        "--show-capture=all", "-c", str(ROOT / "pytest.ini"),
        "--build-directory", str(Path(build_dir).resolve()),
        "--output-path", str(output / "editor-artifacts"),
        f"--junitxml={report}", "-o", "junit_logging=all",
        "-m", "not REQUIRES_gpu", "-k", " or ".join(EXPECTED),
        str(ROOT / EDITOR_TESTS / "TestSuite_Main.py"),
        str(ROOT / EDITOR_TESTS / "TestSuite_Issue1367Verification.py"),
    ]
    print(f"Running {phase} with {command}", flush=True)
    with log.open("w", encoding="utf-8") as stream:
        completed = subprocess.run(command, cwd=ROOT, stdout=stream, stderr=subprocess.STDOUT)
    print(log.read_text(encoding="utf-8", errors="replace"), flush=True)
    expected_exit = 0 if phase == "fixed" else 1
    if completed.returncode != expected_exit or not report.is_file():
        raise RuntimeError(f"{phase}: expected pytest exit {expected_exit} and JUnit XML, got {completed.returncode}")
    cases = ET.parse(report).findall(".//testcase")
    seen = set()
    outcomes = {}
    for case in cases:
        name = case.attrib["name"].split("[", 1)[0]
        if name not in EXPECTED or name in seen:
            raise RuntimeError(f"Unexpected/duplicate test identity: {name}")
        seen.add(name)
        if case.find("skipped") is not None or case.find("error") is not None:
            raise RuntimeError(f"{phase}: {name} skipped or errored")
        failures = case.findall("failure")
        marker = EXPECTED[name] if phase == "baseline" else None
        if marker is None:
            if failures:
                raise RuntimeError(f"{phase}: control/fixed test failed: {name}")
            outcomes[name] = "passed"
        else:
            if len(failures) != 1:
                raise RuntimeError(f"{phase}: expected exactly one regression failure: {name}")
            failure = (failures[0].attrib.get("message", "") + "\n" + (failures[0].text or ""))
            if "Test FAILED" not in failure or "[FAILED ] Failure: " + marker not in failure:
                raise RuntimeError(f"{phase}: not the expected normal assertion failure: {name}")
            outcomes[name] = "expected_regression_reproduced"
    if seen != set(EXPECTED):
        raise RuntimeError(f"{phase}: missing cases: {set(EXPECTED) - seen}")
    (output / "evidence.json").write_text(json.dumps({
        "phase": phase, "verification_commit": git("rev-parse", "HEAD"),
        "production_commit": FIX if phase == "fixed" else BASE,
        "pytest_exit": completed.returncode, "tests": outcomes,
    }, indent=2) + "\n", encoding="utf-8")
    print(f"PASS: {phase} evidence gate: {outcomes}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("phase", choices=["provenance", "restore-baseline", "fixed", "baseline"])
    parser.add_argument("--build-dir", default="build/verify-1367/bin/profile")
    args = parser.parse_args()
    if args.phase == "provenance":
        provenance()
    elif args.phase == "restore-baseline":
        restore_baseline()
    else:
        run_tests(args.phase, args.build_dir)
