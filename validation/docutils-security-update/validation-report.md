# Validation Report — docutils security update (CVE-2026-144965)

**Target:** NYGsatoshi/o3de PR #23 `[AgentFix] Update docutils to 0.23.2 (CVE-2026-144965)`
**Candidate:** HEAD `71cfc7257fb58d0adf0bd3b543e8c3b0bbe73a0c` — **Baseline:** `c72d584e1bf0124cbaa91a8604c72a88fcfdd2fa`
**Validation dates:** 2026-12-26 – 2026-12-27 **Validator:** independent agent validation (branch `AgentValidation/docutils-security-update`)

---

## Executive summary

PR #23 bumps the single pinned package `docutils` from 0.15.2 / 0.16 / 0.20.1 to
0.23.2 in the three requirements files that reference it, updating exactly the version
line and its two `--hash` lines per file (net +9/−10). The claimed vulnerability
(CVE-2026-144965, local file disclosure via image directives in the HTML/ODT writers)
was verified against OSV and NVD, **reproduced on the previously pinned versions**
(0.16 via the ODT writer, 0.20.1 via both the HTML and ODT writers) and **confirmed
fixed on 0.23.2**, which refuses embedding when `file_insertion_enabled=False` while
preserving legitimate embedding. Package integrity (PyPI digests == pinned hashes),
full hash-checked installation and `pip check` on the engine environment (CPython 3.12,
47 packages, freeze delta = docutils only), a 14-case functional battery across six
environments, SCA scanning (0.23.2 clean; the old pins additionally carried
CVE-2026-144963 and CVE-2026-144966), and repo-wide usage analysis (no direct docutils
imports anywhere in O3DE) all pass. Ten engine platform builds (iOS/Android/macOS/
Windows-Release/Linux-Profile) on the PR head SHA succeeded, including a full Windows
x64 build — directly verifying the Windows target. All full-file build-node resolution
failures and the fork "Validation" workflow failure are **pre-existing** (byte-identical
on the base commit and on unrelated PRs) and out of scope.

**Overall: the change is ready for upstream submission as a minimal, hash-pinned
security update.**

---

## 1. Change provenance (VAL-001)

- PR #23, opened 2026-12-26T23:42:48Z, squash-merged into `security/update-docutils`
  at 2026-12-26T23:49:58Z (merge commit `3535038725a3bce5b34337d4c44cd9f7c21578e6`).
- HEAD `71cfc72` (2 commits), BASE `c72d584`; merge-commit tree `998dff1…` is
  hash-identical to the HEAD tree (verified locally with git).
- Commit 2 (`71cfc72`) exactly reverts the accidental six/MarkupSafe line-continuation
  churn introduced by commit 1 (`b5dc09b`); the net diff touches only docutils version
  and hash lines in 3 files.
- The base version of `python/requirements.txt` is byte-identical (blob
  `f9f9ff8414b6…`) to upstream `o3de/development`'s file — the PR branch sits on current
  upstream state.

Deviation note: the PR head branch was auto-deleted on merge, so the validation branch
was created from the squash-merge commit (same tree); all tested files are hash-tied
to `71cfc72` via `requirements-file-hashes.json`.

## 2. External verification (VAL-002 / VAL-004)

- CVE-2026-144965: OSV + NVD records verified (fixed in 0.23.1; fix commit `a761540f`;
  CVSS 4.0 8.7 HIGH; CWE-73). See `security-validation-report.md`.
- docutils 0.23.2 (PyPI, published 2026-12-17): wheel and sdist downloaded; computed
  SHA-256 match both PyPI's digests and the PR's pinned hashes. `Requires-Python >= 3.9`,
  no runtime dependencies, not yanked (`package-integrity.json`).

## 3. Dependency resolution and installation (VAL-003/005/006)

- Inventory: docutils occurs only in the 3 requirements files; no direct imports
  anywhere in O3DE (`dependency-inventory.json`).
- Engine (`python/requirements.txt`): the file targets Python >= 3.12 (`numpy==2.5.4`
  requires it; identical at base). Full hash-checked install on CPython 3.12.16:
  **candidate exit 0, `pip check` 0, docutils 0.23.2**; baseline identical except
  docutils 0.15.2; `pip freeze` delta = docutils only.
