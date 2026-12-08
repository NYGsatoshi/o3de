# Copyright (c) Contributors to the Open 3D Engine Project.
# SPDX-License-Identifier: Apache-2.0 OR MIT
"""Fork-only comparison of legacy, minimum-compatible and aligned AWS SDK pins."""
import argparse
import base64
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit
from xml.etree import ElementTree
import zlib

ROOT = Path(__file__).resolve().parents[3]
LOCK = ROOT / "scripts/build/build_node/Platform/Windows/requirements.txt"
VERSIONS = {
    "baseline": ("1.26.135", "1.29.135", "0.6.1", "1.26.9"),
    "minimum": ("1.34.63", "1.34.63", "0.10.1", "2.8.0"),
    "aligned": ("1.43.121", "1.43.121", "0.19.3", "2.8.0"),
}
NAMES = ("boto3", "botocore", "s3transfer", "urllib3")
# PyPI release-file digests; the baseline urllib3 wheel hash also exists in
# development's Common and Linux lockfiles. No production lockfile is repaired.
HASHES = {
    "boto3==1.26.135": ("23523d5d6aa51bba2461d67f6eb458d83b6a52d18e3d953b1ce71209b66462ec", "ba7ca9215a1026620741273da10d0d3cceb9f7649f7c101e616a287071826f9d"),
    "botocore==1.29.135": ("06502a4473924ef60ac0de908385a5afab9caee6c5b49cf6a330fab0d76ddf5f", "0c61d4e5e04fe5329fa65da6b31492ef9d0d5174d72fc2af69de2ed0f87804ca"),
    "s3transfer==0.6.1": ("3c0da2d074bf35d6870ef157158641178a4204a6e689e82546083e31e0311346", "640bb492711f4c0c0905e1f62b6aaeb771881935ad27884852411f8e9cacbca9"),
    "urllib3==1.26.9": ("44ece4d53fb1706f667c9bd1c648f5469a2ec925fcf3a776667042d645472c14",),
    "boto3==1.34.63": ("617174f9051b564a57fb1079186ad15db6519ab3bb0d1fb22cb54767b0c4f46e", "e14f3866f6f372aadc5457ff9a052a45d9e2dd93466122ba86cdd5351cfeafaf"),
    "botocore==1.34.63": ("8a6cbc3a5c5988725c00815f8f7f6baf81980b19d9a2ee414b031e726759dba9", "2237743fc3ed68319bc358b451e7c13a02110242b1522b839806fd64fcee45fb"),
    "s3transfer==0.10.1": ("ceb252b11bcf87080fb7850a224fb6e05c8a776bab8f2b64b7f25b969464839d", "5683916b4c724f799e600f41dd9e10a9ff19871bf87623cc8f491cb4f5fa0a19"),
}
BLOCK = re.compile(r"(?m)^([A-Za-z0-9_.-]+)==[^\n]+(?:\n[ \t]+--hash=sha256:[a-f0-9]{64}[^\n]*)*")
HTTP = set(NAMES) | {"requests", "certifi", "charset-normalizer", "idna",
                     "jmespath", "python-dateutil", "six"}


