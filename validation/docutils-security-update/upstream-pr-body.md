# Proposed upstream PR body (o3de/o3de) — VAL-020

> Apply against `o3de/o3de:development` with the same content as PR #23
> (HEAD `71cfc7257fb58d0adf0bd3b543e8c3b0bbe73a0c`). Template sections follow the
> O3DE pull request guidelines ("What does this PR do?" / "How was this PR tested?").

---

## Description

`docutils` is currently pinned to vulnerable versions in the three requirements files
that reference it, and the pin is covered by multiple published advisories:

- **CVE-2026-144965** — local file disclosure via image directives in the HTML and ODT
  writers (fixed in docutils 0.23.1). With `file_insertion_enabled=False`, the HTML
  writer's `image_loading: embed` mode and the ODT writer still read the referenced
  local file and embed it into the generated document, so untrusted reStructuredText
  can exfiltrate readable local files.
- **CVE-2026-144963** — TeX injection in the LaTeX writer (GHSA-c3cf-rq9c-2hg9).
- **CVE-2026-144966** — cross-site scripting (GHSA-v94f-35v7-v735).

All three are fixed in docutils 0.23.1. This PR bumps the pin to **0.23.2** (the latest
release) with the exact PyPI hashes, in the three affected files:

| File | Old pin | New pin |
|---|---|---|
| `python/requirements.txt` | `docutils==0.15.2` | `docutils==0.23.2` |
| `scripts/build/build_node/Platform/Common/requirements.txt` | `docutils==0.16` | `docutils==0.23.2` |
| `scripts/build/build_node/Platform/Windows/requirements.txt` | `docutils==0.20.1` | `docutils==0.23.2` |

Only the version line and its `--hash` lines are changed in each file; no other
packages are touched, so the diff stays reviewable as a pure security bump.

Notes:

- docutils is not imported anywhere in the engine — it is a legacy pinned dependency
  (historically via botocore) — so the risk of the version bump is limited to
  installation-time compatibility.
- `botocore` no longer declares a `docutils` dependency in any pinned version here, so
  there is no version-constraint conflict.
- docutils 0.23.2 requires Python >= 3.9; the engine Python (3.12) and the build-node
  environments (Python 3.10) both satisfy this.

## What does this PR do?

Updates the `docutils` pin from the vulnerable 0.15.2 / 0.16 / 0.20.1 to 0.23.2 in the
three requirements files that reference it, remediating CVE-2026-144965 (local file
disclosure via image directives in the HTML and ODT writers, fixed in 0.23.1) and
additionally CVE-2026-144963 and CVE-2026-144966 (same fixed version). The two pinned
SHA-256 hashes per file are updated to the official PyPI digests for 0.23.2. No other
lines are changed.

## How was this PR tested?

Validation evidence (independent, hash-verified; full log set on the validation branch
`AgentValidation/docutils-security-update` under `validation/docutils-security-update/`):

- **Package integrity:** `docutils-0.23.2-py3-none-any.whl` and `.tar.gz` downloaded
  from PyPI; computed SHA-256 match PyPI's digests and the hashes pinned in this PR.
- **Clean install / dependency check:** full hash-checked `pip install -r
  python/requirements.txt` on CPython 3.12 (the engine Python per the file's own
  `numpy==2.5.4 Requires-Python >=3.12` constraint): exit 0, `pip check` clean, 47
  packages, and `pip freeze` delta versus the old pin is exactly `docutils` and nothing
  else. For the build-node files, the pinned `docutils==0.23.2` resolves cleanly for
  win_amd64 / Python 3.10.
- **Functional smoke tests:** a 14-case battery (rst parsing, HTML/HTML4/ODT
  generation, Unicode documents, malformed-input handling, `rst2html` CLI, image
  embedding) passes identically before and after the bump (0.15.2/0.16/0.20.1 vs
  0.23.2), on both a standalone docutils environment and the full engine requirements
  environment. The old 0.15.2 ODT writer is actually broken on modern Python
  (`ElementTree.getchildren` removed in 3.9); 0.23.2 works.
- **Security regression test (CVE-2026-144965):** with `file_insertion_enabled=False`,
  an image directive referencing a local marker file is embedded into the HTML output
  (base64 data URI) and into the ODT package (`Pictures/`) on 0.16 / 0.20.1 — the
  vulnerability is reproduced. On 0.23.2 all such embedding attempts are refused with
  a warning, while legitimate embedding with `file_insertion_enabled=True` still works.
- **SCA:** `pip-audit` reports no findings for docutils 0.23.2 (the old pins are
  flagged for CVE-2026-144963 and CVE-2026-144966); all other findings in the engine
  requirements are pre-existing and untouched by this PR.
- **CI:** full engine platform builds pass on the change on iOS, Android, macOS,
  Windows (Release config, x64) and Linux — see the validation branch's
  `ci-evidence.json` for run/job IDs (fork CI run 52026585995, PR head SHA 71cfc72).

Does not affect gameplay or engine behavior (no code imports docutils).

## Additional notes

- Pre-existing staleness in the build-node requirements files (`futures`, `p4python`,
  `psutil`, `pywin32`, `dateutil`, `pyxb` pins, and the un-hashed `urllib3` line in the
  Windows file) is **not** addressed here to keep this a minimal, reviewable security
  bump; it should be handled in a separate maintenance change.
- The docutils pin itself is now vestigial (no consumer requires it); removing it can
  also be considered separately.

Signed-off-by: Hirota Satoshi <202610880@edu.nishiyamato.ed.jp>
