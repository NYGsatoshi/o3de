#!/usr/bin/env python3
# Copyright (c) Contributors to the Open 3D Engine Project.
# SPDX-License-Identifier: Apache-2.0 OR MIT
"""Controlled, full AutomatedTesting AP comparison. Test-only; never uploads a cache."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import shutil
import sqlite3
import statistics
import subprocess
import tempfile
import time

EXPECTED_HEAD = "ce0ac419d7af988d926a4166b39cace2050390fb"
BASE = "8a928aa113c98592d93d70c156dbbe8076307390"

def sha(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()

def manifest(root):
    result = {}
    for p in sorted(root.rglob("*")):
        if p.is_symlink():
            raise RuntimeError(f"Unexpected cache symlink: {p}")
        if p.is_file():
            s = p.stat()
            result[p.relative_to(root).as_posix()] = [s.st_size, sha(p), s.st_mtime_ns]
    return result

def compare(expected, actual):
    common = expected.keys() & actual.keys()
    changed = sorted(k for k in common if expected[k][:2] != actual[k][:2])
    missing = sorted(expected.keys() - actual.keys())
    extra = sorted(actual.keys() - expected.keys())
    mtimes = [abs(expected[k][2] - actual[k][2]) for k in common]
    return dict(equal=not (changed or missing or extra), files=len(actual),
                missing_count=len(missing), extra_count=len(extra), changed_count=len(changed),
                missing=missing[:50], extra=extra[:50], changed=changed[:50],
                changed_mtime_count=sum(x != 0 for x in mtimes),
                maximum_mtime_delta_ns=max(mtimes, default=0))

def dump(path, value):
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8")

def counters(text):
    def count(name):
        matches = re.findall(r"^AssetProcessor:\s+" + name + r":\s*(\d+)\.", text, re.M)
        return int(matches[-1]) if matches else None
    return dict(processed_assets=count("Number of Assets Successfully Processed"),
                failed_assets=count("Number of Assets Failed to Process"),
                reported_errors=count("Number of Errors Reported"),
                reported_warnings=count("Number of Warnings Reported"),
                processing_seconds=float(re.findall(r"Total Assets Processing Time:\s*([0-9.]+)s", text)[-1]) if re.findall(r"Total Assets Processing Time:\s*([0-9.]+)s", text) else None,
                batch_complete="Asset Processor Batch Processing complete" in text,
                diagnostics=[s for s in text.splitlines()
                             if re.search(r"error|failed|warning", s, re.I)][:250])

def run_command(argv, cwd, env, log, timeout):
    start = time.perf_counter()
    with log.open("wb") as stream:
        process = subprocess.Popen(argv, cwd=cwd, env=env, stdout=stream, stderr=subprocess.STDOUT,
                                   start_new_session=(os.name != "nt"),
                                   creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0)
        try:
            rc = process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            if os.name == "nt":
                subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"],
                               stdout=stream, stderr=subprocess.STDOUT, check=False, timeout=60)
            else:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            process.wait(timeout=60)
            rc = 124
    return rc, time.perf_counter() - start

def clear(path):
    if path.exists():
        shutil.rmtree(path)

def tracked_product(cache, platforms):
    db = cache / "assetdb.sqlite"
    if not db.is_file():
        raise RuntimeError(f"Asset database not found: {db}")
    from contextlib import closing
    with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as connection:
        names = [row[0] for row in connection.execute("SELECT ProductName FROM Products")]
    candidates = []
    for name in names:
        rel = Path(name.replace("\\", "/"))
        if rel.is_absolute() or ".." in rel.parts or not rel.parts or rel.parts[0] not in platforms:
            continue
        p = cache / rel
        if p.is_file() and p.stat().st_size:
            candidates.append((p.suffix.lower() != ".mp4", p.stat().st_size, rel.as_posix()))
    if not candidates:
        raise RuntimeError("No existing database-tracked product found")
    return min(candidates)[2]

def execute(args, report, out):
    engine = args.engine.resolve(strict=True)
    build = args.build.resolve(strict=True)
    head = subprocess.check_output(["git", "-C", str(engine), "rev-parse", "HEAD"], text=True).strip()
    if head != EXPECTED_HEAD:
        raise RuntimeError(f"Wrong production revision: {head}")
    windows = args.target == "Windows"
    if windows != (os.name == "nt"):
        raise RuntimeError("Host and target mismatch")
    project = engine / "AutomatedTesting"
    cache, user = project / "Cache", project / "user"
    cfg = engine / "scripts/build/Platform" / args.target / "build_config.json"
    params = json.loads(cfg.read_text(encoding="utf-8"))["asset_profile"]["PARAMETERS"]
    normal = params["ASSET_PROCESSOR_OPTIONS"]
    if "--zeroAnalysisMode" in normal or params["CMAKE_LY_PROJECTS"] != "AutomatedTesting":
        raise RuntimeError("Unexpected production AP options")
    binary = build / params["ASSET_PROCESSOR_BINARY"].replace("\\", "/")
    if not binary.is_file():
        raise RuntimeError(f"Missing AP binary: {binary}")
    env = os.environ.copy()
    env.update(OUTPUT_DIRECTORY=str(build), CMAKE_LY_PROJECTS=params["CMAKE_LY_PROJECTS"],
               ASSET_PROCESSOR_BINARY=params["ASSET_PROCESSOR_BINARY"],
               ASSET_PROCESSOR_PLATFORMS=params["ASSET_PROCESSOR_PLATFORMS"])
    if windows:
        wrapper = engine / "scripts/build/Platform/Windows/asset_windows.cmd"
        command = ["cmd.exe", "/d", "/c", str(wrapper)]
    else:
        wrapper = engine / "scripts/build/Platform/Linux/asset_linux.sh"
        command = ["bash", str(wrapper)]
    report.update(head=head, baseline_options_reference=BASE, target=args.target,
                  binary_sha256=sha(binary), config_sha256=sha(cfg), wrapper_sha256=sha(wrapper),
                  platforms=params["ASSET_PROCESSOR_PLATFORMS"], normal_options=normal,
                  zero_options="--zeroAnalysisMode " + normal, rounds=args.rounds,
                  scope="Full AutomatedTesting asset cache; same binary, runner and paths. Windows TAR comparison covers the AP cache root only.")
    dump(out / "report.json", report)
    work = Path(tempfile.mkdtemp(prefix="p30-", dir=engine.parent))
    snap = work / "snapshot"
    snap.mkdir()
    report["workspace"] = str(work)

    def save():
        dump(out / "report.json", report)

    def ap(label, zero=False, timeout=1200):
        env["ASSET_PROCESSOR_OPTIONS"] = report["zero_options"] if zero else normal
        log = out / f"{label}.stdout.log"
        rc, elapsed = run_command(command, engine, env, log, timeout)
        result = dict(label=label, zero_analysis=zero, exit_code=rc, wall_seconds=elapsed,
                      **counters(log.read_text(encoding="utf-8", errors="replace")))
        if rc == 124:
            print("AP timeout; final stdout lines:", flush=True)
            print("\n".join(log.read_text(encoding="utf-8", errors="replace").splitlines()[-30:]), flush=True)
        result["complete"] = (rc == 0 and result["batch_complete"] and
                              result["failed_assets"] == 0 and
                              result["processed_assets"] is not None and result["reported_errors"] is not None)
        # Preserve native logs separately from the restored state.
        if user.exists() and rc != 124:
            for p in user.rglob("*.log"):
                if p.is_file() and ("assetprocessor" in p.as_posix().lower() or "joblog" in p.as_posix().lower()):
                    dest = out / "native-logs" / label / p.relative_to(user)
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(p, dest)
        print(json.dumps({k: v for k, v in result.items() if k != "diagnostics"}), flush=True)
        return result

    # Only the separately verified build bundle may introduce a populated cache.
    seed_meta = json.loads(args.bundle_metadata.read_text(encoding="utf-8"))
    if seed_meta["head"] != head or seed_meta["binary_sha256"] != report["binary_sha256"] or seed_meta["target"] != args.target:
        raise RuntimeError("Runtime bundle provenance mismatch")
    populated = cache.is_dir() and any(cache.iterdir())
    if populated != bool(seed_meta["seed_cache_present"]):
        raise RuntimeError("Unexpected initial cache state")
    if populated and seed_meta["seed"].get("status") != "RESTORED":
        raise RuntimeError("Unverified nonempty seed cache")
    report["seed_source"] = seed_meta["seed"]
    report["initial_cache_present"] = populated
    # CMake/registration may seed user settings; record them rather than discarding them.
    report["initial_user_files"] = len(manifest(user)) if user.is_dir() else 0
    cache.mkdir(exist_ok=True)
    user.mkdir(exist_ok=True)
    seed_label = "normalize-restored-ar-cache" if populated else "cold"
    for label, timeout in ((seed_label, args.seed_timeout_seconds), ("seed-warm", 1800)):
        result = ap(label, timeout=timeout)
        report["seed"].append(result)
        save()
        if not result["complete"]:
            raise RuntimeError(f"{label}: full project cache seed did not complete")
    deadline = time.monotonic() + args.budget_minutes * 60
    original = manifest(cache)
    if not original:
        raise RuntimeError("Empty full project cache")
    shutil.copytree(cache, snap / "Cache")
    shutil.copytree(user, snap / "user")
    if not compare(original, manifest(snap / "Cache"))["equal"]:
        raise RuntimeError("Snapshot differs from seed cache")
    user_manifest = manifest(snap / "user")
    dump(out / "snapshot.manifest.json", original)
    platforms = report["platforms"].split(",")
    target = tracked_product(cache, platforms)
    report.update(snapshot_files=len(original), snapshot_bytes=sum(x[0] for x in original.values()),
                  recovery_product=target, recovery_sha256=original[target][1])
    save()

    archives = {}
    if windows:
        tar = Path(os.environ["SystemRoot"]) / "System32/tar.exe"
        seven = Path(os.environ["ProgramFiles"]) / "7-Zip/7z.exe"
        for tool in (tar, seven):
            if not tool.is_file():
                raise RuntimeError(f"Missing production archive tool: {tool}")
        for mode, tool, flags in (
            ("legacy", tar, ["--format=posix", "-cvpf"]),
            ("modern", seven, ["a", "-ttar", "-y"]),
        ):
            # Recreate the source from the same closed snapshot, not a previous trial.
            clear(cache)
            shutil.copytree(snap / "Cache", cache)
            if not compare(original, manifest(cache))["equal"]:
                raise RuntimeError("Archive input snapshot mismatch")
            archive = work / f"{mode}.tar"
            rc, seconds = run_command([str(tool), *flags, str(archive), "AutomatedTesting/Cache"],
                                      engine, env, out / f"{mode}-create.log", 1200)
            info = dict(exit_code=rc, seconds=seconds, bytes=archive.stat().st_size if archive.is_file() else 0)
            report["archives"][mode] = info
            if rc == 0 and info["bytes"]:
                archives[mode] = archive
                info["sha256"] = sha(archive)
            save()

    def restore(mode, label):
        clear(cache)
        clear(user)
        shutil.copytree(snap / "user", user)
        if not compare(user_manifest, manifest(user))["equal"]:
            raise RuntimeError("User state restore mismatch")
        start = time.perf_counter()
        if mode == "copy":
            shutil.copytree(snap / "Cache", cache)
            rc, seconds = 0, time.perf_counter() - start
        elif mode in archives:
            archive = archives[mode]
            argv = ([str(tar), "-xvpf", str(archive)] if mode == "legacy" else
                    [str(seven), "x", "-ttar", "-y", f"-o{engine}", str(archive)])
            rc, seconds = run_command(argv, engine, env, out / f"{label}.extract.log", 1200)
        else:
            raise RuntimeError(f"{mode} archive creation failed")
        actual = manifest(cache) if cache.is_dir() else {}
        diff = compare(original, actual)
        dump(out / f"{label}.restored.manifest.json", actual)
        return dict(exit_code=rc, seconds=seconds, **diff)

    # Six Windows conditions (four production-factor cells plus a direct-copy control).
    # Android's archive path is unchanged: use two direct-copy conditions.
    modes = ["legacy", "modern", "copy"] if windows else ["copy"]
    cells = [(m, z) for m in modes for z in (True, False)]
    expected_products = {k: v for k, v in original.items() if k.split("/")[0] in platforms}

    def trial(round_number, mode, zero, missing):
        label = f"{'missing' if missing else 'intact'}-{round_number}-{mode}-{'zero' if zero else 'normal'}"
        entry = dict(label=label, round=round_number, restore_mode=mode, zero_analysis=zero,
                     deliberately_missing=missing)
        report["trials"].append(entry)
        try:
            entry["restore"] = restore(mode, label)
            if entry["restore"]["exit_code"] != 0 or not entry["restore"]["equal"]:
                raise RuntimeError("Archive restore is not an identical cache; no comparable AP timing")
            if missing:
                (cache / target).unlink()
            entry["ap"] = ap(label, zero)
            if entry["ap"]["exit_code"] == 124:
                raise TimeoutError("AP wrapper timed out; do not restore a potentially active cache")
            after = manifest(cache)
            products = {k: v for k, v in after.items() if k.split("/")[0] in platforms}
            entry["products_after"] = compare(expected_products, products)
            entry["target_after_sha256"] = after[target][1] if target in after else None
            entry["complete"] = entry["ap"]["complete"]
            # Retain diagnostics and every product mismatch, not merely the selected product.
            entry["product_integrity"] = entry["products_after"]["equal"]
        except Exception as exc:
            entry["complete"] = False
            entry["error"] = str(exc)
        finally:
            save()
            print(json.dumps({k: v for k, v in entry.items() if k != "ap"}), flush=True)
        if entry.get("ap", {}).get("exit_code") == 124:
            raise TimeoutError("Stopping further comparisons after AP timeout")

    # Run functional recovery first; then five rotated/reversed intact-cache rounds.
    for missing, count in ((True, 1), (False, args.rounds)):
        for i in range(count):
            order = cells[i % len(cells):] + cells[:i % len(cells)]
            if i % 2:
                order.reverse()
            for mode, zero in order:
                if time.monotonic() >= deadline:
                    raise RuntimeError("Experiment budget exhausted; partial results retained")
                trial(i + 1, mode, zero, missing)

    summary = {}
    for mode, zero in cells:
        key = f"{mode}-{'zero' if zero else 'normal'}"
        group = [x for x in report["trials"] if x["restore_mode"] == mode and x["zero_analysis"] == zero
                 and not x["deliberately_missing"] and x.get("complete")]
        times = [x["ap"]["wall_seconds"] for x in group]
        summary[key] = dict(valid_trials=len(times), expected_trials=args.rounds, seconds=times,
                            median_seconds=statistics.median(times) if times else None,
                            minimum_seconds=min(times) if times else None, maximum_seconds=max(times) if times else None,
                            assets=[x["ap"]["processed_assets"] for x in group],
                            errors=[x["ap"]["reported_errors"] for x in group])
    report["summary"] = summary
    report["paired_effects"] = {}
    for mode in modes:
        pairs = []
        for i in range(1, args.rounds + 1):
            pair = {x["zero_analysis"]: x["ap"]["wall_seconds"] for x in report["trials"]
                    if x["round"] == i and x["restore_mode"] == mode and not x["deliberately_missing"]
                    and x.get("complete")}
            if len(pair) == 2:
                pairs.append(pair[False] - pair[True])
        report["paired_effects"][mode] = dict(normal_minus_zero_seconds=pairs,
            median=statistics.median(pairs) if pairs else None)
    if windows:
        for zero in (True, False):
            pairs = []
            for i in range(1, args.rounds + 1):
                pair = {x["restore_mode"]: x["ap"]["wall_seconds"] for x in report["trials"]
                        if x["round"] == i and x["zero_analysis"] == zero and not x["deliberately_missing"]
                        and x.get("complete")}
                if "legacy" in pair and "modern" in pair:
                    pairs.append(pair["modern"] - pair["legacy"])
            report["paired_effects"][f"archive-{'zero' if zero else 'normal'}"] = dict(
                modern_minus_legacy_seconds=pairs, median=statistics.median(pairs) if pairs else None)
    candidate = "modern" if windows else "copy"
    candidate_trials = [x for x in report["trials"] if x["restore_mode"] == candidate and not x["zero_analysis"]]
    report["candidate_integrity"] = all(x.get("complete") and x.get("product_integrity") and x["target_after_sha256"] == original[target][1]
                                       for x in candidate_trials) and len(candidate_trials) == args.rounds + 1
    report["all_comparisons_complete"] = (len(report["trials"]) == len(cells) * (args.rounds + 1)
                                          and all(x.get("complete") for x in report["trials"]))
    # A completed experiment is not an automatic performance acceptance decision.
    report["status"] = "COMPLETE" if report["candidate_integrity"] and report["all_comparisons_complete"] else "INCOMPLETE_OR_FAILED"
    save()
    return 0 if report["status"] == "COMPLETE" else 1

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--engine", required=True, type=Path)
    parser.add_argument("--build", required=True, type=Path)
    parser.add_argument("--target", required=True, choices=("Windows", "Android"))
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--rounds", type=int, default=5)
    parser.add_argument("--budget-minutes", type=int, default=160)
    parser.add_argument("--seed-timeout-seconds", type=int, default=7200)
    parser.add_argument("--bundle-metadata", required=True, type=Path)
    args = parser.parse_args()
    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=True)
    report = dict(status="INCOMPLETE", seed=[], archives={}, trials=[])
    try:
        return execute(args, report, out)
    except Exception as exc:
        report["error"] = f"{type(exc).__name__}: {exc}"
        print(report["error"], flush=True)
        return 1
    finally:
        dump(out / "report.json", report)

if __name__ == "__main__":
    raise SystemExit(main())
