# Copyright (c) Contributors to the Open 3D Engine Project.
# SPDX-License-Identifier: Apache-2.0 OR MIT
"""Read-only qualification of build-node locks under newer CPython versions.

Never install into the runner's system interpreter. Generated comparison locks,
downloads and environments are temporary. Missing wheels and hashes are
reported separately; no legacy dependency is removed to make a job pass.
"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import ssl
import subprocess
import sys
import tempfile
import venv

ROOT = Path(__file__).resolve().parents[3]
PLATFORMS = ROOT / "scripts/build/build_node/Platform"
ENGINE = ROOT / "python/requirements.txt"
PIN = re.compile(
    r"(?m)^([A-Za-z0-9_.-]+)==[^\n]+(?:\n[ \t]+--hash=sha256:[0-9a-f]{64}[^\n]*)*"
)
AWS = {"boto3", "botocore", "s3transfer", "urllib3"}
# Exact indirect dependencies needed by the AWS SDK and Requests. Do not
# replace existing compatible pins except for the four AWS/HTTP target pins.
CLOSURE = {
    "botocore", "s3transfer", "jmespath", "python-dateutil", "six",
    "certifi", "charset-normalizer", "idna",
}


def canonical(name):
    return re.sub(r"[-_.]+", "-", name).lower()


def blocks(path):
    text = path.read_text(encoding="utf-8")
    result = {}
    for match in PIN.finditer(text):
        name = canonical(match.group(1))
        if name in result:
            raise ValueError(f"Duplicate pin {name} in {path}")
        result[name] = match.group()
    # Reject silent omissions if the lock stops being a plain pinned file.
    for line in text.splitlines():
        s = line.strip()
        if s and not s.startswith(("#", "--hash=")) and not PIN.match(line):
            raise ValueError(f"Unsupported lock syntax in {path}: {line}")
    if not result:
        raise ValueError(f"No package pins in {path}")
    return result


def emit(kind, **data):
    print(json.dumps({"kind": kind, **data}, sort_keys=True), flush=True)


def run(exe, args):
    result = subprocess.run([str(exe), "-m", "pip", *args],
                            text=True, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, timeout=180)
    print(result.stdout, flush=True)
    return result.returncode


def candidate(original):
    engine = blocks(ENGINE)
    result = dict(original)
    for name in sorted(AWS | CLOSURE):
        if name in AWS or name not in result:
            block = engine[name]
            if "--hash=sha256:" not in block:
                raise ValueError(f"Missing verified engine hash for {name}")
            result[name] = block
    assert set(original) <= set(result), "A legacy package was dropped"
    return result


def write_lock(path, pins):
    path.write_text("\n".join(pins.values()) + "\n", encoding="utf-8")
    return path


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("platform", choices=("Windows", "Linux", "Common"))
    parser.add_argument("--variant", choices=("original", "aligned"), required=True)
    args = parser.parse_args()
    if args.platform == "Common":
        if sys.platform != "darwin":
            raise RuntimeError("Common lock's macOS consumer must be tested on macOS")
        import platform
        if platform.machine().lower() not in ("arm64", "aarch64"):
            raise RuntimeError("Only Apple Silicon is supported")
    elif args.platform == "Windows" and sys.platform != "win32":
        raise RuntimeError("Windows lock must be tested on Windows")
    elif args.platform == "Linux" and not sys.platform.startswith("linux"):
        raise RuntimeError("Linux lock must be tested on Linux")
    source = PLATFORMS / args.platform / "requirements.txt"
    original = blocks(source)
    pins = candidate(original) if args.variant == "aligned" else original
    emit("environment", python=sys.version, openssl=ssl.OPENSSL_VERSION,
         platform=args.platform, variant=args.variant,
         source_sha256=hashlib.sha256(source.read_bytes()).hexdigest(),
         engine_sha256=hashlib.sha256(ENGINE.read_bytes()).hexdigest())
    emit("pins", before={n: v.splitlines()[0].strip().rstrip("\\").strip() for n, v in original.items()},
         after={n: v.splitlines()[0].strip().rstrip("\\").strip() for n, v in pins.items()})
    with tempfile.TemporaryDirectory(prefix="o3de-build-node-") as tmp:
        root = Path(tmp)
        environment = root / "venv"
        venv.EnvBuilder(with_pip=True).create(environment)
        exe = environment / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
        if run(exe, ["install", "--upgrade", "pip"]) != 0:
            raise SystemExit("Unable to initialize isolated pip")

        lock = source if args.variant == "original" else write_lock(root / "aligned.txt", pins)
        # Diagnose the complete graph independently from per-distribution
        # coverage. No source builds or unverified installs are permitted.
        resolution = run(exe, ["install", "--dry-run", "--ignore-installed",
                               "--only-binary=:all:", "--require-hashes",
                               "--report", str(root / "resolution.json"), "-r", str(lock)])
        emit("strict_resolution", exit_code=resolution)

        failures = {}
        for name, block in sorted(pins.items()):
            if "--hash=sha256:" not in block:
                failures[name] = "missing_hash"
                emit("wheel", name=name, status="missing_hash")
                continue
            one = write_lock(root / "one.txt", {name: block})
            wheel_dir = root / "wheels" / name
            wheel_dir.mkdir(parents=True)
            code = run(exe, ["download", "--no-deps", "--only-binary=:all:",
                             "--require-hashes", "-r", str(one), "--dest", str(wheel_dir)])
            if code:
                failures[name] = "wheel_or_hash_check_failed"
            else:
                wheels = sorted(wheel_dir.glob("*.whl"))
                if not wheels:
                    failures[name] = "no_wheel_downloaded"
                else:
                    emit("wheel_files", name=name, filenames=[w.name for w in wheels])
            emit("wheel", name=name, status=failures.get(name, "pass"))

        # A resolver failure does not prevent the inventory from identifying
        # subsequent independent blockers. All failures still fail this job.
        emit("inventory_summary", total=len(pins), failures=failures)
        if resolution or failures:
            raise SystemExit("Migration lock has unresolved dependencies, hashes or wheels")

        # Only install after the exact full lock passes strict resolution.
        if run(exe, ["install", "--only-binary=:all:", "--require-hashes", "-r", str(lock)]):
            raise SystemExit("Full isolated install failed")
        if run(exe, ["check"]):
            raise SystemExit("pip check failed")
        imports = {"boto3": "boto3", "botocore": "botocore",
                   "s3transfer": "s3transfer", "urllib3": "urllib3",
                   "requests": "requests", "psutil": "psutil",
                   "pywin32": "win32api", "pyyaml": "yaml",
                   "markupsafe": "markupsafe", "jinja2": "jinja2",
                   "pyxb": "pyxb.binding.basis", "pygithub": "github",
                   "p4python": "P4", "tempfile2": "tempfile2", "traceback2": "traceback2"}
        modules = [module for name, module in imports.items() if name in pins]
        probe = ("import importlib, json, sys; "
                 "print(json.dumps({m: str(importlib.import_module(m).__file__) "
                 "for m in sys.argv[1:]}))")
        subprocess.run([str(exe), "-c", probe, *modules], check=True, timeout=60)
        emit("qualification", status="pass", imported=modules)


if __name__ == "__main__":
    main()
