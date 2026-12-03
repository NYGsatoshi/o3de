# Copyright (c) Contributors to the Open 3D Engine Project.
# For complete copyright and license terms please see the LICENSE at the root of this distribution.
# SPDX-License-Identifier: Apache-2.0 OR MIT
"""Fork-only validation of the engine's pinned HTTP dependency stack."""
import hashlib
import json
from pathlib import Path
import re
import ssl
import subprocess
import sys
from urllib.request import urlopen

LOCK = Path("python/requirements.txt")
EXPECTED = "2.8.0"
PACKAGES = {
    "urllib3", "requests", "boto3", "botocore", "s3transfer", "certifi",
    "charset-normalizer", "idna", "jmespath", "python-dateutil", "six", "packaging",
}


def locked_packages():
    lines = LOCK.read_text(encoding="utf-8").splitlines()
    entries = {}
    for i, line in enumerate(lines):
        match = re.match(r"^([\w.-]+)==([^\s\\]+)", line)
        if not match:
            continue
        name, version = match.groups()
        hashes = []
        for following in lines[i + 1:]:
            item = re.match(r"^\s+--hash=sha256:([a-f0-9]{64})(?:\s*\\)?\s*$", following)
            if not item:
                break
            hashes.append(item.group(1))
        key = name.lower().replace("_", "-")
        if key in PACKAGES:
            assert key not in entries and hashes, (name, version, hashes)
            entries[key] = (version, hashes)
    assert entries.keys() == PACKAGES, entries.keys()
    assert entries["urllib3"][0] == EXPECTED
    return entries


def audit():
    version, hashes = locked_packages()["urllib3"]
    with urlopen(f"https://pypi.org/pypi/urllib3/{version}/json", timeout=45) as response:
        release = json.load(response)
    assert release["info"]["version"] == EXPECTED
    assert {f["packagetype"] for f in release["urls"]} == {"sdist", "bdist_wheel"}
    assert set(hashes) == {f["digests"]["sha256"] for f in release["urls"]}
    for artifact in release["urls"]:
        assert not artifact["yanked"], artifact["filename"]
        with urlopen(artifact["url"], timeout=60) as response:
            digest = hashlib.sha256(response.read()).hexdigest()
        assert digest == artifact["digests"]["sha256"], artifact["filename"]
        print("Verified", artifact["filename"], digest)


def install():
    entries = locked_packages()
    path = Path("urllib3-validation-requirements.txt")
    path.write_text("\n".join(
        f"{name}=={version} " + " ".join(f"--hash=sha256:{h}" for h in hashes)
        for name, (version, hashes) in sorted(entries.items())
    ) + "\n", encoding="utf-8")
    subprocess.run([sys.executable, "-m", "pip", "install", "--require-hashes",
                    "--index-url", "https://pypi.org/simple", "-r", str(path)],
                   check=True)
    subprocess.run([sys.executable, "-m", "pip", "check"], check=True)


def smoke():
    import gzip
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from importlib.metadata import version
    from packaging.version import Version
    import boto3
    import botocore.httpsession
    from botocore.stub import Stubber
    import requests
    from requests.adapters import HTTPAdapter
    from requests.packages.urllib3.util.retry import Retry
    import urllib3

    for name, (expected, _) in locked_packages().items():
        assert Version(version(name)) == Version(expected), (name, version(name), expected)
    assert urllib3.__version__ == EXPECTED
    assert ssl.OPENSSL_VERSION_INFO >= (1, 1, 1)
    print(sys.version, ssl.OPENSSL_VERSION)

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/redirect":
                self.send_response(302)
                self.send_header("Location", "/gzip")
                self.end_headers()
                return
            assert self.path == "/gzip"
            body = gzip.compress(b"o3de urllib3 validation")
            self.send_response(200)
            self.send_header("Content-Encoding", "gzip")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        url = f"http://127.0.0.1:{server.server_port}/redirect"
        try:
            with requests.Session() as session:
                session.trust_env = False
                session.mount("http://", HTTPAdapter(max_retries=Retry(
                    total=2, allowed_methods=["GET"], status_forcelist=[404])))
                response = session.get(url, timeout=5)
                response.raise_for_status()
                assert response.content == b"o3de urllib3 validation"
                assert len(response.history) == 1
            with urllib3.PoolManager() as pool:
                response = pool.request("GET", url, timeout=5.0)
                assert response.status == 200
                assert response.data == b"o3de urllib3 validation"
        finally:
            server.shutdown()
            thread.join(timeout=5)

    client = boto3.client("s3", region_name="us-east-1",
                          aws_access_key_id="test", aws_secret_access_key="test")
    with Stubber(client) as stub:
        stub.add_response("list_buckets", {"Buckets": []})
        assert client.list_buckets()["Buckets"] == []
        stub.assert_no_pending_responses()
    client.close()
    print("HTTP redirects, gzip, requests Retry adapter and botocore S3 stub passed")


if __name__ == "__main__":
    {"audit": audit, "install": install, "smoke": smoke}[sys.argv[1]]()
