# AgentFix — PR #20376 follow-up work notes

Working branch for the remaining items of o3de/o3de#20376
("Update DCCsi Dynaconf dependency to 3.2.13").

Base: security/update-dynaconf @ 7941a01

## Verification results (2026-12-25, AgentFix run)

15/15 checks PASSED (see `agentfix-pr20376-verification-results.json`, reproducible via
`agentfix-verify-pr20376.py`; run on Python 3.12, complementing the upstream CI
matrix of py3.8–3.11 on Ubuntu 22.04 / Windows Server 2022).

- **A. Artifact hash verification** — wheel/sdist sha256 digests downloaded from
  PyPI match the pins in `requirements.txt`; `requires_python >=3.8` confirmed.
- **B. Wheel install** — `pip install --require-hashes -r requirements.txt`
  (full DCCsi main requirements) succeeded; `pip check` clean; installed version 3.2.13.
- **C. Explicit sdist install** — `pip install --require-hashes --no-binary dynaconf
  -r requirements.txt` succeeded; version 3.2.13; `pip check` clean.
  (Upstream checklist item "Verify installation from the source distribution explicitly" — DONE)
- **D. CVE-2026-33154 / GHSA-pxrr-hq57-q35p regression test** —
  vulnerable dynaconf 3.1.4 reproduces the SSTI: `@jinja` values like
  `{{ ().__class__.__mro__ }}` evaluate unsandboxed, and
  `{{ cycler.__init__.__globals__.os.popen(...) }}` executes arbitrary commands
  (`echo SSTI_RCE_PROOF` output returned). With the patched 3.2.13 the same payloads
  are blocked with a `UserWarning: Unsafe access attempt to: ...` and evaluate to ''.
  (Upstream checklist item "Run a vulnerability-specific regression test" — DONE)
- **E. DCCsi settings.json smoke load** — `Dynaconf(settings_files=[settings.json])`
  loads and returns expected values (COMPANY=Amazon, DCCSI_LOGLEVEL=20, ...).

## Code changes on this branch

- `foundation.py` — main requirements.txt is now selected only for Python 3.8+
  (dynaconf 3.2.13 requires >=3.8). Python 3.7 falls back to the legacy pinned
  requirements with an explicit EOL/CVE warning; Python 2.7 warning extended.
  (Upstream checklist item "Resolve Python 3.7 compatibility and the remaining
  legacy dependency pins" — addressed to the extent possible: no patched dynaconf
  release supports py2.7/3.7, so those pins are documented as exposed, with the
  policy decision deferred to o3de/o3de#20380.)
- `SDK/Maya/requirements.txt`, `Tools/Resources/py27/requirements.txt` — CVE warning
  headers added documenting the known exposure of the legacy 3.1.4 pins.

## Checklist (from #20376)

- [x] Verify installation from the source distribution explicitly. (done this branch)
- [x~] Resolve Python 3.7 compatibility and the remaining legacy dependency pins.
  (foundation.py routing fixed + legacy pins documented; full policy tracked in #20380)
- [ ] Run O3DE Editor and external DCC application integration tests.
  (NOT RUNNABLE in the AgentFix environment: requires a machine with an O3DE build
  and Maya/Blender/Wing installed; must be executed by a maintainer or on upstream CI.)
- [x] Run a vulnerability-specific regression test. (done this branch)
- [ ] Complete upstream automated review. (outside contributor control; happens on
  o3de/o3de CI once PR #20376 is marked ready)

## Reference

- Upstream PR: https://github.com/o3de/o3de/pull/20376
- Advisory: GHSA-pxrr-hq57-q35p / CVE-2026-33154
- Related issue: "[Build][DCCsi] Establish a Python version support policy and
  deprecate EOL Python versions" o3de/o3de#20380
