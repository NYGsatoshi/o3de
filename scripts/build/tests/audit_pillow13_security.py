# Fork-only evidence collection for the pinned Pillow upgrade.
import hashlib
import io
import json
from pathlib import Path
from urllib.request import Request, urlopen
import zipfile
from validate_pillow13 import checked_locks, pin, PLATFORMS, REPORT, require

def request_json(url, body=None):
    request = Request(url, data=None if body is None else json.dumps(body).encode(),
                      headers={"Content-Type": "application/json", "User-Agent": "O3DE-fork-validation"})
    with urlopen(request, timeout=60) as response:
        return json.load(response)

def inventory(version, lock):
    _, hashes = pin(lock, version)
    info = request_json("https://pypi.org/pypi/pillow/" + version + "/json")
    require(info["info"]["version"] == version, "PyPI version mismatch")
    results = {}
    for platform in PLATFORMS:
        name = f"pillow-{version}-cp315-cp315-{platform}.whl"
        files = [f for f in info["urls"] if f["filename"] == name and not f["yanked"]]
        require(len(files) == 1, "Missing expected wheel: " + name)
        f = files[0]
        with urlopen(f["url"], timeout=90) as response:
            raw = response.read(64 * 1024 * 1024 + 1)
        require(len(raw) <= 64 * 1024 * 1024, "Unexpectedly large wheel")
        digest = hashlib.sha256(raw).hexdigest()
        require(digest == f["digests"]["sha256"] and digest in hashes, "Hash mismatch: " + name)
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            files = z.namelist()
            licenses = {n.split(".dist-info/", 1)[-1]: hashlib.sha256(z.read(n)).hexdigest()
                        for n in files if not n.endswith("/") and
                        ("/licenses/" in n.lower() or n.lower().endswith(("/license", "/license.txt", "/license.rst")))}
            require(bool(licenses), "No license files: " + name)
            native = sorted(n for n in files if n.lower().endswith((".dll", ".pyd", ".dylib", ".so")) or ".so." in n.lower())
            metadata = next(n for n in files if n.endswith(".dist-info/METADATA"))
            license_fields = [line for line in z.read(metadata).decode("utf-8").splitlines()
                              if line.startswith(("License-Expression:", "License-File:", "License:"))]
        results[platform] = {"wheel": name, "sha256": digest, "license_expression": info["info"].get("license_expression"),
                             "license_files": licenses, "license_metadata": license_fields, "native_files": native}
    return results

def advisories(version):
    result = request_json("https://api.osv.dev/v1/query",
                          {"package": {"ecosystem": "PyPI", "name": "pillow"}, "version": version})
    vulns = [v for v in result.get("vulns", []) if not v.get("withdrawn")]
    return {v["id"]: {"aliases": v.get("aliases", []), "summary": v.get("summary", ""),
                      "severity": v.get("severity", [])} for v in vulns}

if __name__ == "__main__":
    REPORT.mkdir(exist_ok=True)
    base, candidate = checked_locks()
    old, new = inventory("12.3.0", base), inventory("13.0.0", candidate)
    changes = {}
    for platform in PLATFORMS:
        a, b = old[platform], new[platform]
        require(a["license_expression"] == b["license_expression"], "Pillow SPDX expression changed")
        x, y = a["license_files"], b["license_files"]
        changes[platform] = {
            "new_license_files": sorted(y.keys() - x.keys()),
            "removed_license_files": sorted(x.keys() - y.keys()),
            "changed_license_files": sorted(k for k in x.keys() & y.keys() if x[k] != y[k]),
            "new_native_files": sorted(set(b["native_files"]) - set(a["native_files"])),
            "removed_native_files": sorted(set(a["native_files"]) - set(b["native_files"])),
        }
    license_report = {"baseline": old, "candidate": new, "differences": changes,
                      "note": "Inventory/digest comparison only; not legal approval."}
    (REPORT / "wheel-license-diff.json").write_text(json.dumps(license_report, indent=2), encoding="utf-8")
    print(json.dumps({"license_differences": changes}, indent=2), flush=True)
    old_v, new_v = advisories("12.3.0"), advisories("13.0.0")
    summary = {"baseline": old_v, "candidate": new_v, "resolved_ids": sorted(old_v.keys() - new_v.keys()),
               "remaining_ids": sorted(new_v), "new_ids": sorted(new_v.keys() - old_v.keys()),
               "source": "OSV exact PyPI package/version query; not a complete native-library audit"}
    (REPORT / "osv-advisory-diff.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps({"baseline_count": len(old_v), "candidate_count": len(new_v),
                      "resolved_ids": summary["resolved_ids"], "remaining_ids": summary["remaining_ids"]}, indent=2), flush=True)
    require(bool(old_v), "OSV did not return any baseline advisories; investigate data coverage")
    require(not summary["new_ids"], "Candidate has newly reported advisory IDs")
    require(not new_v, "Candidate still has reported Pillow package advisories; review before PR")
