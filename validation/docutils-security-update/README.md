# Independent Validation: docutils security update (CVE-2026-144965)

**Validation target:** [NYGsatoshi/o3de#23](https://github.com/NYGsatoshi/o3de/pull/23) — `[AgentFix] Update docutils to 0.23.2 (CVE-2026-144965)`

- **PR HEAD SHA:** `71cfc7257fb58d0adf0bd3b543e8c3b0bbe73a0c` (merged 2026-12-26T23:49:58Z)
- **PR BASE SHA:** `c72d584e1bf0124cbaa91a8604c72a88fcfdd2fa`
- **Change:** bumps the pinned `docutils` version in the 3 requirements files that reference it (`python/requirements.txt`, `scripts/build/build_node/Platform/Common/requirements.txt`, `scripts/build/build_node/Platform/Windows/requirements.txt`) from 0.15.2 / 0.16 / 0.20.1 to 0.23.2, with both `--hash` lines updated. Net diff: 3 files, +9/-10 lines. No other packages are touched.
- **Validation branch:** `AgentValidation/docutils-security-update` (this branch)

## Purpose

Determine whether the change is ready to be submitted upstream to
[o3de/o3de](https://github.com/o3de/o3de), through evidence-based validation of: the
vulnerability claim, package integrity, dependency resolution, clean installation,
functional compatibility, security regression, SCA scanning, platform coverage and CI.

## Verdict

**READY FOR UPSTREAM SUBMISSION** — all primary validation gates pass, with documented
conditions (final state of the Windows-Profile / Linux-Asset engine builds that were
still running at evidence time, and pre-existing build-node requirements issues that
this PR does not introduce and must not be asked to fix in the same change).

Key results:

| Dimension | Result |
|---|---|
| CVE-2026-144965 real & fix effective | Confirmed via OSV/NVD; leak reproduced on 0.16/0.20.1, refused on 0.23.2 |
| Distribution integrity | wheel/sdist sha256 == PyPI == PR pins |
| Engine requirements install (py3.12, hash-checked) | PASS, `pip check` clean, freeze delta = docutils only |
| Functional battery (14 cases × 6 environments) | PASS on 0.23.2 |
| SCA | docutils 0.23.2 clean (old pins also had CVE-2026-144963 + CVE-2026-144966) |
| Engine platform builds on PR head | 10 SUCCESS (iOS×2, Android×3, Mac×2, Windows-Release, Linux-Profile); Windows-Profile/Linux-Asset completing |
| Pre-existing issues | fork "Validation" workflow failure + build-node stale pins — both pre-date this PR (identical on unrelated PR #22 / on the base commit) |

## Contents

| File | Content |
|---|---|
| `validation-report.md` | Full validation narrative, VAL-001..VAL-020, gate assessment |
| `validation-summary.json` | Machine-readable summary and gate verdicts |
| `environment-matrix.json` | All environments used, Python version evidence |
| `dependency-inventory.json` | Where docutils is referenced/consumed repo-wide; constraint compatibility |
| `dependency-resolution-candidate.json` / `-baseline.json` | Resolution + install evidence (engine, build-node, cross-platform) |
| `package-integrity.json` | PyPI distribution hashes vs PR pins |
| `requirements-file-hashes.json` | sha256 of the 3 files at PR head/base (ties this branch to PR #23 HEAD) |
| `api-compatibility-report.md` | Usage analysis + API surface tests |
| `security-validation-report.md` | CVE analysis, exploit reproduction, pip-audit results |
| `functional-test-results.json` | 14-case battery results per docutils version / environment |
| `ci-evidence.json` | CI run/job evidence and pre-existing-failure classification |
| `regression-analysis.md` | Pre-existing issues found (must NOT be attributed to this PR) |
| `upstream-pr-body.md` | Proposed O3DE upstream PR description |
| `tests/docutils_battery.py` | The functional/security battery (self-contained, synthetic data only) |
| `EVIDENCE.md` | Publication marker (first commit on this branch) |

Note: a dedicated CI workflow (`.github/workflows/docutils-security-validation.yaml`)
was designed to run real Windows x64 + Ubuntu requirements installs and the battery
from this branch, but could not be committed because the GitHub App integration used
for validation lacks the "Workflows: write" permission (403 from the git/trees API for
`.github/workflows/` paths). The workflow design, hash-verification steps and battery
are fully captured in the evidence files; run `tests/docutils_battery.py` on any
Windows/Python-3.10 host to reproduce the Windows-side battery locally.

## Reproduction quick-start

Engine requirements (as validated on CPython 3.12):

```bash
python3.12 -m venv v && v/bin/pip install -r python/requirements.txt   # hash-checked, exit 0
v/bin/pip check                                                          # exit 0
v/bin/python -c "import docutils; print(docutils.__version__)"           # 0.23.2
python validation/docutils-security-update/tests/docutils_battery.py    # battery
```

Security regression (CVE-2026-144965) — see `tests/docutils_battery.py` cases
`sec-*`: with `file_insertion_enabled=False`, an image directive referencing a local
file must not embed the file into HTML/ODT output. Old versions leak (verified), 0.23.2
refuses with a warning while legitimate embedding still works.

## Scope & safety

- No changes were made to PR #23, its implementation branches, or upstream o3de/o3de.
- The validation branch was created from the squash-merge commit of PR #23 because the
  PR head branch was auto-deleted on merge; the tree hash is identical to the PR HEAD
  tree and every file tested is hash-tied to `71cfc72` (see `requirements-file-hashes.json`).
- All security test fixtures use synthetic marker data; no real secrets, tokens or
  credentials are included in the change or this evidence.
