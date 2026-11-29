# Copyright (c) Contributors to the Open 3D Engine Project.
# For complete copyright and license terms please see the LICENSE at the root of this distribution.
# SPDX-License-Identifier: Apache-2.0 OR MIT

"""Fork-only validation; not intended for the upstream change."""
import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import sys
from urllib.request import urlopen
import zipfile

ROOT = Path(__file__).resolve().parents[3]
LOCK = ROOT / "python/requirements.txt"
BASE = "7181a2633c77fffb63123c47752bef110b2bb01a"
CANDIDATE = "8c844fd36593f54559773b89cd8e2e4e29e63e25"
REPORT = ROOT / "pillow-validation-results"
BLOCK = re.compile(
    rb"(?mi)^pillow==([^\r\n \t]+)[ \t]*\\(?:\r?\n[ \t]+--hash=sha256:[a-f0-9]{64}(?:[ \t]+\\)?)+"
)
HASH = re.compile(rb"--hash=sha256:([a-f0-9]{64})")
PLATFORMS = (
    "win_amd64",
    "manylinux_2_27_x86_64.manylinux_2_28_x86_64",
    "manylinux_2_27_aarch64.manylinux_2_28_aarch64",
    "macosx_11_0_arm64",
)


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT)


def pin(data, version):
    matches = list(BLOCK.finditer(data))
    require(len(matches) == 1, "Expected exactly one hash-pinned Pillow entry")
    entry = matches[0]
    require(entry.group(1).decode() == version, "Unexpected Pillow version")
    hashes = [h.decode() for h in HASH.findall(entry.group())]
    require(len(hashes) == len(set(hashes)), "Duplicate hash")
    return entry.group(), set(hashes)


def checked_locks():
    base = git("show", BASE + ":python/requirements.txt")
    candidate = git("show", CANDIDATE + ":python/requirements.txt")
    require(LOCK.read_bytes().replace(b"\r\n", b"\n") == candidate.replace(b"\r\n", b"\n"),
            "Worktree does not match the exact candidate lock")
    pin(base, "12.3.0")
    pin(candidate, "13.0.0")
    require(BLOCK.sub(b"<PILLOW>", base) == BLOCK.sub(b"<PILLOW>", candidate),
            "Unrelated lockfile content changed")
    return base, candidate


def audit():
    base, candidate = checked_locks()
    result = {}
    for version, data, minors in [
        ("12.3.0", base, range(10, 16)),
        ("13.0.0", candidate, range(11, 16)),
    ]:
        _, hashes = pin(data, version)
        with urlopen("https://pypi.org/pypi/pillow/" + version + "/json", timeout=45) as response:
            meta = json.load(response)
        require(meta["info"]["version"] == version, "PyPI version mismatch")
        expected_names = {
            f"pillow-{version}-cp3{minor}-cp3{minor}-{target}.whl"
            for minor in minors for target in PLATFORMS
        }
        files = {
            item["filename"]: item["digests"]["sha256"]
            for item in meta["urls"]
            if item["filename"] in expected_names and not item["yanked"]
            and item["packagetype"] == "bdist_wheel"
        }
        result[version] = {
            "requires_python": meta["info"]["requires_python"],
            "license_expression": meta["info"].get("license_expression"),
            "expected_filenames": sorted(expected_names),
            "matched_files": files,
            "missing_filenames": sorted(expected_names - set(files)),
            "missing_hashes": sorted(set(files.values()) - hashes),
            "unexpected_hashes": sorted(hashes - set(files.values())),
        }
        print(json.dumps(result[version], indent=2), flush=True)
    (REPORT / "pypi-audit.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    grep = subprocess.run(
        ["git", "grep", "-n", "-E", r"from[[:space:]]+PIL|import[[:space:]]+PIL|Pillow",
         CANDIDATE, "--", "*.py"], cwd=ROOT, capture_output=True, text=True,
        encoding="utf-8", errors="replace"
    )
    require(grep.returncode in (0, 1), f"git grep failed: {grep.stderr}")
    (REPORT / "pillow-source-usage.txt").write_text(grep.stdout, encoding="utf-8")
    print(grep.stdout, flush=True)
    for version, info in result.items():
        require(not any(info[k] for k in ("missing_filenames", "missing_hashes", "unexpected_hashes")),
                f"Official wheel set mismatch for {version}; see pypi-audit.json")


def execute(args):
    print("RUN:", args, flush=True)
    return subprocess.run(args, cwd=ROOT, check=False).returncode


def o3de_python(*args):
    if os.name == "nt":
        return ["cmd.exe", "/d", "/c", "call", r"python\python.cmd", *args]
    return ["bash", "python/python.sh", *args]


def bootstrap():
    if os.name == "nt":
        return execute(["cmd.exe", "/d", "/c", "call", r"python\get_python.bat"])
    return execute(["bash", "python/get_python.sh"])


