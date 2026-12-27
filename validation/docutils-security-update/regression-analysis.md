# Regression Analysis — pre-existing issues (NOT introduced by the docutils update)

This document records every failure or limitation observed during validation, classifies
it as **pre-existing** or **candidate-caused**, and provides the evidence for the
classification. Baseline = PR #23 BASE commit `c72d584e1bf0124cbaa91a8604c72a88fcfdd2fa`.

## 1. Build-node requirements files cannot be fully installed (PRE-EXISTING)

The two build-node files are pre-SCM environment snapshots from ~2020 and cannot be
fully resolved/installed on modern Python **for reasons that have nothing to do with
docutils**. Every blocker below is **identical in the baseline files** (verified by
running the same commands on base-commit snapshots):

### `Platform/Common/requirements.txt`

| Blocker | Detail | Baseline identical |
|---|---|---|
| `futures==3.3.0` | py2-only wheel; no Python-3 wheel exists | yes |
| `p4python==2017.2.1615960` | no Python-3.10-compatible distribution | yes |
| `psutil==5.7.3` | no cp310 wheel (needs source build) | yes |
| `pywin32==301` | no cp310 wheel | yes |
| `dateutil==2.8.1` | package name does not exist on PyPI | yes |
| `python-dateutil` transitive | unpinned once the broken `dateutil` pin is removed → violates require-hashes | yes |

### `Platform/Windows/requirements.txt`

| Blocker | Detail | Baseline identical |
|---|---|---|
| `pyxb==1.2.6` | sdist-only (no win_amd64 wheel) | yes |
| `urllib3==1.26.9` | pinned **without** `--hash` in a file where other pins have hashes → pip auto require-hashes mode rejects the file | yes |

Diagnostic isolation: after removing only `pyxb` and adding the official PyPI hash to
`urllib3` (diagnostic only — not a proposed change), the **entire remaining Windows
closure resolves cleanly on win_amd64/Python 3.10 including `docutils-0.23.2`**
(exit 0, 20 packages). The docutils bump itself introduces no conflict anywhere.

### Combined Common + Windows

Not installable in one environment: 12 packages have conflicting pins between the two
files (boto3, botocore, charset-normalizer, colorama, jmespath, psutil, pytz, pywin32,
pyyaml, rsa, s3transfer, six). They describe separate environments. Pre-existing.

**Recommendation:** these stale build-node pins deserve a separate maintenance PR
(re-`pip-compile` for Python 3.10+). Bundling that into the security update would
violate minimal-diff discipline for security changes and expand review risk.

## 2. Fork "Validation" workflow fails in ~3 seconds (PRE-EXISTING)

`.github/workflows/validation.yaml` (job `build`, `scripts/commit_validation/
validate_file_or_folder.py`) fails with no jobs created:

- PR #23 run [52026586001](https://github.com/NYGsatoshi/o3de/actions/runs/52026586001)
  job 160862881298: failed after 3 s.
- PR #22 (unrelated change) run [51886983323](https://github.com/NYGsatoshi/o3de/actions/runs/51886983323)
  job 160419333587: failed after 2 s, identical pattern.

Classification: pre-existing fork CI issue, unrelated to this change.

## 3. Fork Windows engine builds on other PRs (context; NOT reproduced here)

On PR #22, `Windows-Profile / Build` and `Windows-Release / Build` failed after ~5.5 h
while other platforms succeeded. **On PR #23 (this change), `Windows-Release / Build`
SUCCEEDED on the PR head** (job 160862882743, 259 min, completed 2026-12-27T04:02:16Z) —
the PR #22 Windows failures were specific to that PR/context, NOT a fork-wide
pre-existing condition affecting this change. `Windows-Profile` was still running at
evidence time; the same-head Windows-Release success is the stronger signal.

## 4. docutils 0.15.2 ODT writer broken on Python >= 3.9 (PRE-EXISTING, fixed by the update)

The baseline engine pin (docutils 0.15.2) uses `ElementTree.getchildren()`, removed in
Python 3.9: the ODT writer crashes on the engine's Python 3.12. The candidate (0.23.2)
works. This is an improvement delivered by the update, not a regression.

## 5. Local validation limitations (environment, not product)

- Local real-Windows installation was not possible in the Linux validation sandbox;
  Windows coverage is provided by (a) cross-platform pip resolution targeting
  win_amd64, (b) the **Windows-Release engine build success** on the PR head, and
  (c) the dedicated CI workflow on `windows-latest` runners on this branch.
- Full O3DE CMake configure/build was not reproduced locally (needs the engine 3rd-party
  package store); engine-level coverage comes from the fork's platform builds running on
  the PR head SHA (10 successes at evidence time).
- uv standalone CPython builds (3.10.22 / 3.12.16) stand in for the O3DE package-store
  Python and choco 3.10.11 (same minor versions).

## Candidate-caused regressions found: **NONE**

Every functional, resolution, installation and security test that passes on the
baselines also passes on the candidate; the candidate additionally fixes Section 4 and
removes all docutils CVE findings.
