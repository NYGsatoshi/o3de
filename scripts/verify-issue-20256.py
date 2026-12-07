#
# Copyright (c) Contributors to the Open 3D Engine Project.
# For complete copyright and license terms please see the LICENSE at the root of this distribution.
# SPDX-License-Identifier: Apache-2.0 OR MIT
#
"""Run exact native regression cases and check evidence, not just exit codes."""

import pathlib
import signal
import subprocess
import sys
import xml.etree.ElementTree as ET

ROOT = pathlib.Path(__file__).resolve().parents[1]
BIN = ROOT / "build" / "verify-20256" / "bin" / "profile"
REPORTS = ROOT / "issue-20256-results"
SUITE = "ExternalBuilderRetryTest"
NO_REPLACEMENT = [
    f"{SUITE}.CreateJobs_NoReplacementBuilder_ReturnsFailure",
    f"{SUITE}.ProcessJob_NoReplacementBuilder_ReturnsFailure",
]
FIXED = NO_REPLACEMENT + [
    f"{SUITE}.CreateJobs_ReplacementBuilderAvailable_Retries",
    f"{SUITE}.ProcessJob_ReplacementBuilderAvailable_Retries",
    f"{SUITE}.CreateJobs_RetryLimitReached_LeavesSpareBuilderUnused",
    f"{SUITE}.ProcessJob_RetryLimitReached_LeavesSpareBuilderUnused",
    f"{SUITE}.CreateJobs_ReplacementBuilderSucceeds_ReturnsResponse",
    f"{SUITE}.ProcessJob_ReplacementBuilderSucceeds_ReturnsResponse",
    f"{SUITE}.CreateJobs_ShutdownBeforeRequest_DoesNotRunJob",
    f"{SUITE}.ProcessJob_ShutdownBeforeRequest_DoesNotRunJob",
    f"{SUITE}.CreateJobs_ShutdownDuringReplacement_NoBuilder_ReturnsFailure",
    f"{SUITE}.ProcessJob_ShutdownDuringReplacement_NoBuilder_ReturnsFailure",
    f"{SUITE}.ProcessJob_ShutdownDuringReplacement_DoesNotUseReplacement",
    f"{SUITE}.ProcessJob_CancelledBeforeRequest_DoesNotRunJob",
    f"{SUITE}.ProcessJob_CancelledDuringRequest_DoesNotRetry",
    f"{SUITE}.ProcessJob_CancelledAfterDisconnect_DoesNotUseReplacement",
    "BuilderManagerTest.GetBuilder_ReservesFirstBuilderForCreateJobs",
]


def run_cases(cases, label):
    windows = sys.platform == "win32"
    suffix = ".dll" if windows else ".so"
    modules = list(BIN.glob(f"*AssetProcessor.Tests{suffix}"))
    if len(modules) != 1:
        raise RuntimeError(f"Expected one real AssetProcessor test module, found {modules}")
    xml_path = REPORTS / f"{label}.xml"
    xml_path.unlink(missing_ok=True)
    runner = BIN / ("AzTestRunner.exe" if windows else "AzTestRunner")
    args = ([] if windows else ["stdbuf", "-oL", "-eL"]) + [
        str(runner), str(modules[0]), "AzRunUnitTests",
        "--gtest_filter=" + ":".join(cases), f"--gtest_output=xml:{xml_path}",
    ]
    proc = subprocess.run(args, cwd=BIN, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          text=True, errors="replace", timeout=240)
    (REPORTS / f"{label}.log").write_text(proc.stdout, encoding="utf-8")
    print(proc.stdout, flush=True)
    return proc, xml_path


def check_passing(expected, label):
    proc, xml_path = run_cases(expected, label)
    if proc.returncode != 0 or not xml_path.is_file():
        raise RuntimeError(f"{label} native tests did not complete successfully: {proc.returncode}")
    cases = ET.parse(xml_path).findall(".//testcase")
    actual = [f"{case.attrib['classname']}.{case.attrib['name']}" for case in cases]
    if sorted(actual) != sorted(expected):
        raise RuntimeError(f"Expected exactly {expected}; actual {actual}")
    for case in cases:
        if case.get("status") != "run" or case.get("result") != "completed" or list(case.findall("failure")) or list(case.findall("skipped")):
            raise RuntimeError(f"Native test did not pass: {case.attrib}")
    print(f"PASS: {label}: all {len(expected)} real native test cases")


def check_fixed():
    check_passing(FIXED, "fixed")


def check_baseline():
    for case in NO_REPLACEMENT:
        proc, _ = run_cases([case], "baseline-" + case.split(".")[-1])
        # Require the named native test to run, the precise exhaustion log, and a
        # segmentation fault. A generic build/test failure is not reproduction.
        if (f"[ RUN      ] {case}" not in proc.stdout or
                "no further builders are available. Job will not retry." not in proc.stdout or
                f"Builder::RunJob<AssetBuilder::{case.split('.')[-1].split('_')[0]}NetRequest" not in proc.stdout or
                not (proc.returncode in (-signal.SIGSEGV, 128 + signal.SIGSEGV) or
                     (proc.returncode != 0 and "signal Segmentation fault" in proc.stdout))):
            raise RuntimeError(f"Baseline did not reproduce the expected crash in {case}: {proc.returncode}")
    print("PASS: both unchanged retry loops reproduce the no-replacement crash")
    # These are controls that should pass on both revisions. The old CreateJobs
    # loop can crash during shutdown with no replacement, and the two all-lost
    # replacement cases can crash on Linux, so they are not passing controls.
    excluded = set(NO_REPLACEMENT + [
        f"{SUITE}.CreateJobs_ReplacementBuilderAvailable_Retries",
        f"{SUITE}.ProcessJob_ReplacementBuilderAvailable_Retries",
        f"{SUITE}.CreateJobs_ShutdownDuringReplacement_NoBuilder_ReturnsFailure",
    ])
    check_passing([case for case in FIXED if case not in excluded], "baseline-controls")


if __name__ == "__main__":
    REPORTS.mkdir(exist_ok=True)
    if sys.argv[1:] == ["fixed"]:
        check_fixed()
    elif sys.argv[1:] == ["baseline"]:
        check_baseline()
    else:
        raise SystemExit("Expected fixed or baseline")