def make_lock(variant, full, output):
    text = LOCK.read_text(encoding="utf-8")
    expected = dict(zip(NAMES, VERSIONS[variant]))
    current = dict(zip(NAMES, VERSIONS["aligned"]))
    for name, version in expected.items():
        hits = [m for m in BLOCK.finditer(text) if m.group(1).lower() == name]
        assert len(hits) == 1, name
        old = hits[0].group()
        assert old.splitlines()[0].split()[0] == name + "==" + current[name]
        if version == current[name]:
            continue
        pin = name + "==" + version
        block = pin + " \\\n    " + " \\\n    ".join("--hash=sha256:" + digest for digest in HASHES[pin])
        text = text.replace(old, block, 1)
    if not full:
        names = HTTP | ({"psutil", "pywin32"} if sys.platform == "win32" else set())
        blocks = {m.group(1).lower(): m.group() for m in BLOCK.finditer(text)
                  if m.group(1).lower() in names}
        assert set(blocks) == names
        assert all("--hash=sha256:" in b for b in blocks.values())
        text = "\n".join(blocks.values()) + "\n"
    Path(output).write_text(text, encoding="utf-8")
    print("Lock variant:", variant, "full:", full)
    print("Exact pins:", expected)


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, ROOT / path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class LocalAWS(BaseHTTPRequestHandler):
    """Loopback-only HTTP fixture, not a substitute for a real AWS service."""
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def reply(self, status=200, body=b"", headers=None, length=None):
        self.send_response(status)
        for k, v in (headers or {}).items():
            self.send_header(k, str(v))
        self.send_header("Content-Length", str(len(body) if length is None else length))
        self.send_header("Connection", "close")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)
        self.close_connection = True

    def body(self):
        if self.headers.get("Transfer-Encoding", "").lower() == "chunked":
            chunks = []
            while True:
                size = int(self.rfile.readline().split(b";", 1)[0], 16)
                if not size:
                    while self.rfile.readline().strip():
                        pass
                    break
                chunks.append(self.rfile.read(size))
                assert self.rfile.read(2) == b"\r\n"
            data = b"".join(chunks)
        else:
            data = self.rfile.read(int(self.headers.get("Content-Length", "0")))
        if "aws-chunked" in self.headers.get("Content-Encoding", ""):
            # Decode AWS trailer framing only when it is present inside the
            # HTTP payload; outer transfer encoding may already have decoded it.
            decoded_length = self.headers.get("x-amz-decoded-content-length")
            if decoded_length is not None and len(data) != int(decoded_length):
                import io
                stream = io.BytesIO(data)
                chunks = []
                while True:
                    size = int(stream.readline().split(b";", 1)[0], 16)
                    if size == 0:
                        break
                    chunks.append(stream.read(size))
                    assert stream.read(2) == b"\r\n"
                data = b"".join(chunks)
            if decoded_length is not None:
                assert len(data) == int(decoded_length)
        return data

    def do_PUT(self):
        url = urlsplit(self.path)
        if url.path == "/latest/api/token":
            self.reply(body=b"fixture-token")
            return
        data = self.body()
        query = parse_qs(url.query)
        etag = '"' + hashlib.md5(data).hexdigest() + '"'
        headers = {"ETag": etag}
        if "x-amz-checksum-crc32" in self.headers or self.headers.get("x-amz-sdk-checksum-algorithm") == "CRC32":
            headers["x-amz-checksum-crc32"] = base64.b64encode(zlib.crc32(data).to_bytes(4, "big")).decode()
        with self.server.guard:
            if "partNumber" in query:
                self.server.parts[query["uploadId"][0]][int(query["partNumber"][0])] = data
                self.server.part_count += 1
            else:
                self.server.objects[url.path] = data
        self.reply(headers=headers)

    def do_POST(self):
        url = urlsplit(self.path)
        query = parse_qs(url.query, keep_blank_values=True)
        if "uploads" in query:
            with self.server.guard:
                uid = str(len(self.server.parts) + 1)
                self.server.parts[uid] = {}
            self.reply(body=("<InitiateMultipartUploadResult><UploadId>" + uid
                             + "</UploadId></InitiateMultipartUploadResult>").encode(),
                       headers={"Content-Type": "application/xml"})
            return
        uid = query["uploadId"][0]
        xml = ElementTree.fromstring(self.body())
        part_numbers = [int(n.text) for n in xml.iter() if n.tag.rsplit("}", 1)[-1] == "PartNumber"]
        with self.server.guard:
            self.server.objects[url.path] = b"".join(self.server.parts[uid][n] for n in part_numbers)
        self.reply(body=b'<CompleteMultipartUploadResult><ETag>"fixture"</ETag></CompleteMultipartUploadResult>',
                   headers={"Content-Type": "application/xml"})

    def do_HEAD(self):
        data = self.server.objects.get(urlsplit(self.path).path)
        if data is None:
            self.reply(404)
            return
        self.reply(headers={"ETag": '"' + hashlib.md5(data).hexdigest() + '"',
                            "Accept-Ranges": "bytes"}, length=len(data))

    def do_GET(self):
        path = urlsplit(self.path).path
        meta = {"/latest/meta-data/instance-id": b"i-fixture",
                "/latest/meta-data/placement/availability-zone": b"us-east-1a"}
        if path in meta:
            self.reply(200 if self.headers.get("x-aws-ec2-metadata-token") == "fixture-token" else 401,
                       meta[path] if self.headers.get("x-aws-ec2-metadata-token") == "fixture-token" else b"")
            return
        data = self.server.objects.get(path)
        if data is None:
            self.reply(404)
            return
        headers = {"ETag": '"' + hashlib.md5(data).hexdigest() + '"', "Accept-Ranges": "bytes"}
        range_header = self.headers.get("Range")
        if range_header:
            match = re.fullmatch(r"bytes=(\d+)-(\d*)", range_header)
            assert match
            start = int(match.group(1))
            end = min(len(data) - 1, int(match.group(2)) if match.group(2) else len(data) - 1)
            headers["Content-Range"] = f"bytes {start}-{end}/{len(data)}"
            self.reply(206, data[start:end + 1], headers)
        else:
            headers["x-amz-checksum-crc32"] = base64.b64encode(zlib.crc32(data).to_bytes(4, "big")).decode()
            self.reply(body=data, headers=headers)


