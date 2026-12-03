# Fork-only qualification; do not merge upstream.
import importlib.metadata
import json
import os
from pathlib import Path
import ssl
import subprocess
import sys
import tempfile
import urllib.request
import venv

BASE = "8227a4d409b6ff065f972820747b669aef467ce0"
CANDIDATE = "fbbb2ed28b96ea7bb7903a4487804512fa24c4cd"
OLD, NEW = "2024.7.4", "2026.11.20"
OLD_HASH = "c198e21b1289c2ab85ee4e67bb4b4ef3ead0892059901a8d5b622f24a1101e90"
NEW_HASH = "7422df25243767b9877031a2248cb14d09ddac9beee846f4cef3d5c9191d488f"
DCC = "Gems/AtomLyIntegration/TechnicalArt/DccScriptingInterface"
PATHS = [
    "python/requirements.txt",
    "scripts/build/build_node/Platform/Common/requirements.txt",
    "scripts/build/build_node/Platform/Windows/requirements.txt",
    DCC + "/requirements.txt",
    DCC + "/SDK/Maya/requirements.txt",
    DCC + "/Tools/Resources/py27/requirements.txt",
]
ROOT = "emSign ECC Root CA - G3"


def run(*args):
    subprocess.run(args, check=True)


def git(*args):
    return subprocess.check_output(["git", *args])


def stanza(version, digest):
    return ("certifi==" + version + " " + chr(92) + "\n"
            + "    --hash=sha256:" + digest + "\n").encode()


def audit():
    changed = set(git("diff", "--name-only", BASE, CANDIDATE).decode().splitlines())
    assert changed == set(PATHS), changed
    for path in PATHS:
        old = git("show", BASE + ":" + path).replace(b"\r\n", b"\n")
        new = git("show", CANDIDATE + ":" + path).replace(b"\r\n", b"\n")
        before = stanza("2024.07.04", OLD_HASH)
        after = stanza(NEW, NEW_HASH)
        assert old.count(before) == 1, path
        assert new == old.replace(before, after), path
        assert Path(path).read_bytes().replace(b"\r\n", b"\n") == new, path
        print("Exact two-line replacement:", path)
    for version, digest in ((OLD, OLD_HASH), (NEW, NEW_HASH)):
        url = "https://pypi.org/pypi/certifi/" + version + "/json"
        with urllib.request.urlopen(url, timeout=30) as response:
            release = json.load(response)
        wheels = [f for f in release["urls"] if f["filename"] ==
                  "certifi-" + version + "-py3-none-any.whl"]
        assert len(wheels) == 1 and wheels[0]["digests"]["sha256"] == digest
        assert not wheels[0]["yanked"], version
        print("Verified official wheel:", version, release["info"]["requires_python"], digest)
    print("Legacy Python 2.7 is NOT qualified; both versions require Python 3.")
    print("Python 3.6 is excluded by the candidate's Python >=3.7 metadata.")


def runtime(version):
    import certifi
    expected = OLD if version == "old" else NEW
    assert importlib.metadata.version("certifi") == expected
    ca = Path(certifi.where()).resolve()
    assert ca.is_file()
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.load_verify_locations(cafile=str(ca))
    certs = context.get_ca_certs()
    assert certs, ca
    names = {value for cert in certs for rdn in cert["subject"]
             for key, value in rdn if key == "commonName"}
    assert (ROOT in names) == (version == "old"), (version, ROOT)
    assert context.check_hostname and context.verify_mode == ssl.CERT_REQUIRED
    print("CA bundle:", ca, "certificates:", len(certs), "affected root present:", ROOT in names)
    print("Python:", sys.version, "certifi:", expected)


def requests_runtime():
    import certifi
    import requests
    from requests.adapters import DEFAULT_CA_BUNDLE_PATH
    assert importlib.metadata.version("requests") == "2.32.0"
    assert Path(requests.certs.where()).resolve() == Path(certifi.where()).resolve()
    assert Path(DEFAULT_CA_BUNDLE_PATH).resolve() == Path(certifi.where()).resolve()
    with requests.Session() as session:
        assert session.verify is True
    print("PASS: locked Requests uses the updated CA bundle; verification remains enabled")


def locked_block(name):
    lines = Path(PATHS[0]).read_text(encoding="utf-8").splitlines()
    matches = [i for i, line in enumerate(lines) if line.startswith(name + "==")]
    assert len(matches) == 1, name
    i = matches[0]
    block = [lines[i]]
    while block[-1].endswith(chr(92)):
        i += 1
        assert lines[i].startswith("    --hash=sha256:"), name
        block.append(lines[i])
    assert len(block) > 1, name
    return "\n".join(block) + "\n"


def isolated():
    audit()
    here = str(Path(__file__).resolve())
    with tempfile.TemporaryDirectory() as directory:
        temp = Path(directory)
        venv.EnvBuilder(with_pip=True).create(temp / "venv")
        python = str(temp / "venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python"))
        lock = temp / "certifi.txt"
        for label, version, digest in (("old", OLD, OLD_HASH), ("new", NEW, NEW_HASH)):
            lock.write_bytes(stanza(version, digest))
            run(python, "-m", "pip", "install", "--no-cache-dir", "--require-hashes",
                "--only-binary=:all:", "-r", str(lock))
            run(python, here, "runtime", label)
        lock.write_text("".join(locked_block(name) for name in
                        ("certifi", "requests", "charset-normalizer", "idna", "urllib3")),
                        encoding="utf-8")
        run(python, "-m", "pip", "install", "--no-cache-dir", "--require-hashes",
            "--only-binary=:all:", "-r", str(lock))
        run(python, "-m", "pip", "check")
        run(python, here, "runtime", "new")
        run(python, here, "requests")
    print("PASS: isolated hash-verified upgrade, CA regression and Requests dependency closure")


def engine():
    here = str(Path(__file__).resolve())
    if os.name == "nt":
        bootstrap = ["cmd.exe", "/d", "/c", "call", r"python\get_python.bat"]
        python = ["cmd.exe", "/d", "/c", "call", r"python\python.cmd"]
    else:
        bootstrap = ["bash", "python/get_python.sh"]
        python = ["bash", "python/python.sh"]
    run(*bootstrap)
    run(*python, here, "runtime", "new")
    run(*python, here, "requests")
    run(*bootstrap)
    run(*python, here, "runtime", "new")
    print("PASS: actual O3DE Python cold and repeat bootstrap")


if __name__ == "__main__":
    action = sys.argv[1]
    if action == "isolated":
        isolated()
    elif action == "engine":
        engine()
    elif action == "runtime":
        runtime(sys.argv[2])
    elif action == "requests":
        requests_runtime()
    else:
        raise ValueError(action)