def runtime(version):
    import PIL
    from PIL import Image, ImageChops, ImageDraw, ImageFont, ImageOps, features, _imaging

    require(sys.version_info[:3] == (3, 15, 2), f"Wrong engine Python: {sys.version}")
    require(PIL.__version__ == version, f"Wrong Pillow: {PIL.__version__}")
    print("Python:", sys.version, "Pillow:", PIL.__version__, "native:", _imaging.__file__, flush=True)
    features.pilinfo()
    source = Image.new("RGBA", (17, 13), (24, 100, 170, 255))
    ImageDraw.Draw(source).rectangle((2, 2, 7, 7), fill=(200, 90, 31, 255))
    for fmt, mode in [("PNG", "RGBA"), ("TIFF", "RGBA"), ("TGA", "RGBA"), ("BMP", "RGB")]:
        original = source.convert(mode)
        payload = io.BytesIO()
        original.save(payload, format=fmt)
        payload.seek(0)
        with Image.open(payload) as decoded:
            decoded.load()
            require(decoded.format == fmt and decoded.size == original.size, f"{fmt}: incorrect metadata")
            require(ImageChops.difference(decoded.convert(mode), original).getbbox(alpha_only=False) is None,
                    f"{fmt}: pixel mismatch")
        print(f"PASS {fmt} lossless round-trip", flush=True)
    payload = io.BytesIO()
    Image.new("RGB", (32, 32), (30, 90, 140)).save(payload, "JPEG", quality=95)
    payload.seek(0)
    with Image.open(payload) as decoded:
        decoded.load()
        require(decoded.format == "JPEG" and decoded.size == (32, 32), "JPEG metadata")
        require(max(abs(a-b) for a, b in zip(decoded.getpixel((16, 16)), (30, 90, 140))) <= 3,
                "JPEG color tolerance")
    payload = io.BytesIO()
    frames = [Image.new("RGB", (16, 16), color) for color in ("red", "blue")]
    frames[0].save(payload, "GIF", save_all=True, append_images=frames[1:], duration=100, loop=0)
    payload.seek(0)
    with Image.open(payload) as decoded:
        require(decoded.n_frames == 2, "GIF frame count")
        decoded.seek(1)
        require(decoded.convert("RGB").getpixel((0, 0)) == (0, 0, 255), "GIF frame color")
    require(ImageOps.contain(source, (8, 8)).size == (8, 6), "Resize")
    require(ImageOps.exif_transpose(source).size == source.size, "EXIF")
    ImageDraw.Draw(source).text((1, 1), "O3DE", font=ImageFont.load_default(), fill="white")
    print("PASS JPEG/GIF/resize/EXIF/font rendering", flush=True)
    shader_pixel_regression(version)



def shader_pixel_regression(version):
    """Execute the original screenshot-checking function; only engine buses are mocked."""
    import ast
    import tempfile
    from types import SimpleNamespace
    import numpy as np
    from PIL import Image

    path = ROOT / "AutomatedTesting/Levels/ShaderReloadTest/shader_reload_test.py"
    source = path.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(path))
    functions = [node for node in tree.body if isinstance(node, ast.FunctionDef)
                 and node.name in ("UpdateShaderAndTestPixelResult", "ValidateImageExtension")]
    require(len(functions) == 2, "ShaderReloadTest source changed")
    extensions = next(node for node in tree.body if isinstance(node, ast.Assign)
                      and any(isinstance(target, ast.Name)
                              and target.id == "SUPPORTED_IMAGE_FILE_EXTENSIONS" for target in node.targets))
    expected = (0, 152, 15)
    cases = []
    with tempfile.TemporaryDirectory() as temporary:
        for suffix in (".ppm", ".bmp", ".tiff", ".tif", ".png"):
            for matching in (True, False):
                captures = []
                color = expected if matching else (0, 1, 155)

                def capture(*args):
                    require(args[1] == "CaptureScreenshot", "Unexpected bus command")
                    Image.new("RGB", (17, 13), color).save(args[2])
                    captures.append(args[2])
                    return SimpleNamespace(IsSuccess=lambda: True)

                namespace = {
                    "os": os, "np": np, "Image": Image,
                    "FlipShaderColor": lambda unused: expected,
                    "azgeneral": SimpleNamespace(idle_wait=lambda unused: None),
                    "azatom": SimpleNamespace(FrameCaptureRequestBus=capture),
                    "azbus": SimpleNamespace(Broadcast=object()),
                }
                executable = ast.Module(body=[extensions, *functions], type_ignores=[])
                exec(compile(executable, str(path), "exec"), namespace)
                shot = str(Path(temporary) / ("capture" + suffix))
                require(namespace["ValidateImageExtension"](shot), "Unsupported expected extension")
                observed = namespace["UpdateShaderAndTestPixelResult"]("unused", 0, 1, shot, 0, 0)
                require(bool(observed) == matching, f"{suffix}: incorrect pixel comparison")
                require(len(captures) == (1 if matching else 2), f"{suffix}: incorrect retry count")
                cases.append({"extension": suffix, "matching": matching, "captures": len(captures)})
    require(len(cases) == 10, "Incomplete shader cases")
    # Keep a separate record for each version even in the upgrade job.
    (REPORT / ("shader-pixel-" + version + ".json")).write_text(
        json.dumps({"scope": "real source function with mocked Editor buses",
                    "numpy": np.__version__, "pillow": version, "cases": cases}, indent=2),
        encoding="utf-8")
    print(f"PASS ShaderReloadTest pixel path: {len(cases)} cases with NumPy {np.__version__}", flush=True)