@contextmanager
def local_aws():
    with ThreadingHTTPServer(("127.0.0.1", 0), LocalAWS) as server:
        server.guard = threading.Lock()
        server.objects = {}
        server.parts = {}
        server.part_count = 0
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield server, f"http://127.0.0.1:{server.server_port}"
        finally:
            server.shutdown()
            worker.join()


def run_tests(variant):
    import boto3
    import botocore
    import s3transfer
    import urllib3
    from botocore.config import Config
    from botocore.stub import Stubber
    from botocore.utils import IMDSFetcher
    actual = tuple(m.__version__ for m in (boto3, botocore, s3transfer, urllib3))
    assert actual == VERSIONS[variant], actual
    # Never resolve real AWS credentials, access a real cloud resource, or run
    # the scripts' CLI entrypoints. All clients use fake credentials and loopback.
    os.environ.update({"AWS_EC2_METADATA_DISABLED": "true", "NO_PROXY": "127.0.0.1,localhost",
                       "AWS_ACCESS_KEY_ID": "fixture", "AWS_SECRET_ACCESS_KEY": "fixture"})
    for key in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
        os.environ.pop(key, None)
    sys.path.insert(0, str(ROOT / "scripts/build/tools"))
    upload = load("o3de_upload", "scripts/build/tools/upload_to_s3.py")
    download = load("o3de_download", "scripts/build/tools/download_from_s3.py")
    sync = load("o3de_sync", "scripts/build/tools/sync_repo.py")
    ebs = load("o3de_ebs", "scripts/build/tools/ebs_snapshot.py")

    class Regression(unittest.TestCase):
        def client(self, service, endpoint):
            return boto3.client(service, endpoint_url=endpoint, region_name="us-east-1",
                                aws_access_key_id="fixture", aws_secret_access_key="fixture",
                                config=Config(connect_timeout=3, read_timeout=10,
                                              retries={"total_max_attempts": 1},
                                              s3={"addressing_style": "path"}))

        def test_ssm_sync(self):
            with local_aws() as (_, endpoint):
                client = self.client("ssm", endpoint)
                with Stubber(client) as stub, patch.object(sync.boto3, "client", return_value=client):
                    for _ in range(2):
                        stub.add_response("get_parameter",
                                          {"Parameter": {"Name": "/fixture", "Value": "fixture-user:fixture-secret"}},
                                          {"Name": "/fixture", "WithDecryption": True})
                    repo = sync.SyncRepo("https://github.com/fixture/origin", "https://github.com/fixture/upstream",
                                         ".", "us-east-1", "/fixture")
                    self.assertEqual(repo.origin, "https://fixture-user:fixture-secret@github.com/fixture/origin")
                    self.assertEqual(repo.upstream, "https://fixture-user:fixture-secret@github.com/fixture/upstream")
                    stub.assert_no_pending_responses()

        def test_ebs_snapshot(self):
            with local_aws() as (_, endpoint):
                resource = boto3.resource("ec2", endpoint_url=endpoint, region_name="us-east-1",
                                          aws_access_key_id="fixture", aws_secret_access_key="fixture")
                tags = [{"Key": "Fixture", "Value": "test"}]
                with Stubber(resource.meta.client) as stub:
                    stub.add_response("describe_volumes",
                                      {"Volumes": [{"VolumeId": "vol-00000000000000001", "Tags": tags}]},
                                      {"Filters": [{"Name": "tag:Fixture", "Values": ["test"]}]})
                    stub.add_response("create_snapshot", {"SnapshotId": "snap-00000000000000001"},
                                      {"VolumeId": "vol-00000000000000001", "Description": "fixture",
                                       "TagSpecifications": [{"ResourceType": "snapshot", "Tags": tags}],
                                       "DryRun": True})
                    self.assertEqual(ebs.create_snapshot(resource, ["Fixture:test"], "fixture", True), (1, 0))
                    stub.assert_no_pending_responses()

        def test_imds(self):
            # Use the original O3DE call sites on Windows and exercise the same
            # private SDK methods against the local fixture on other hosts.
            with local_aws() as (_, endpoint):
                def fetcher():
                    return IMDSFetcher(base_url=endpoint, env={"AWS_EC2_METADATA_DISABLED": "false"})
                if sys.platform == "win32":
                    incremental = load("o3de_incremental", "scripts/build/bootstrap/incremental_build_util.py")
                    with patch.object(incremental, "IMDSFetcher", side_effect=fetcher):
                        self.assertEqual(incremental.get_ec2_instance_id(), "i-fixture")
                        self.assertEqual(incremental.get_availability_zone(), "us-east-1a")
                else:
                    token = fetcher()._fetch_metadata_token()
                    self.assertEqual(token, "fixture-token")
                    self.assertEqual(fetcher()._get_request("/latest/meta-data/instance-id", None, token).text,
                                     "i-fixture")
                    self.assertEqual(fetcher()._get_request("/latest/meta-data/placement/availability-zone", None, token).text,
                                     "us-east-1a")

        def test_s3_roundtrip(self):
            with local_aws() as (server, endpoint), tempfile.TemporaryDirectory() as tmp:
                client = self.client("s3", endpoint)
                root = Path(tmp)
                src, dst = root / "src", root / "dst"
                src.mkdir()
                dst.mkdir()
                for size in (1024 * 1024, 17 * 1024 * 1024):
                    data = (bytes(range(256)) * (size // 256))
                    filename = "fixture.bin"
                    (src / filename).write_bytes(data)
                    durations = []
                    for _ in range(3):
                        start = time.perf_counter()
                        self.assertTrue(upload.s3_upload_file(client, str(src), str(src / filename),
                                                              "fixture-bucket", "prefix", {}))
                        mid = time.perf_counter()
                        self.assertTrue(download.s3_download_file(client, str(dst), filename,
                                                                  "fixture-bucket", "prefix", {}))
                        end = time.perf_counter()
                        self.assertEqual(hashlib.sha256((dst / filename).read_bytes()).hexdigest(),
                                         hashlib.sha256(data).hexdigest())
                        durations.append((mid - start, end - mid))
                    print("LOOPBACK_TIMING", json.dumps({"variant": variant, "bytes": size,
                          "upload_seconds": [t[0] for t in durations],
                          "download_seconds": [t[1] for t in durations],
                          "median_upload": statistics.median(t[0] for t in durations),
                          "median_download": statistics.median(t[1] for t in durations)}))
                self.assertGreaterEqual(server.part_count, 3)

    result = unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(Regression))
    if not result.wasSuccessful():
        raise SystemExit(1)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["lock", "test"])
    parser.add_argument("variant", choices=VERSIONS)
    parser.add_argument("--full", action="store_true")
    parser.add_argument("--output")
    args = parser.parse_args()
    if args.command == "lock":
        if not args.output:
            parser.error("--output is required for lock generation")
        make_lock(args.variant, args.full, args.output)
    else:
        run_tests(args.variant)


if __name__ == "__main__":
    main()
