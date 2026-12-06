#!/usr/bin/env python3
# Copyright (c) Contributors to the Open 3D Engine Project.
# SPDX-License-Identifier: Apache-2.0 OR MIT
"""Paired Windows TAR performance and integrity on the four real AR cache roots."""
import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import statistics
import subprocess
import time
import zipfile

RUN = 47528207398
ARTIFACT = 15938319753
ARTIFACT_NAME = "O3DE-Windows-profile-build"
ARTIFACT_SHA = "ef0434665144bcbf6a83661201f33b1878bcd9616e14eef432227ea35832ee38"
HEAD = "b0ce95302c8a325405b7469fa7f3c38d8f4c69ec"
WORKFLOW_BLOB = "bc7827741c603b4be70137e833dff9ef7075339e"
ROOTS = (".ccache", ".o3de/python/downloaded_packages", "3rdParty/downloaded_packages",
         "AutomatedTesting/Cache")


def sha(path):
    h = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(4 * 1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def dump(path, data):
    path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def manifest(root):
    files, directories = {}, []
    for cache_root in ROOTS:
        base = root / cache_root
        if not base.is_dir():
            raise RuntimeError(f"Missing cache root: {cache_root}")
        for current, dirs, names in os.walk(base, followlinks=False):
            current = Path(current)
            directories.append(current.relative_to(root).as_posix())
            for name in dirs + names:
                p = current / name
                if p.is_symlink() or getattr(p, "is_junction", lambda: False)():
                    raise RuntimeError(f"Unexpected link in cache: {p}")
            for name in names:
                p = current / name
                st = p.stat()
                files[p.relative_to(root).as_posix()] = {
                    "bytes": st.st_size, "sha256": sha(p), "mtime_ns": st.st_mtime_ns
                }
    return {"files": files, "directories": sorted(directories)}


def diff(a, b):
    left, right = a["files"], b["files"]
    common = left.keys() & right.keys()
    changed = sorted(k for k in common if (left[k]["bytes"], left[k]["sha256"])
                     != (right[k]["bytes"], right[k]["sha256"]))
    missing = sorted(left.keys() - right.keys())
    extra = sorted(right.keys() - left.keys())
    missing_dirs = sorted(set(a["directories"]) - set(b["directories"]))
    extra_dirs = sorted(set(b["directories"]) - set(a["directories"]))
    mtimes = [abs(left[k]["mtime_ns"] - right[k]["mtime_ns"]) for k in common]
    return {"equal": not (changed or missing or extra or missing_dirs or extra_dirs),
            "missing": missing, "extra": extra, "changed": changed,
            "missing_directories": missing_dirs, "extra_directories": extra_dirs,
            "mtime_changed_count": sum(x != 0 for x in mtimes),
            "maximum_mtime_delta_ns": max(mtimes, default=0),
            "files": len(right), "directories": len(b["directories"])}


def timed(argv, cwd, log, timeout=1200):
    start = time.perf_counter()
    with log.open("wb") as stream:
        completed = subprocess.run(argv, cwd=cwd, stdout=stream, stderr=subprocess.STDOUT,
                                   timeout=timeout, check=False)
    return {"exit_code": completed.returncode, "seconds": time.perf_counter() - start}


def fetch_seed(work, evidence, seven):
    info = json.loads(subprocess.check_output(
        ["gh", "api", f"repos/o3de/o3de/actions/artifacts/{ARTIFACT}"], text=True, timeout=60))
    provenance = info.get("workflow_run", {})
    if (info["id"] != ARTIFACT or info["name"] != ARTIFACT_NAME or info["expired"]
            or info["digest"] != "sha256:" + ARTIFACT_SHA or provenance.get("id") != RUN):
        raise RuntimeError("Pinned AR artifact metadata mismatch")
    run = json.loads(subprocess.check_output(
        ["gh", "api", f"repos/o3de/o3de/actions/runs/{RUN}"], text=True, timeout=60))
    if run.get("head_sha") != HEAD or run.get("conclusion") != "success":
        raise RuntimeError("AR run revision or conclusion mismatch")
    dump(evidence / "seed-provenance.json", {"artifact": info, "run_id": RUN, "run_head": HEAD})
    package, archive = work / "source.zip", work / "source.tar"
    with package.open("wb") as stream, (evidence / "download.log").open("wb") as log:
        subprocess.run(["gh", "api", f"repos/o3de/o3de/actions/artifacts/{ARTIFACT}/zip"],
                       stdout=stream, stderr=log, timeout=1800, check=True)
    if sha(package) != ARTIFACT_SHA:
        raise RuntimeError("Downloaded artifact digest mismatch")
    with zipfile.ZipFile(package) as z:
        members = [x for x in z.infolist() if not x.is_dir()]
        if len(members) != 1 or members[0].filename != "cache.tar":
            raise RuntimeError("Unexpected artifact ZIP layout")
        with z.open(members[0]) as src, archive.open("wb") as dst:
            shutil.copyfileobj(src, dst, 4 * 1024 * 1024)
    package.unlink()
    source = work / "source"
    source.mkdir()
    result = timed([seven, "x", "-ttar", "-y", f"-o{source}", str(archive)],
                   work, evidence / "seed-extract.log")
    if result["exit_code"] != 0:
        raise RuntimeError("Pinned AR cache extraction failed")
    archive.unlink()
    return source


def run(args, report):
    if os.name != "nt":
        raise RuntimeError("This test requires the Windows NTFS runner")
    work, evidence = args.work.resolve(), args.output.resolve()
    if work.exists():
        raise RuntimeError("Refusing to reuse an existing work directory")
    work.mkdir(parents=True)
    tar = str(Path(os.environ["SystemRoot"]) / "System32/tar.exe")
    seven = str(Path(os.environ["ProgramFiles"]) / "7-Zip/7z.exe")
    for tool in (tar, seven):
        if not Path(tool).is_file():
            raise RuntimeError(f"Missing production archiver: {tool}")
    report["tar_version"] = subprocess.check_output([tar, "--version"], text=True).strip()
    report["seven_zip_version"] = subprocess.check_output([seven, "i"], text=True).splitlines()[:4]
    source = fetch_seed(work, evidence, seven)
    original = manifest(source)
    if not original["files"]:
        raise RuntimeError("Empty production cache snapshot")
    dump(evidence / "source-manifest.json", original)
    report["source_files"] = len(original["files"])
    report["source_bytes"] = sum(x["bytes"] for x in original["files"].values())
    report["roots"] = {root: {"files": sum(k.startswith(root + "/") for k in original["files"]),
                              "bytes": sum(v["bytes"] for k, v in original["files"].items()
                                           if k.startswith(root + "/"))}
                       for root in ROOTS}
    dump(evidence / "report.json", report)
    for round_number in range(1, args.rounds + 1):
        order = ("legacy", "modern") if round_number % 2 else ("modern", "legacy")
        for mode in order:
            label = f"{round_number}-{mode}"
            archive = source / "cache.tar"
            restored = work / "restored"
            restored.mkdir()
            row = {"round": round_number, "mode": mode}
            report["trials"].append(row)
            try:
                args_create = ([tar, "--format=posix", "-cvpf", str(archive)]
                               if mode == "legacy" else [seven, "a", "-ttar", "-y", str(archive)])
                row["create"] = timed(args_create + list(ROOTS), source, evidence / f"{label}-create.log")
                if row["create"]["exit_code"] != 0 or not archive.is_file() or archive.stat().st_size == 0:
                    raise RuntimeError("Archive creation failed")
                row["archive_bytes"] = archive.stat().st_size
                row["archive_sha256"] = sha(archive)
                dest_archive = restored / "cache.tar"
                archive.replace(dest_archive)
                args_extract = ([tar, "-xvpf", str(dest_archive)] if mode == "legacy"
                                else [seven, "x", "-ttar", "-y", f"-o{restored}", str(dest_archive)])
                row["extract"] = timed(args_extract, restored, evidence / f"{label}-extract.log")
                if row["extract"]["exit_code"] != 0:
                    raise RuntimeError("Archive extraction failed")
                restored_manifest = manifest(restored)
                row["integrity"] = diff(original, restored_manifest)
                dump(evidence / f"{label}-restored-manifest.json", restored_manifest)
                row["valid"] = row["integrity"]["equal"]
            except Exception as exc:
                row["valid"] = False
                row["error"] = f"{type(exc).__name__}: {exc}"
            finally:
                if archive.exists():
                    archive.unlink()
                shutil.rmtree(restored)
                dump(evidence / "report.json", report)
                print(json.dumps(row), flush=True)
        if not diff(original, manifest(source))["equal"]:
            raise RuntimeError("Source cache changed during comparison")
    pairs = []
    for index in range(1, args.rounds + 1):
        group = {x["mode"]: x for x in report["trials"] if x["round"] == index and x.get("valid")}
        if set(group) != {"legacy", "modern"}:
            continue
        a, b = group["legacy"], group["modern"]
        pairs.append({"round": index, "create_delta_seconds": b["create"]["seconds"] - a["create"]["seconds"],
                      "extract_delta_seconds": b["extract"]["seconds"] - a["extract"]["seconds"],
                      "archive_delta_bytes": b["archive_bytes"] - a["archive_bytes"]})
    report["paired"] = pairs
    report["median_deltas"] = {key: statistics.median(x[key] for x in pairs)
                               for key in ("create_delta_seconds", "extract_delta_seconds", "archive_delta_bytes")
                               } if pairs else {}
    report["candidate_integrity"] = (sum(x.get("valid", False) and x["mode"] == "modern"
                                         for x in report["trials"]) == args.rounds)
    report["status"] = "COMPLETE" if len(pairs) == args.rounds else "FINDINGS_REQUIRE_REVIEW"
    return 0 if report["status"] == "COMPLETE" else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--rounds", type=int, default=5, choices=(5,))
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    report = {"head": HEAD, "workflow_blob": WORKFLOW_BLOB, "seed_run": RUN,
              "seed_artifact": ARTIFACT, "trials": [], "status": "INCOMPLETE",
              "scope": "Four production cache roots from one verified upstream artifact; no AP or artifact upload/download timing included."}
    try:
        return run(args, report)
    except Exception as exc:
        report["error"] = f"{type(exc).__name__}: {exc}"
        print(report["error"], flush=True)
        return 1
    finally:
        dump(args.output / "report.json", report)
        print(json.dumps({k: report[k] for k in ("status", "source_files", "source_bytes", "roots",
                                                  "candidate_integrity", "median_deltas", "error") if k in report}), flush=True)


if __name__ == "__main__":
    raise SystemExit(main())