def verify_installed(version, label, data):
    entry, hashes = pin(data, version)
    req = REPORT / (label + "-pillow.txt")
    req.write_bytes(entry + b"\n")
    destination = REPORT / (label + "-wheel")
    destination.mkdir(exist_ok=False)
    require(execute(o3de_python(
        "-m", "pip", "download", "--no-deps", "--only-binary=:all:",
        "--require-hashes", "--no-cache-dir", "-r", str(req.relative_to(ROOT)),
        "-d", str(destination.relative_to(ROOT))
    )) == 0, f"{label}: hash-enforced wheel download failed")
    wheels = list(destination.glob("*.whl"))
    require(len(wheels) == 1, f"{label}: expected one wheel")
    digest = hashlib.sha256(wheels[0].read_bytes()).hexdigest()
    require(digest in hashes, f"{label}: wheel hash not in original lock")
    with zipfile.ZipFile(wheels[0]) as wheel:
        notices = [n for n in wheel.namelist() if "/licenses/" in n.lower()
                   or n.lower().endswith(("/license", "/license.txt", "/license.rst"))]
        metadata = [n for n in wheel.namelist() if n.endswith(".dist-info/METADATA")]
        require(len(metadata) == 1, "Missing wheel METADATA")
        (REPORT / (label + "-wheel-license-inventory.json")).write_text(
            json.dumps({"filename": wheels[0].name, "sha256": digest, "notices": notices,
                        "metadata": wheel.read(metadata[0]).decode("utf-8", "replace")}, indent=2),
            encoding="utf-8"
        )
    print(f"PASS {label} wheel {wheels[0].name}: {digest}", flush=True)
    # Do not retain binary distributions in artifacts.
    wheels[0].unlink()


def run_checks(version, label, data):
    checks = {}
    checks["bootstrap"] = bootstrap()
    if checks["bootstrap"]:
        return checks
    checks["runtime"] = execute(o3de_python(
        "scripts/build/tests/validate_pillow13.py", "runtime", "--version", version))
    checks["pip_check"] = execute(o3de_python("-m", "pip", "check"))
    try:
        verify_installed(version, label, data)
        checks["wheel_hash"] = 0
    except Exception as exc:
        print(f"FAIL {label} wheel validation: {exc}", flush=True)
        checks["wheel_hash"] = 1
    checks["unit_tests"] = execute(o3de_python(
        "-m", "pytest", "-q", "scripts/o3de/tests/test_utils.py",
        "scripts/o3de/tests/test_manifest.py", "scripts/o3de/tests/test_repo.py",
        "--junitxml=pillow-validation-results/" + label + "-pytest.xml"
    ))
    return checks


def qualification(mode, arch):
    base, candidate = checked_locks()
    require(platform.machine().lower() in arch.split(","), f"Unexpected runner architecture {platform.machine()}")
    original = LOCK.read_bytes()
    results = {}
    try:
        if mode == "upgrade":
            LOCK.write_bytes(base)
            results["baseline"] = run_checks("12.3.0", "baseline", base)
            require(results["baseline"]["bootstrap"] == 0 and results["baseline"].get("runtime") == 0,
                    "Baseline cannot initialize; upgrade not qualified")
            LOCK.write_bytes(original)
        results["candidate"] = run_checks("13.0.0", "candidate", candidate)
        if results["candidate"]["bootstrap"] == 0:
            results["warm_bootstrap"] = {
                "bootstrap": bootstrap(),
                "runtime": execute(o3de_python(
                    "scripts/build/tests/validate_pillow13.py", "runtime", "--version", "13.0.0"))
            }
    finally:
        LOCK.write_bytes(original)
        (REPORT / "qualification.json").write_text(json.dumps(results, indent=2), encoding="utf-8")
        print(json.dumps(results, indent=2), flush=True)
    require(all(code == 0 for item in results.values() for code in item.values()),
            "One or more checks failed; no qualification")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["audit", "cold", "upgrade", "runtime"])
    parser.add_argument("--version")
    parser.add_argument("--arch")
    args = parser.parse_args()
    if args.mode == "runtime":
        runtime(args.version)
    else:
        REPORT.mkdir(exist_ok=True)
        if args.mode == "audit":
            audit()
        else:
            require(args.arch, "Runner architecture required")
            qualification(args.mode, args.arch)
