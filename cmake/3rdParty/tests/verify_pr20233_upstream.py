#!/usr/bin/env python3
# Copyright (c) Contributors to the Open 3D Engine Project.
# SPDX-License-Identifier: Apache-2.0 OR MIT
"""Fork-only reproduction for o3de/o3de#19886 and #20233.
Uses the actual checksum-verified Windows Qt archive selected by upstream.
No engine fixes are applied. The last experiment transplants only #415's
five find_program changes into the downloaded test fixture, then restores it.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request

BASE = "7181a2633c77fffb63123c47752bef110b2bb01a"
ALT = "b3e5bfca0553d80f384578529b2f07d8b9a0cb88"
REPO = Path(__file__).resolve().parents[3]
OUT = REPO / "pr20233-evidence"
OUT.mkdir(exist_ok=True)
TOOLS = {"QT_MOC_EXECUTABLE":"moc", "QT_UIC_EXECUTABLE":"uic",
         "AUTORCC_EXECUTABLE":"rcc", "QT_LUPDATE_EXECUTABLE":"lupdate",
         "QT_LRELEASE_EXECUTABLE":"lrelease"}
PACKAGES = ["Qt6", "Qt6Core", "Qt6CoreTools", "Qt6Gui", "Qt6GuiTools",
            "Qt6Widgets", "Qt6WidgetsTools", "Qt6LinguistTools"]
records = {}

def run(args, log, **kw):
    proc = subprocess.run([str(a) for a in args], text=True,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          errors="replace", **kw)
    (OUT / (log + ".log")).write_text(proc.stdout, encoding="utf-8")
    print(f"{log}: exit={proc.returncode}\n{proc.stdout[-10000:]}", flush=True)
    return proc.returncode, proc.stdout

def download(url, dest):
    with urllib.request.urlopen(url, timeout=120) as response, dest.open("wb") as fp:
        shutil.copyfileobj(response, fp, 1024*1024)

def sha(path):
    with path.open("rb") as fp:
        return hashlib.file_digest(fp, "sha256").hexdigest()

def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(value, encoding="utf-8")

def main():
    if sys.platform != "win32":
        raise RuntimeError("Windows runner required")
    rc, diff = run(["git","diff","--name-only",BASE,"HEAD"], "baseline-diff",cwd=REPO)
    allowed = {"cmake/3rdParty/tests/verify_pr20233_upstream.py",
               ".github/workflows/pr20233-upstream-verification.yml"}
    if rc or not set(diff.splitlines()).issubset(allowed):
        raise RuntimeError("Upstream engine baseline not unchanged")
    run(["git","rev-parse","HEAD"],"checked-out-head",cwd=REPO)
    rc, version = run(["cmake","--version"],"cmake-version")
    if rc:
        raise RuntimeError("CMake unavailable")
    rc, helptext = run(["cmake","--help"],"cmake-help")
    generator = ("Visual Studio 18 2026" if "Visual Studio 18 2026" in helptext
                 and os.environ.get("PR20233_VS18") == "1" else "Visual Studio 17 2022")
    mapping = (REPO/"cmake/3rdParty/Platform/Windows/BuiltInPackages_windows.cmake").read_text()
    match = re.search(r"PACKAGE_NAME\s+(qt-[^\s]+-windows)\s+TARGETS\s+Qt\s+PACKAGE_HASH\s+([0-9a-f]{64})", mapping)
    if not match:
        raise RuntimeError("Cannot identify pinned upstream Qt package")
    package, expected = match.groups()
    records.update(base=BASE, package=package, expected_hash=expected, generator=generator,
                   candidate=ALT)
    with tempfile.TemporaryDirectory(prefix="qt20233-", dir=os.environ.get("RUNNER_TEMP")) as temp:
        root=Path(temp).resolve()
        archive=root/"qt.tar.xz"
        download("https://prod.packages.o3debinaries.org/"+package+".tar.xz",archive)
        records["archive_hash"]=sha(archive)
        if records["archive_hash"] != expected:
            raise RuntimeError("Upstream archive checksum mismatch")
        extracted=root/"package"
        extracted.mkdir()
        rc,_=run(["cmake","-E","tar","xf",archive],"extract",cwd=extracted)
        if rc:
            raise RuntimeError("Archive extraction failed")
        modules=[p for p in extracted.rglob("FindQt.cmake") if (p.parent/"qt/lib/cmake/Qt6/Qt6Config.cmake").is_file()]
        if len(modules)!=1:
            raise RuntimeError(f"Expected one O3DE FindQt module, found {modules}")
        module=modules[0]
        original=module.read_bytes()
        write(OUT/"FindQt-original.cmake", original.decode("utf-8-sig"))
        records["findqt_sha256"]=sha(module)
        bundle=module.parent
        external=root/"External Qt"
        ext_bin=external/"bin"
        ext_bin.mkdir(parents=True)
        for pkg in PACKAGES:
            write(external/f"lib/cmake/{pkg}/{pkg}Config.cmake",
                  'message(FATAL_ERROR "EXTERNAL_QT_CONFIG_SELECTED: '+pkg+'")\n')
        write(external/"lib/cmake/TestSystemDependency/TestSystemDependencyConfig.cmake",
              'set(TestSystemDependency_FOUND TRUE)\n')
        # Decoys are never executed. Valid .exe files ensure find_program sees them.
        for tool in TOOLS.values():
            shutil.copyfile(Path(os.environ["SystemRoot"])/"System32/where.exe", ext_bin/(tool+".exe"))
        project=root/"project"
        project.mkdir()
        content=r'''cmake_minimum_required(VERSION 3.25)
project(QtIsolation LANGUAGES C CXX)
set(PAL_PLATFORM_NAME Windows)
set(PAL_PLATFORM_NAME_LOWERCASE windows)
# Only deployment/bookkeeping hooks are stubbed; the actual FindQt module,
# Windows platform file, Qt libraries, and Qt nested configs run unmodified.
function(ly_target_include_system_directories)
endfunction()
function(ly_add_target_files)
endfunction()
function(ly_add_dependencies)
endfunction()
list(PREPEND CMAKE_MODULE_PATH "${BUNDLE}")
if(TEST_TOP_LEVEL_QT)
    set(Qt6_DIR "${TEST_TOP_LEVEL_QT}")
endif()
find_package(Qt REQUIRED MODULE)
set(qt_root "${BUNDLE}/qt")
file(REAL_PATH "${qt_root}" qt_root)
set(package_fail FALSE)
foreach(pkg Qt6 Qt6Core Qt6CoreTools Qt6Gui Qt6GuiTools Qt6Widgets Qt6WidgetsTools Qt6LinguistTools)
    set(dir "${${pkg}_DIR}")
    if(NOT IS_DIRECTORY "${dir}")
        message(SEND_ERROR "Missing package dir: ${pkg}=${dir}")
        set(package_fail TRUE)
        continue()
    endif()
    file(REAL_PATH "${dir}" actual_dir)
    cmake_path(IS_PREFIX qt_root "${actual_dir}" NORMALIZE inside)
    message(STATUS "PACKAGE_PATH ${pkg}=${actual_dir}")
    if(NOT inside)
        set(package_fail TRUE)
        message(SEND_ERROR "EXTERNAL_PACKAGE_PATH ${pkg}=${actual_dir}")
    endif()
endforeach()
if(CHECK_UNRELATED)
    find_package(TestSystemDependency CONFIG REQUIRED)
    if(NOT TestSystemDependency_FOUND)
        message(FATAL_ERROR "Unrelated system package not found")
    endif()
    message(STATUS "UNRELATED_PACKAGE_PASS")
endif()
if(NOT package_fail)
    message(STATUS "PACKAGE_RESOLUTION_PASS")
endif()
set(tool_fail FALSE)
foreach(var QT_MOC_EXECUTABLE QT_UIC_EXECUTABLE AUTORCC_EXECUTABLE QT_LUPDATE_EXECUTABLE QT_LRELEASE_EXECUTABLE)
    file(REAL_PATH "${${var}}" actual_exe)
    cmake_path(IS_PREFIX qt_root "${actual_exe}" NORMALIZE inside)
    message(STATUS "EXECUTABLE_PATH ${var}=${actual_exe}")
    if(NOT inside OR NOT EXISTS "${actual_exe}")
        set(tool_fail TRUE)
        message(SEND_ERROR "EXTERNAL_EXECUTABLE_PATH ${var}=${actual_exe}")
    endif()
endforeach()
if(NOT tool_fail)
    message(STATUS "EXECUTABLE_RESOLUTION_PASS")
endif()
'''
        write(project/"CMakeLists.txt", content)
        def case(name, foreign=None, stale=False, program=False, unrelated=False, full_config=False,
                 selected_bundle=None, nested_only=False, trace_packages=False):
            env=os.environ.copy()
            selected_bundle = selected_bundle or bundle
            args=["cmake","-S",project.as_posix(),"-B",(root/name).as_posix(),"-G",generator,"-A","x64",
                  "-DBUNDLE="+selected_bundle.as_posix(),"-DCHECK_UNRELATED="+("ON" if unrelated else "OFF")]
            # A separate clean case retains Qt deployment setup. Targeted lookup cases
            # omit deferred deployment metadata, which is unrelated to the lookup assertions.
            if not full_config:
                args += ["-DQT_SKIP_SETUP_DEPLOYMENT=TRUE"]
            if trace_packages:
                args += ["--debug-find-pkg=Qt6,Qt6Core,Qt6CoreTools,Qt6GuiTools"]
            if nested_only:
                # Force the top-level Qt config to the selected bundle, while
                # contaminating ONLY a nested tool package (the issue stack).
                args += ["-DTEST_TOP_LEVEL_QT="+(selected_bundle/"qt/lib/cmake/Qt6").as_posix()]
                args += ["-DQt6CoreTools_DIR:PATH="+(foreign/"lib/cmake/Qt6CoreTools").as_posix()]
            elif foreign:
                args += ["-DCMAKE_PREFIX_PATH="+foreign.as_posix()]
                env["Qt6_ROOT"]=str(foreign)
                if stale:
                    args += ["-D"+pkg+"_DIR:PATH="+(foreign/"lib/cmake"/pkg).as_posix()
                             for pkg in PACKAGES if (foreign/"lib/cmake"/pkg).exists()]
                if program:
                    args += ["-DCMAKE_PROGRAM_PATH="+(foreign/"bin").as_posix()]
                    env["PATH"]=str(foreign/"bin")+os.pathsep+env.get("PATH","")
            rc,log=run(args,name,env=env)
            records[name]={"exit":rc,"full_minimal_configuration":full_config,
                           "package_resolution":"PACKAGE_RESOLUTION_PASS" in log,
                           "executable_resolution":"EXECUTABLE_RESOLUTION_PASS" in log,
                           "unrelated_package": "UNRELATED_PACKAGE_PASS" in log if unrelated else None,
                           "external_config_selected":"EXTERNAL_QT_CONFIG_SELECTED" in log,
                           "external_executable_selected":"EXTERNAL_EXECUTABLE_PATH" in log}
        case("baseline_clean_full_config",full_config=True)
        case("baseline_clean")
        case("baseline_prefix",external,unrelated=True)
        case("baseline_stale_cache",external,stale=True,unrelated=True)
        case("baseline_program_paths",external,stale=True,program=True,unrelated=True)
        real_qt=os.environ.get("PR20233_EXTERNAL_QT")
        if real_qt and (Path(real_qt)/"lib/cmake/Qt6/Qt6Config.cmake").is_file():
            case("baseline_real_external_qt",Path(real_qt),stale=True,program=True)
        else:
            records["baseline_real_external_qt"]={"status":"NOT_RUN","reason":"Separate real Qt install unavailable"}
        # Use the actual earlier release for both an external installation and
        # the historical negative control, regardless of exact Qt Creator availability.
        # If the exact external Qt Creator install is unavailable, use the actual
        # earlier O3DE Qt release as a distinct second installation, NOT as a
        # substitute for the reporter's LLVM-MinGW case.
        older_qt = None
        try:
            older_name = "qt-6.10.2-rev5-windows"
            older_expected = "c45fc7c0f5c4c4055ee2b67748c2c1dd719a35812870316ccbb1c9952522eee3"
            older_archive = root/"older-qt.tar.xz"
            download("https://prod.packages.o3debinaries.org/"+older_name+".tar.xz", older_archive)
            records["older_archive_hash"] = sha(older_archive)
            if records["older_archive_hash"] != older_expected:
                raise RuntimeError("Older Qt archive checksum mismatch")
            older_dir = root/"older-package"
            older_dir.mkdir()
            rc,_ = run(["cmake","-E","tar","xf",older_archive],"extract-older",cwd=older_dir)
            if rc:
                raise RuntimeError("Older Qt extraction failed")
            prefixes = [p.parent.parent.parent.parent for p in older_dir.rglob("Qt6Config.cmake")
                        if p.parent.name == "Qt6" and p.parent.parent.name == "cmake"]
            if len(prefixes) != 1:
                raise RuntimeError("Could not identify unique older Qt install")
            older_qt = prefixes[0]
            case("baseline_older_real_qt",older_qt,stale=True,program=True,full_config=True)
            older_modules = [p for p in older_dir.rglob("FindQt.cmake") if (p.parent/"qt/lib/cmake/Qt6/Qt6Config.cmake").is_file()]
            if len(older_modules) != 1:
                raise RuntimeError("Older Qt FindQt module not uniquely identified")
            older_module = older_modules[0]
            records["older_findqt_sha256"] = sha(older_module)
            write(OUT/"FindQt-historical-6.10.2.cmake",older_module.read_text(encoding="utf-8-sig"))
            # Negative control: historical unmodified package with a real newer nested config.
            case("historical_6_10_2_newer_nested", bundle/"qt", selected_bundle=older_module.parent,
                 nested_only=True, trace_packages=True)
            # Deterministic negative control: external nested config fails loudly if read.
            case("historical_6_10_2_sentinel_nested", external, selected_bundle=older_module.parent,
                 nested_only=True, trace_packages=True)
            case("current_6_12_0_sentinel_nested", external, nested_only=True, trace_packages=True)
        except Exception as exc:
            records["baseline_older_real_qt"] = {"status":"NOT_RUN","reason":str(exc)}
        # Reviewer's precise historical package, independently verified against its
        # association at upstream commit 712287a3174fdefca4cb5ba87ae7789299e6e86b.
        review_bundle = None
        try:
            review_archive = root/"review-qt.tar.xz"
            review_name = "qt-6.11.2-rev1-windows"
            review_expected = "f09edc180df0ded92827279c475167be13cbb517de182a5b10ec1337e68dd834"
            download("https://prod.packages.o3debinaries.org/"+review_name+".tar.xz", review_archive)
            records["review_archive_hash"] = sha(review_archive)
            if records["review_archive_hash"] != review_expected:
                raise RuntimeError("Review Qt archive checksum mismatch")
            review_dir = root/"review-package"
            review_dir.mkdir()
            rc,_ = run(["cmake","-E","tar","xf",review_archive],"extract-review",cwd=review_dir)
            if rc:
                raise RuntimeError("Review Qt extraction failed")
            review_modules = [p for p in review_dir.rglob("FindQt.cmake") if (p.parent/"qt/lib/cmake/Qt6/Qt6Config.cmake").is_file()]
            if len(review_modules) != 1:
                raise RuntimeError("Review Qt FindQt module not uniquely identified")
            review_module=review_modules[0]
            review_bundle=review_module.parent
            write(OUT/"FindQt-review-6.11.2.cmake",review_module.read_text(encoding="utf-8-sig"))
            records["review_findqt_sha256"]=sha(review_module)
            case("review_6_11_2_sentinel_nested",external,selected_bundle=review_bundle,
                 nested_only=True,trace_packages=True)
            case("review_6_11_2_newer_nested",bundle/"qt",selected_bundle=review_bundle,
                 nested_only=True,trace_packages=True)
        except Exception as exc:
            records["review_package_setup"]={"status":"NOT_RUN","reason":str(exc)}
        # Controlled transplant of only the referenced #415 delta (not a Qt 6.12.1 package test).
        candidate_file=root/"FindQt-candidate.cmake"
        download("https://raw.githubusercontent.com/o3de/3p-package-source/"+ALT+
                 "/package-system/Qt/FindQt.cmake",candidate_file)
        candidate=candidate_file.read_text(encoding="utf-8")
        patched=original.decode("utf-8-sig").replace("\r\n","\n")
        for var,tool in TOOLS.items():
            pattern=r"(?m)^find_program\("+re.escape(var)+r"\s+"+tool+r"\s+.*\)$"
            before=re.findall(pattern,patched)
            after=re.findall(pattern,candidate)
            if len(before)!=1 or len(after)!=1 or "NO_DEFAULT_PATH" not in after[0]:
                raise RuntimeError("Unexpected candidate/baseline syntax for "+var)
            patched=patched.replace(before[0],after[0],1)
        try:
            write(module,patched)
            write(OUT/"FindQt-transplant.cmake",patched)
            case("candidate_program_paths",external,stale=True,program=True,unrelated=True)
            if real_qt and (Path(real_qt)/"lib/cmake/Qt6/Qt6Config.cmake").is_file():
                case("candidate_real_external_qt",Path(real_qt),stale=True,program=True)
            if older_qt is not None:
                case("candidate_older_real_qt",older_qt,stale=True,program=True,full_config=True)
        finally:
            module.write_bytes(original)
        # A reproduction is a finding, not success. Fail CI unless all baseline
        # package checks pass and baseline tools are actually isolated as well.
        required=["baseline_clean_full_config","baseline_clean","baseline_prefix","baseline_stale_cache","baseline_program_paths"]
        if "exit" in records.get("baseline_real_external_qt",{}):
            required.append("baseline_real_external_qt")
        if "exit" in records.get("baseline_older_real_qt",{}):
            required.append("baseline_older_real_qt")
        required.append("candidate_program_paths")
        if "exit" in records.get("candidate_older_real_qt",{}):
            required.append("candidate_older_real_qt")
        if "exit" in records.get("candidate_real_external_qt",{}):
            required.append("candidate_real_external_qt")
        if "exit" in records.get("current_6_12_0_sentinel_nested",{}):
            required.append("current_6_12_0_sentinel_nested")
        # Historical cases are observations, not baseline assertions. Preserve their
        # actual exit status even if no original failure can be reproduced.
        return 0 if all(records[n]["exit"]==0 and records[n]["package_resolution"]
                        and records[n]["executable_resolution"] for n in required) else 1

if __name__=="__main__":
    try:
        sys.exit(main())
    finally:
        write(OUT/"results.json",json.dumps(records,indent=2))
        print(json.dumps(records,indent=2),flush=True)