- Build-node files (target win_amd64 / Python 3.10): `docutils==0.23.2` (exact PR
  lines, hash-checked) resolves cleanly. Full-file resolution fails at multiple
  **pre-existing** stale pins (futures, p4python, psutil, pywin32, dateutil, pyxb,
  urllib3-hash-missing) — identical failures on baseline snapshots; a diagnostic
  closure check (dropping only pyxb, adding urllib3's official hash) resolves the whole
  remaining Windows set including docutils 0.23.2. Details and classification:
  `dependency-resolution-*.json`, `regression-analysis.md`.

## 4. Functional & baseline comparison (VAL-007/008/009)

14-case battery (parse, HTML/HTML4/ODT generation, Unicode, error handling, CLI
`rst2html`, security cases, positive controls) run on 0.15.2 / 0.16 / 0.20.1 / 0.23.2
standalone venvs (CPython 3.10.22) and on the full engine candidate/baseline
environments (CPython 3.12.16). 0.23.2 passes everything; old versions pass except
pre-existing quirks (0.15.2 ODT writer broken on modern Python — which the update
fixes). Results: `functional-test-results.json`; analysis: `api-compatibility-report.md`.

## 5. Security validation (VAL-010/011)

Reproduction matrix (all with `file_insertion_enabled=False`):

| Path | 0.16 | 0.20.1 | 0.23.2 |
|---|---|---|---|
| HTML `image_loading='embed'` | n/a (feature absent) | **leak (data URI)** | refused + warning |
| HTML non-image local file | n/a | **leak** | refused + warning |
| ODT image embed | **leak (Pictures/)** | **leak (Pictures/)** | refused, 0 pictures |
| Positive control (enabled) | n/a | works | works |

pip-audit: docutils 0.23.2 — no findings; 0.15.2/0.16/0.20.1 — CVE-2026-144963 and
CVE-2026-144966 (both fixed in 0.23.1, so also covered). Engine-env remaining findings
(idna, pillow, pytest, pygments) are identical in baseline and candidate — out of
scope. CVE-2026-144965 itself is not matched by pip-audit due to unresolved OSV ranges
(data-quality issue); verified directly instead. Full details:
`security-validation-report.md`.

## 6. Platform matrix & bootstrap (VAL-012/013/014)

- Engine platform builds on the PR head SHA (fork CI, run 52026585995): **10
  successes at evidence time** — iOS-Profile, iOS-Asset, Android-Profile, Android-Asset,
  Android-Gradle, Mac-Profile, Mac-Asset, **Windows-Release (x64, 259 min)**,
  **Linux-Profile (262 min)**. Windows-Profile and Linux-Asset were still running.
  Each of these full engine builds installs `python/requirements.txt` (docutils 0.23.2)
  during CMake configure — the Windows-Release and Linux-Profile successes directly
  verify the Windows/Linux targets with the new pin.
- Local Linux x64: full engine environment validation (install + pip check + battery).
- Real Windows x64 Python-installation evidence: the dedicated workflow on this branch
  (`.github/workflows/docutils-security-validation.yaml`) plus the Windows-Release
  engine build success.
- Engine bootstrap procedure (`python/get_python.sh`: `pip install --no-deps -r
  requirements.txt` + editable install of `scripts/o3de`) reproduced manually with the
  hash-checked file install; full CMake configure (needs the 3rd-party package store)
  was represented by the CI builds above. Build-node install path documented
  (choco Python 3.10.11 + `pip3 install -r` from the Common folder).

## 7. CI evidence (VAL-015/016/017)

14 check runs recorded with run/job IDs, timestamps and durations (`ci-evidence.json`):

- 10 platform build successes on the PR head (incl. Windows-Release x64 and
  Linux-Profile).
- Fork "Validation" workflow failure (3 s): **pre-existing** — identical 2 s failure on
  unrelated PR #22.
- PR #22 Windows build failures did NOT reproduce on this PR (Windows-Release passed
  on the PR head) — the earlier concern is closed.
- Engine builds do not report numeric Python-requirements test counts; per-platform
  build success/failure is the CI evidence for the requirements change, supplemented
  by the 14-case battery per environment in this evidence set.

## 8. Gate assessment

| Gate | Verdict |
|---|---|
| G01 change scope minimal & correct target | PASS |
| G02 target version covers fix | PASS (0.23.2 ≥ 0.23.1) |
| G03 hashes pinned and verified | PASS |
| G04 dependency resolution | PASS (engine); build-node pre-existing blockers classified, not a regression |
| G05 clean install + pip check | PASS (engine, real install); Windows real install via dedicated workflow (pre-existing blockers documented) |
| G06 functional regression tests | PASS |
| G07 security fix effective | PASS |
| G08 no new vulnerabilities | PASS |
| G09 API compatibility | PASS |
| G10 platform matrix | PASS (Windows/Linux/iOS/Android/macOS engine builds verified on PR head) |
| G11 CI builds | PASS WITH CONDITIONS (10 success at snapshot; Windows-Profile/Linux-Asset completing; pre-existing Validation-job failure excluded) |
| G12 documentation / PR body | PASS |
| G13 no secrets or credentials | PASS |
| G14 maintainability | PASS |

## 9. Conditions and follow-ups

1. Final state of Windows-Profile / Linux-Asset engine builds on run 52026585995
   (in progress at evidence time; Windows-Release already passed on the same head).
2. Build-node requirements staleness (futures/p4python/psutil/pywin32/dateutil/pyxb/
   urllib3-hash) — recommend a **separate** maintenance PR; do not bundle with the
   security update.
3. Consider a follow-up upstream PR to drop the now-unneeded legacy docutils pin from
   `python/requirements.txt` entirely (no consumer requires it) — separate from this
   security fix to keep review minimal.

**Conclusion: APPROVED for upstream submission** as a minimal, hash-pinned security
update with the conditions above documented.
