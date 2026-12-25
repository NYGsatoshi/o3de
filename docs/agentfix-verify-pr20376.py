#!/usr/bin/env python3
"""Verification for o3de/o3de PR #20376 (Dynaconf 3.1.4 -> 3.2.13).

Phases:
  A. Artifact hash verification (wheel + sdist) against the pins in
     DccScriptingInterface/requirements.txt
  B. Wheel install via `pip install --require-hashes -r requirements.txt`
     (full DCCsi main requirements), pip check, version check
  C. Explicit source-distribution install
     (`pip install --require-hashes --no-binary dynaconf -r requirements.txt`)
  D. Vulnerability-specific regression test (CVE-2026-33154 /
     GHSA-pxrr-hq57-q35p, @jinja resolver SSTI) on 3.1.4 vs 3.2.13
  E. DCCsi settings.json smoke load with 3.2.13
"""
import hashlib
import json
import subprocess
import sys
import urllib.request
import venv
from pathlib import Path

WORK = Path('/tmp/verify20376')
RESULTS = []


def log(msg):
    print(msg, flush=True)


def record(phase, name, ok, detail):
    RESULTS.append({'phase': phase, 'check': name, 'pass': bool(ok), 'detail': detail})
    log(f"  [{'PASS' if ok else 'FAIL'}] {name}: {detail}")


def run(cmd, **kw):
    return subprocess.run(cmd, capture_output=True, text=True, **kw)


# ------------------------------------------------------------------ phase A
def phase_a():
    log("Phase A: artifact hash verification")
    meta = json.load(urllib.request.urlopen('https://pypi.org/pypi/dynaconf/3.2.13/json'))
    info = meta['info']
    rp = info.get('requires_python')
    record('A', 'dynaconf 3.2.13 requires_python', rp == '>=3.8', f'requires_python={rp!r} (PR pins a py>=3.8-only version)')
    arts = {u['packagetype']: u for u in meta['urls']}
    pins = {
        'bdist_wheel': '4305527aef4834bdba3e39479b23c005186e83fb85f65bcaa4bcea58fa26759b',
        'sdist': 'd79e0189d97b3f226b8ebb1717e2ce05d1a05cdf6ea05de66d24625fdb5a0cbd',
    }
    files = {}
    for ptype, pin in pins.items():
        u = arts[ptype]
        dest = WORK / u['filename']
        urllib.request.urlretrieve(u['url'], dest)
        digest = hashlib.sha256(dest.read_bytes()).hexdigest()
        files[ptype] = dest
        record('A', f'{ptype} sha256 vs pin', digest == pin,
               f"pypi={digest[:16]}... pin={pin[:16]}...")
    return files


# ------------------------------------------------------------------ phase B/C
REQ_FILE = """\
cachetools==4.2.1 \\
    --hash=sha256:1d9d5f567be80f7c07d765e21b814326d78c61eb0c3a637dffc0e5d1796cb2e2 \\
    --hash=sha256:f469e29e7aa4cff64d8de4aad95ce76de8ea1125a16c68e0d93f65c3c3dc92e9
certifi==2026.11.20 \\
    --hash=sha256:7422df25243767b9877031a2248cb14d09ddac9beee846f4cef3d5c9191d488f
click==7.1.2 \\
    --hash=sha256:d2b5255c7c6349bc1bd1e59e08cd12acbbd63ce649f2588755783aa94dfb6b1a \\
    --hash=sha256:dacca89f4bfadd5de3d7489b7c8a566eee0d3676333fbb50030263894c38c0dc
dynaconf==3.2.13 \\
    --hash=sha256:4305527aef4834bdba3e39479b23c005186e83fb85f65bcaa4bcea58fa26759b \\
    --hash=sha256:d79e0189d97b3f226b8ebb1717e2ce05d1a05cdf6ea05de66d24625fdb5a0cbd
hashids==1.3.1 \\
    --hash=sha256:6c3dc775e65efc2ce2c157a65acb776d634cb814598f406469abef00ae3f635c \\
    --hash=sha256:8bddd1acba501bfc9306e7e5a99a1667f4f2cacdc20cbd70bcc5ddfa5147c94c
python-box==5.3.0 \\
    --hash=sha256:4ed4ef5d34de505a65c01e3f1911de8cdb29484fcae0c035141dce535c6c194a \\
    --hash=sha256:f2a531f9f5bbef078c175fad6abb31e9b59d40d121ea79993197e6bb221c6be6
unipath==1.1 \\
    --hash=sha256:09839adcc72e8a24d4f76d63656f30b5a1f721fc40c9bcd79d8c67bdd8b47dae \\
    --hash=sha256:e6257e508d8abbfb6ddd8ec357e33589f1f48b1599127f23b017124d90b0fff7
wincertstore==0.2 \\
    --hash=sha256:22d5eebb52df88a8d4014d5cf6d1b6c3a5d469e6c3b2e2854f3a003e48872356 \\
    --hash=sha256:780bd1557c9185c15d9f4221ea7f905cb20b93f7151ca8ccaed9714dce4b327a
"""

