#!/usr/bin/env python3
# Copyright (c) Contributors to the Open 3D Engine Project.
# SPDX-License-Identifier: Apache-2.0 OR MIT
"""Transfer a verified AP runtime between isolated build and comparison jobs."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import zipfile

HEAD = "ce0ac419d7af988d926a4166b39cace2050390fb"
AR_RUN = 47336659079
ARTIFACTS = {
    "Windows": (15845014771, "ff39acbb198817fd184c384ddf3255175a547531e2de1d74e2179be78df1caec"),
    "Android": (15850855319, "5545029c09cbe4b2e83800c74a3968238d17a710b81976d4d31585d0a4b83fb5"),
}
ROOTS = (".ccache", ".o3de/python/downloaded_packages", "3rdParty/downloaded_packages", "AutomatedTesting/Cache")

def sha(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()

def dump(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")

def executable():
    if os.name == "nt":
        p = Path(os.environ["ProgramFiles"]) / "7-Zip/7z.exe"
        if not p.is_file():
            raise RuntimeError("Missing 7-Zip")
        return str(p)
    return "tar"

def checked(argv, cwd, timeout=1800):
    print("Running:", argv, flush=True)
    subprocess.run(argv, cwd=cwd, timeout=timeout, check=True)

def current_head(root):
    return subprocess.check_output(["git", "-C", str(root), "rev-parse", "HEAD"], text=True).strip()

def binary_path(root, target):
    return root / ("build/windows/bin/profile/AssetProcessorBatch.exe" if target == "Windows"
                   else "build/linux/bin/profile/AssetProcessorBatch")

def seed(root, target, evidence):
    artifact_id, digest = ARTIFACTS[target]
    result = dict(status="UNAVAILABLE", upstream_run=AR_RUN, artifact_id=artifact_id,
                  expected_zip_sha256=digest, target=target)
    area = evidence / "seed-download"
    area.mkdir(parents=True, exist_ok=True)
    archive_zip = area / "cache.zip"
    archive_tar = area / "cache.tar"
    touched = False
    try:
        # Use only the runner's scoped token (or an explicitly provisioned read-only token).
        # gh writes the binary response to a file; no credential is printed.
        with archive_zip.open("wb") as out, (evidence / "seed-download.stderr.log").open("wb") as err:
            response = subprocess.run(["gh", "api", f"repos/o3de/o3de/actions/artifacts/{artifact_id}/zip"],
                                      stdout=out, stderr=err, timeout=1200, check=False)
        if response.returncode:
            raise RuntimeError(f"AR artifact download failed (gh exit {response.returncode})")
        actual = sha(archive_zip)
        result["downloaded_zip_sha256"] = actual
        if actual != digest:
            raise RuntimeError("Pinned AR artifact digest mismatch")
        with zipfile.ZipFile(archive_zip) as z:
            files = [x for x in z.infolist() if not x.is_dir()]
            if len(files) != 1 or files[0].filename != "cache.tar":
                raise RuntimeError("Unexpected upstream artifact members")
            with z.open(files[0]) as source, archive_tar.open("wb") as out:
                shutil.copyfileobj(source, out, 1024 * 1024)
        archive_zip.unlink()
        result["cache_tar_sha256"] = sha(archive_tar)
        touched = True
        if target == "Windows":
            checked([executable(), "x", "-ttar", "-y", f"-o{root}", str(archive_tar)], root)
        else:
            checked(["tar", "-xpf", str(archive_tar)], root)
        cache = root / "AutomatedTesting/Cache"
        if not cache.is_dir() or not any(cache.iterdir()):
            raise RuntimeError("Pinned artifact contains no project cache")
        result["status"] = "RESTORED"
    except Exception as exc:
        result["error"] = f"{type(exc).__name__}: {exc}"
        print("AR cache unavailable; cold seed fallback:", result["error"], flush=True)
        if touched:
            for name in ROOTS:
                path = root / name
                if path.is_dir():
                    shutil.rmtree(path)
    finally:
        for p in (archive_zip, archive_tar):
            p.unlink(missing_ok=True)
        dump(evidence / "seed.json", result)
    print(json.dumps(result), flush=True)
    if "GITHUB_OUTPUT" in os.environ:
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as out:
            out.write("restored=" + str(result["status"] == "RESTORED").lower() + "\n")

def pack(root, target, evidence, bundle):
    bundle.mkdir(parents=True, exist_ok=True)
    source = root / ("build/windows/bin/profile" if target == "Windows" else "build/linux/bin/profile")
    binary = binary_path(root, target)
    if not binary.is_file():
        raise RuntimeError("Native AP binary missing")
    cache = root / "AutomatedTesting/Cache"
    cache.mkdir(parents=True, exist_ok=True)
    seed_meta = json.loads((evidence / "seed.json").read_text(encoding="utf-8"))
    populated = any(cache.iterdir())
    if populated and seed_meta["status"] != "RESTORED":
        raise RuntimeError("Unexpected populated cache in build-only job")
    if target == "Windows":
        archive = bundle / "runtime.7z"
        checked([executable(), "a", "-t7z", "-mx=1", "-mmt=4", "-xr!*.pdb", str(archive),
                 str(source.relative_to(root))], root)
        # Never apply the runtime debug-symbol exclusion to cached asset products.
        checked([executable(), "a", "-t7z", "-mx=1", "-mmt=4", str(archive),
                 "AutomatedTesting/Cache"], root)
    else:
        archive = bundle / "runtime.tar"
        checked(["tar", "--format=posix", "--exclude=*.debug", "-cpf", str(archive),
                 str(source.relative_to(root))], root)
        checked(["tar", "--format=posix", "-rpf", str(archive), "AutomatedTesting/Cache"], root)
    meta = dict(head=HEAD, target=target, source_path=str(root), seed=seed_meta,
                seed_cache_present=populated, archive=archive.name, runtime_sha256=sha(archive),
                binary_sha256=sha(binary), excluded_symbols="*.pdb" if target == "Windows" else "*.debug",
                runner_image=os.environ.get("ImageVersion"))
    dump(bundle / "metadata.json", meta)
    print(json.dumps(meta), flush=True)

def unpack(root, target, bundle, evidence):
    meta = json.loads((bundle / "metadata.json").read_text(encoding="utf-8"))
    for key, env_key in (("runtime_sha256", "PR20230_PIN_RUNTIME_SHA256"),
                         ("binary_sha256", "PR20230_PIN_BINARY_SHA256")):
        expected = os.environ.get(env_key)
        if expected and meta.get(key) != expected:
            raise RuntimeError(f"Prior runtime provenance mismatch: {key}")
    if meta["head"] != HEAD or meta["target"] != target or meta["source_path"] != str(root):
        raise RuntimeError("Runtime bundle path/revision mismatch")
    name = "runtime.7z" if target == "Windows" else "runtime.tar"
    if meta["archive"] != name:
        raise RuntimeError("Unexpected runtime bundle")
    archive = bundle / name
    if sha(archive) != meta["runtime_sha256"]:
        raise RuntimeError("Runtime bundle digest mismatch")
    cache = root / "AutomatedTesting/Cache"
    if cache.is_dir() and any(cache.iterdir()):
        raise RuntimeError("Unexpected preexisting comparison cache")
    # Configure the identical source checkout before this extraction, so 3rd-party
    # packages and generated CMake paths exist on the new runner.
    if target == "Windows":
        checked([executable(), "x", "-y", f"-o{root}", str(archive)], root)
    else:
        checked(["tar", "-xpf", str(archive)], root)
    if sha(binary_path(root, target)) != meta["binary_sha256"]:
        raise RuntimeError("Native binary digest mismatch")
    if bool(cache.is_dir() and any(cache.iterdir())) != bool(meta["seed_cache_present"]):
        raise RuntimeError("Seed cache state differs from build bundle")
    evidence.mkdir(parents=True, exist_ok=True)
    dump(evidence / "bundle-metadata.json", meta)
    archive.unlink()
    print(json.dumps(meta), flush=True)

def main():
    p = argparse.ArgumentParser()
    p.add_argument("operation", choices=("seed", "pack", "unpack"))
    p.add_argument("--engine", required=True, type=Path)
    p.add_argument("--target", required=True, choices=("Windows", "Android"))
    p.add_argument("--evidence", required=True, type=Path)
    p.add_argument("--bundle", type=Path)
    args = p.parse_args()
    root = args.engine.resolve(strict=True)
    expected = "b0ce95302c8a325405b7469fa7f3c38d8f4c69ec"
    if current_head(root) != expected or args.operation != "unpack":
        raise RuntimeError("Wrong engine checkout or unsupported operation")
    changed = subprocess.check_output(["git", "-C", str(root), "diff", "--name-only", "HEAD^", "HEAD"], text=True).splitlines()
    parent = subprocess.check_output(["git", "-C", str(root), "rev-parse", "HEAD^"], text=True).strip()
    if parent != HEAD or set(changed) != {"scripts/build/Platform/Windows/build_config.json",
                                          "scripts/build/Platform/Android/build_config.json"}:
        raise RuntimeError("Prior runtime is not source-equivalent")
    if (os.name == "nt") != (args.target == "Windows"):
        raise RuntimeError("Wrong runner")
    evidence = args.evidence.resolve()
    evidence.mkdir(parents=True, exist_ok=True)
    if args.operation == "seed":
        seed(root, args.target, evidence)
    elif args.operation == "pack":
        pack(root, args.target, evidence, args.bundle.resolve())
    else:
        unpack(root, args.target, args.bundle.resolve(), evidence)

if __name__ == "__main__":
    main()
