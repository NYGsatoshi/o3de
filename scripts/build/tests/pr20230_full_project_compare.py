#!/usr/bin/env python3
# Copyright (c) Contributors to the Open 3D Engine Project.
# SPDX-License-Identifier: Apache-2.0 OR MIT
"""Controlled, full AutomatedTesting AP comparison. Test-only; never uploads a cache."""
import argparse
from collections import Counter
from contextlib import closing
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
                missing=missing, extra=extra, changed=changed,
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
                catalog_read={platform: int(count) for count, platform in re.findall(
                    r"Catalog: Read (\d+) assets from database for (\S+) in", text)},
                catalog_saved={platform: int(count) for platform, count in re.findall(
                    r"AssetProcessor: Saved (\S+) catalog containing (\d+) assets", text)},
                processing_jobs=sorted(Counter(re.findall(
                    r"^AssetProcessor: Processing (.+?)\.\.\.\s*$", text, re.M)).items()),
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

def catalog_database(cache):
    """Canonical database records; not a decoder for the binary AssetRegistry."""
    db = cache / "assetdb.sqlite"
    with closing(sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
        if conn.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
            raise RuntimeError("Asset database failed SQLite quick_check")
        queries = {
            "products": """SELECT j.Platform, p.ProductName, hex(s.SourceGuid), p.SubID,
                hex(p.AssetType), hex(p.LegacyGuid), p.Flags
                FROM Products p JOIN Jobs j ON j.JobID=p.JobPK
                JOIN Sources s ON s.SourceID=j.SourcePK""",
            "dependencies": """SELECT j.Platform, p.ProductName, hex(s.SourceGuid), p.SubID,
                hex(d.DependencySourceGuid), d.DependencySubID, d.Platform, d.DependencyFlags,
                d.UnresolvedPath, d.UnresolvedDependencyType, d.FromAssetId
                FROM ProductDependencies d JOIN Products p ON p.ProductID=d.ProductPK
                JOIN Jobs j ON j.JobID=p.JobPK JOIN Sources s ON s.SourceID=j.SourcePK""",
            "legacy_subids": """SELECT j.Platform, p.ProductName, hex(s.SourceGuid), p.SubID, l.SubID
                FROM LegacySubIDs l JOIN Products p ON p.ProductID=l.ProductPK
                JOIN Jobs j ON j.JobID=p.JobPK JOIN Sources s ON s.SourceID=j.SourcePK""",
        }
        return {name: sorted(json.dumps(row, separators=(",", ":")) for row in conn.execute(query))
                for name, query in queries.items()}

def database_delta(expected, actual):
    result = {}
    for name in expected:
        a, b = Counter(expected[name]), Counter(actual[name])
        result[name] = {"equal": a == b, "removed": sorted((a-b).elements()),
                        "added": sorted((b-a).elements()), "records": len(actual[name])}
    return result

def file_metadata(root):
    result = {}
    for p in [root, *root.rglob("*")]:
        st = p.stat()
        result[p.relative_to(root).as_posix()] = {
            "directory": p.is_dir(), "mtime_ns": st.st_mtime_ns,
            "ctime_ns": st.st_ctime_ns,
            "birthtime_ns": getattr(st, "st_birthtime_ns", None),
            "file_attributes": getattr(st, "st_file_attributes", None),
            "mode": st.st_mode,
        }
    return result

def tracked_product(cache, platforms):
    db = cache / "assetdb.sqlite"
    if not db.is_file():
        raise RuntimeError(f"Asset database not found: {db}")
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
        print(json.dumps({k: v for k, v in result.items() if k not in ("diagnostics", "processing_jobs")}), flush=True)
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
    catalog_paths = {platform + "/assetcatalog.xml" for platform in platforms}
    baseline_counts = report["seed"][-1]["catalog_saved"]
    if set(baseline_counts) != set(platforms) or not catalog_paths <= original.keys():
        raise RuntimeError("Seed did not save every platform catalog")
    baseline_database = catalog_database(cache)
    dump(out / "snapshot.database.json", baseline_database)
    report["catalog_validation"] = "Binary AssetRegistry bytes, native save counts and logical SQLite records are checked separately; binary semantic equivalence is not claimed."
    report["snapshot_catalog_counts"] = baseline_counts
    for rel in sorted(catalog_paths):
        dest = out / "catalogs" / "snapshot" / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(cache / rel, dest)
    if windows:
        dump(out / "snapshot.metadata.json", file_metadata(snap / "Cache"))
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
        elif mode.removesuffix("-intermediate-copy") in archives:
            archive_mode = mode.removesuffix("-intermediate-copy")
            archive = archives[archive_mode]
            argv = ([str(tar), "-xvpf", str(archive)] if archive_mode == "legacy" else
                    [str(seven), "x", "-ttar", "-y", f"-o{engine}", str(archive)])
            rc, seconds = run_command(argv, engine, env, out / f"{label}.extract.log", 1200)
        else:
            raise RuntimeError(f"{mode} archive creation failed")
        if rc == 0 and mode.endswith("-intermediate-copy"):
            # Diagnostic intervention only; never count it as a production TAR trial.
            intermediate = cache / "Intermediate Assets"
            source = snap / "Cache" / "Intermediate Assets"
            if not source.is_dir():
                raise RuntimeError("No intermediate source cache")
            clear(intermediate)
            shutil.copytree(source, intermediate)
        if windows and (label.startswith("intact-1-") or label.startswith("diagnostic-")):
            dump(out / f"{label}.metadata.json", file_metadata(cache))
        actual = manifest(cache) if cache.is_dir() else {}
        diff = compare(original, actual)
        dump(out / f"{label}.restored.manifest.json", actual)
        return dict(exit_code=rc, seconds=seconds, **diff)

    # Six Windows conditions (four production-factor cells plus a direct-copy control).
    # Android's archive path is unchanged: use two direct-copy conditions.
    modes = ["legacy", "modern", "copy"] if windows else ["copy"]
    cells = [(m, z) for m in modes for z in (True, False)]
    def payload(man):
        return {k: v for k, v in man.items()
                if k.split("/")[0] in {*platforms, "Intermediate Assets"} and k not in catalog_paths}
    expected_products = payload(original)
    report["diagnostics"] = []

    def trial(round_number, mode, zero, missing, diagnostic=False):
        prefix = "diagnostic" if diagnostic else ("missing" if missing else "intact")
        label = f"{prefix}-{round_number}-{mode}-{'zero' if zero else 'normal'}"
        entry = dict(label=label, round=round_number, restore_mode=mode, zero_analysis=zero,
                     deliberately_missing=missing)
        (report["diagnostics"] if diagnostic else report["trials"]).append(entry)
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
            products = payload(after)
            entry["products_after"] = compare(expected_products, products)
            dump(out / f"{label}.after.manifest.json", after)
            db_after = catalog_database(cache)
            delta = database_delta(baseline_database, db_after)
            dump(out / f"{label}.database-delta.json", delta)
            entry["database_delta"] = {k: {"equal": v["equal"], "removed_count": len(v["removed"]),
                                            "added_count": len(v["added"]), "records": v["records"]}
                                       for k, v in delta.items()}
            entry["catalogs"] = {}
            for rel in sorted(catalog_paths):
                dest = out / "catalogs" / label / rel
                dest.parent.mkdir(parents=True, exist_ok=True)
                if rel in after:
                    shutil.copy2(cache / rel, dest)
                platform = rel.split("/")[0]
                entry["catalogs"][platform] = {
                    "present": rel in after,
                    "before_sha256": original[rel][1],
                    "after_sha256": after[rel][1] if rel in after else None,
                    "read_count": entry["ap"]["catalog_read"].get(platform),
                    "saved_count": entry["ap"]["catalog_saved"].get(platform),
                    "seed_count": baseline_counts[platform],
                }
            entry["catalog_records_stable"] = (
                all(v["equal"] for v in delta.values()) and
                all(v["present"] and v["read_count"] == v["saved_count"] == v["seed_count"]
                    for v in entry["catalogs"].values()))
            entry["target_after_sha256"] = after[target][1] if target in after else None
            entry["complete"] = entry["ap"]["complete"]
            # Retain diagnostics and every product mismatch, not merely the selected product.
            entry["product_integrity"] = entry["products_after"]["equal"]
        except Exception as exc:
            entry["complete"] = False
            entry["error"] = str(exc)
        finally:
            save()
            brief = {k: v for k, v in entry.items() if k != "ap"}
            if "products_after" in brief:
                brief["products_after"] = {k: v for k, v in brief["products_after"].items()
                                           if k not in ("missing", "extra", "changed")}
            print(json.dumps(brief), flush=True)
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

    if windows:
        for mode in ("legacy", "modern"):
            if time.monotonic() >= deadline:
                raise RuntimeError("Experiment budget exhausted before diagnostic controls")
            trial(1, mode + "-intermediate-copy", False, False, diagnostic=True)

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
    report["candidate_integrity"] = all(x.get("complete") and x.get("product_integrity") and x.get("catalog_records_stable") and x["target_after_sha256"] == original[target][1]
                                       for x in candidate_trials) and len(candidate_trials) == args.rounds + 1
    report["all_comparisons_complete"] = (len(report["trials"]) == len(cells) * (args.rounds + 1)
                                          and all(x.get("complete") for x in report["trials"]))
    report["diagnostic_controls_complete"] = all(x.get("complete") for x in report["diagnostics"])
    if windows:
        report["archive_pair_details"] = []
        for i in range(1, args.rounds + 1):
            pair = {x["restore_mode"]: x for x in report["trials"]
                    if x["round"] == i and not x["zero_analysis"] and not x["deliberately_missing"]
                    and x.get("complete")}
            if not {"legacy", "modern"} <= pair.keys():
                continue
            old, new = pair["legacy"], pair["modern"]
            a, b = dict(old["ap"]["processing_jobs"]), dict(new["ap"]["processing_jobs"])
            changed_old = set(old["products_after"]["changed"])
            changed_new = set(new["products_after"]["changed"])
            report["archive_pair_details"].append({
                "round": i, "job_count_delta": new["ap"]["processed_assets"] - old["ap"]["processed_assets"],
                "error_count_delta": new["ap"]["reported_errors"] - old["ap"]["reported_errors"],
                "old_only_jobs": sorted((Counter(a)-Counter(b)).elements()),
                "new_only_jobs": sorted((Counter(b)-Counter(a)).elements()),
                "old_only_changed_products": sorted(changed_old - changed_new),
                "new_only_changed_products": sorted(changed_new - changed_old),
                "catalog_counts_equal": old["ap"]["catalog_saved"] == new["ap"]["catalog_saved"],
            })
    # A completed experiment is not an automatic performance acceptance decision.
    if not report["all_comparisons_complete"] or not report["diagnostic_controls_complete"]:
        report["status"] = "INCOMPLETE"
    elif not report["candidate_integrity"]:
        report["status"] = "FINDINGS_REQUIRE_REVIEW"
    else:
        report["status"] = "COMPLETE"
    print(json.dumps({"status": report["status"], "summary": report["summary"],
                      "paired_effects": report["paired_effects"]}), flush=True)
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
