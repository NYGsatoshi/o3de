# Copyright (c) Contributors to the Open 3D Engine Project.
# SPDX-License-Identifier: Apache-2.0 OR MIT
"""Run the actual AzTestRunner suite and verify all three new cases executed."""
import argparse
import json
from pathlib import Path
import subprocess
import xml.etree.ElementTree as ET

def main():
    p = argparse.ArgumentParser()
    p.add_argument("--build", type=Path, required=True)
    p.add_argument("--evidence", type=Path, required=True)
    args = p.parse_args()
    build = args.build.resolve()
    evidence = args.evidence.resolve()
    evidence.mkdir(parents=True, exist_ok=True)
    listing = subprocess.run(
        ["ctest", "--test-dir", str(build), "-C", "profile", "--show-only=json-v1", "-R", "AssetProcessor.Tests"],
        check=True, capture_output=True, text=True,
    )
    (evidence / "ctest-discovery.json").write_text(listing.stdout, encoding="utf-8")
    candidates = [
        t for t in json.loads(listing.stdout)["tests"]
        if t["name"].endswith("AssetProcessor.Tests")
        and "AzRunUnitTests" in t.get("command", [])
    ]
    if len(candidates) != 1:
        raise RuntimeError(f"Expected exactly one main AssetProcessor test, found {[t['name'] for t in candidates]}")
    t = candidates[0]
    command = [arg for arg in t["command"] if not arg.startswith(("--gtest_filter=", "--gtest_output="))]
    xml = evidence / "modtime-scanning.xml"
    command += ["--gtest_filter=ModtimeScanningTest.*", f"--gtest_output=xml:{xml}"]
    props = {prop["name"]: prop["value"] for prop in t.get("properties", [])}
    import os
    env = os.environ.copy()
    for assignment in props.get("ENVIRONMENT", []):
        key, value = assignment.split("=", 1)
        env[key] = value
    cwd = props.get("WORKING_DIRECTORY") or str(Path(command[0]).parent)
    print("Executing", json.dumps(command), flush=True)
    result = subprocess.run(command, cwd=cwd, env=env)
    if result.returncode:
        raise SystemExit(result.returncode)
    root = ET.parse(xml).getroot()
    cases = {
        (case.get("classname"), case.get("name")): case
        for case in root.iter("testcase")
    }
    expected = {
        "VerifyCachedProducts_IntactCache_SkipsAnalysis",
        "VerifyCachedProducts_MissingProduct_OnlyAffectedJobRuns",
        "VerifyCachedProducts_Disabled_PreservesLegacySkipping",
    }
    for name in expected:
        case = cases.get(("ModtimeScanningTest", name))
        if case is None or case.find("failure") is not None or case.find("skipped") is not None:
            raise RuntimeError(f"Required test did not pass: {name}")
    print(f"Verified three new cases and {len(cases)} total test cases.")

if __name__ == "__main__":
    main()
