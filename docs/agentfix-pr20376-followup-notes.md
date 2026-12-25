# AgentFix — PR #20376 follow-up work notes

Working branch for the remaining items of o3de/o3de#20376
("Update DCCsi Dynaconf dependency to 3.2.13").

Base: security/update-dynaconf @ 7941a01

## Remaining checklist (from #20376)

- [ ] Verify installation from the source distribution explicitly.
- [ ] Resolve Python 3.7 compatibility and the remaining legacy dependency pins
      (SDK/Maya/requirements.txt, Tools/Resources/py27/requirements.txt;
      foundation.py currently selects the main requirements file for Python 3.7).
- [ ] Run O3DE Editor and external DCC application integration tests.
- [ ] Run a vulnerability-specific regression test (CVE-2026-33154 / GHSA-pxrr-hq57-q35p).
- [ ] Complete upstream automated review.

## Reference

- Upstream PR: https://github.com/o3de/o3de/pull/20376
- Related issue: "[Build][DCCsi] Establish a Python version support policy and
  deprecate EOL Python versions" o3de/o3de#20380
