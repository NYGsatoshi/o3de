"""
Copyright (c) Contributors to the Open 3D Engine Project.
For complete copyright and license terms please see the LICENSE at the root of this distribution.

SPDX-License-Identifier: Apache-2.0 OR MIT
"""

"""Fork-only evidence gate for the post-cleanup issue 1367 verification run."""
import argparse
import sys
import xml.etree.ElementTree as ET

EXPECTED = (
    "test_EditorWorkflow_GamePreviewModesDoNotLeak",
    "test_EditorWorkflow_EditorCameraReturnsToOriginalPositionWhenLeavingGameMode",
    "test_EditorWorkflow_EditorCameraReturnsToOriginalPositionWhenLeavingFullscreenGameMode",
)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("junit_xml", help="Path to the pytest JUnit XML report")
    args = parser.parse_args()

    cases = ET.parse(args.junit_xml).findall(".//testcase")
    seen = {}
    for case in cases:
        name = case.attrib["name"].split("[", 1)[0]
        if name in EXPECTED:
            failed = case.find("failure") is not None or case.find("error") is not None
            skipped = case.find("skipped") is not None
            seen.setdefault(name, []).append(failed or skipped)

    problems = []
    for name in EXPECTED:
        runs = seen.get(name)
        if not runs:
            problems.append(f"missing: {name}")
        elif any(runs):
            problems.append(f"failed or skipped: {name} ({len(runs)} run(s))")

    print("Discovered expected tests:", ", ".join(sorted(seen)) or "(none)")
    for case in cases:
        name = case.attrib["name"].split("[", 1)[0]
        if name in EXPECTED:
            outcome = "FAILED" if (case.find("failure") is not None or case.find("error") is not None) else (
                "SKIPPED" if case.find("skipped") is not None else "PASSED")
            print(f"  {name}: {outcome}")

    if problems:
        for problem in problems:
            print(f"[GATE FAIL] {problem}")
        return 1
    print(f"[GATE PASS] all {len(EXPECTED)} expected editor tests passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