PROBE = r'''
import json, os, tempfile
from dynaconf import Dynaconf
d = tempfile.mkdtemp()
cfg = os.path.join(d, 'settings.toml')
with open(cfg, 'w') as f:
    f.write('value_plain = "@jinja {{ 7 * 7 }}"\n'
            'value_mro = "@jinja {{ ().__class__.__mro__ }}"\n'
            'value_rce = "@jinja {{ cycler.__init__.__globals__.os.popen(\'echo SSTI_RCE_PROOF\').read() }}"\n')
settings = Dynaconf(settings_files=[cfg])
try:
    import importlib.metadata as im
    ver = im.version('dynaconf')
except Exception:
    ver = None
out = {'version': ver}
for key in ('VALUE_PLAIN', 'VALUE_MRO', 'VALUE_RCE'):
    try:
        out[key] = {'status': 'ok', 'value': repr(settings.get(key))}
    except Exception as e:
        out[key] = {'status': 'exc', 'type': type(e).__name__,
                    'msg': str(e)[:160]}
print(json.dumps(out))
'''

SMOKE = r'''
import json
from dynaconf import Dynaconf
s = Dynaconf(settings_files=['SETTINGS_JSON_PATH'])
keys = ['COMPANY', 'DCCSI_LOGLEVEL', 'DCCSI_GDEBUGGER', 'DCCSI_CONFIG_CORE']
print(json.dumps({k: str(s.get(k)) for k in keys}))
'''


VERSION_CODE = 'import importlib.metadata; print(importlib.metadata.version("dynaconf"))'


def make_venv(name):
    path = WORK / name
    venv.create(path, with_pip=True)
    py = path / 'bin' / 'python'
    return py


def pip(py, *args):
    return run([str(py), '-m', 'pip', *args])


def phase_b(files):
    log("Phase B: wheel install via --require-hashes (full DCCsi main requirements)")
    req = WORK / 'requirements.txt'
    req.write_text(REQ_FILE)
    py = make_venv('venv_3213_wheel')
    r = pip(py, 'install', '--require-hashes', '-r', str(req))
    record('B', 'pip install --require-hashes (wheel)', r.returncode == 0,
           (r.stderr or r.stdout).strip().splitlines()[-1][:160] if (r.stderr or r.stdout).strip() else 'no output')
    c = pip(py, 'check')
    record('B', 'pip check', c.returncode == 0, c.stdout.strip()[:200])
    v = run([str(py), '-c', VERSION_CODE])
    record('B', 'installed version is 3.2.13', v.stdout.strip() == '3.2.13', f'version={v.stdout.strip()!r}')
    # jinja2 for the regression test (test-only extra, not part of DCCsi pins)
    j = pip(py, 'install', 'jinja2')
    record('B', 'jinja2 available for regression test', j.returncode == 0, 'installed for test purposes only')
    return py


def phase_c(files):
    log("Phase C: explicit source-distribution install")
    req = WORK / 'requirements.txt'
    py = make_venv('venv_3213_sdist')
    r = pip(py, 'install', '--require-hashes', '--no-binary', 'dynaconf',
            '-r', str(req))
    record('C', 'pip install --require-hashes --no-binary dynaconf (sdist)',
           r.returncode == 0,
           (r.stderr or r.stdout).strip().splitlines()[-1][:200] if (r.stderr or r.stdout).strip() else 'no output')
    v = run([str(py), '-c', VERSION_CODE])
    record('C', 'installed version is 3.2.13 (from sdist)', v.stdout.strip() == '3.2.13',
           f'version={v.stdout.strip()!r}')
    c = pip(py, 'check')
    record('C', 'pip check', c.returncode == 0, c.stdout.strip()[:200])
    return py


def phase_d(py_fixed):
    log("Phase D: CVE-2026-33154 (GHSA-pxrr-hq57-q35p) SSTI regression test")
    probe = WORK / 'probe.py'
    probe.write_text(PROBE)

    # vulnerable version 3.1.4 (setuptools<81 provides pkg_resources on py3.12)
    py_vuln = make_venv('venv_314')
    r = pip(py_vuln, 'install', 'dynaconf==3.1.4', 'jinja2', 'setuptools<81')
    if r.returncode != 0:
        log(f'  3.1.4 install issue: {r.stderr[-300:]}')

    out = {}
    for tag, py in (('3.1.4', py_vuln), ('3.2.13', py_fixed)):
        res = run([str(py), str(probe)])
        try:
            out[tag] = json.loads(res.stdout)
        except Exception:
            out[tag] = {'error': res.stderr[-300:]}

    for tag in ('3.1.4', '3.2.13'):
        log(f'  {tag}: {json.dumps(out[tag])}')

    rce_vuln = out.get('3.1.4', {}).get('VALUE_RCE', {})
    rce_fixed = out.get('3.2.13', {}).get('VALUE_RCE', {})
    mro_vuln = out.get('3.1.4', {}).get('VALUE_MRO', {})
    mro_fixed = out.get('3.2.13', {}).get('VALUE_MRO', {})

    record('D', '3.1.4 executes RCE payload (vulnerable reproduced)',
           rce_vuln.get('status') == 'ok' and 'SSTI_RCE_PROOF' in rce_vuln.get('value', ''),
           f"outcome={rce_vuln.get('status')} value={str(rce_vuln.get('value'))[:80]}")
    record('D', '3.1.4 allows attribute traversal (no sandbox)',
           mro_vuln.get('status') == 'ok' and 'class' in mro_vuln.get('value', ''),
           f"outcome={mro_vuln.get('status')} value={str(mro_vuln.get('value'))[:80]}")
    record('D', '3.2.13 blocks RCE payload (patched)',
           not (rce_fixed.get('status') == 'ok' and 'SSTI_RCE_PROOF' in rce_fixed.get('value', '')),
           f"outcome={rce_fixed.get('status')} value={str(rce_fixed.get('value'))[:80]}")
    record('D', '3.2.13 blocks attribute traversal (sandboxed)',
           not (mro_fixed.get('status') == 'ok' and 'class' in mro_fixed.get('value', '')),
           f"outcome={mro_fixed.get('status')} value={str(mro_fixed.get('value'))[:80]}")


def phase_e():
    log("Phase E: DCCsi settings.json smoke load (dynaconf 3.2.13)")
    src = Path('/tmp/verify20376/dccsi_settings.json')
    if not src.exists():
        record('E', 'settings.json present', False, 'file not fetched')
        return
    smoke = WORK / 'smoke.py'
    smoke.write_text(SMOKE.replace('SETTINGS_JSON_PATH', str(src)))
    py = WORK / 'venv_3213_wheel' / 'bin' / 'python'
    r = run([str(py), str(smoke)])
    ok = r.returncode == 0 and 'Amazon' in r.stdout
    record('E', 'Dynaconf(settings_files=[settings.json]) load', ok,
           (r.stdout or r.stderr).strip()[:200])


def main():
    WORK.mkdir(parents=True, exist_ok=True)
    files = phase_a()
    py_fixed = phase_b(files)
    phase_c(files)
    phase_d(py_fixed)
    phase_e()
    report = WORK / 'results.json'
    report.write_text(json.dumps(RESULTS, indent=2))
    log(f"\n{sum(1 for r in RESULTS if r['pass'])}/{len(RESULTS)} checks passed")
    log(f"report: {report}")
    sys.exit(0 if all(r['pass'] for r in RESULTS) else 1)


if __name__ == '__main__':
    main()
