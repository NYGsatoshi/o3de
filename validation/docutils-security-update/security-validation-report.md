# Security Validation Report — CVE-2026-144965 / docutils update

## 1. Vulnerability identification (VAL-002)

**CVE-2026-144965** — *Docutils before 0.23.1 Local File Disclosure via Image Directives*

| Field | Value |
|---|---|
| Source A (OSV) | `https://api.osv.dev/v1/vulns/CVE-2026-144965` (published 2026-12-04, CNA: VulnCheck) |
| Source B (NVD) | `https://nvd.nist.gov/vuln/detail/CVE-2026-144965` (status: Awaiting Analysis) |
| CWE | CWE-73 (External Control of File Name or Path) |
| Affected | docutils < 0.23.1 (PyPI `docutils`) |
| Fixed in | 0.23.1 |
| Fix commit | `a761540f7f6479be42948991a662f7b54e1f118e` (docutils/docutils) |
| Severity | CVSS 4.0 **8.7 HIGH** (NVD secondary); PR body cites CVSS 3.1 7.5 — both describe the same Important/High issue |

Mechanism: the HTML and ODT writers embed image-directive files into the generated
document even when `file_insertion_enabled` is disabled. An attacker who can supply
reStructuredText can reference arbitrary local paths in image directives and have
readable files embedded into the generated HTML (base64 data URI) or ODT (embedded
Pictures/) documents, i.e. local file disclosure.

Code inspection of installed packages confirms the fix and the vulnerable code paths:

- docutils 0.20.1 `writers/_html_base.py` `visit_image()`: `if self.image_loading == 'embed':`
  reads any local path and base64-embeds it — **no** `file_insertion_enabled` check.
- docutils 0.23.2 `writers/_html_base.py` `visit_image()`: adds
  `elif loading == 'embed' and not self.settings.file_insertion_enabled:` → refuses with
  "Cannot embed image, file insertion disabled."
- docutils 0.23.2 `writers/odf_odt/__init__.py` `visit_image()`: first statement is
  `if not self.settings.file_insertion_enabled:` (guard before embedding).

Two further CVEs affecting the same range were found during SCA (both fixed in 0.23.1,
so the target version 0.23.2 covers them as well):

- **CVE-2026-144963** — TeX injection in the LaTeX writer (GHSA-c3cf-rq9c-2hg9)
- **CVE-2026-144966** — cross-site scripting (GHSA-v94f-35v7-v735)

## 2. Exploit reproduction (VAL-010)

Attacker model: untrusted reStructuredText is processed by a service with
`file_insertion_enabled=False` (the standard hardening); the attacker points an image
directive at a local file. Fixture: synthetic marker files only (a marker-bearing PNG
and a marker .txt) — no real secrets.

| Case (settings: `file_insertion_enabled=False`) | 0.15.2 | 0.16 | 0.20.1 | **0.23.2** |
|---|---|---|---|---|
| HTML embed via `image_loading='embed'` (writer setting) | no vector* | no vector* | **LEAK** | **refused + warning** |
| HTML embed via `:loading: embed` directive option | no vector* | no vector* | no vector* | **refused + warning** |
| HTML embed of a non-image .txt local file | no vector* | no vector* | **LEAK** | **refused + warning** |
| ODT writer image embed (ODT always embeds) | broken on py3.10† | **LEAK** (marker in Pictures/) | **LEAK** (marker in Pictures/) | **refused, 0 pictures** |
| Positive control: embedding works when `file_insertion_enabled=True` | n/a† | n/a‡ | works | works (data URI + ODT picture) |

\* 0.15.2/0.16 HTML writers predate the image-embed feature, so the HTML vector does
not exist there; their ODT writers are still vulnerable (0.16 verified; 0.15.2 ODT
writer crashes on modern Python).
† 0.15.2 ODT writer uses `ElementTree.getchildren()` which was removed in Python 3.9 —
pre-existing incompatibility, unrelated to this PR; ironically the update *fixes* ODT
support on the engine's Python 3.12.
‡ 0.16 positive-control hit a pre-existing writer bug (`TypeError: can't multiply
sequence by non-int of type 'float'` when scaling unitless `:width: 1`) — old-version
behavior, not a regression of the candidate.

Conclusion: the vulnerability is real and reproducible on the previously pinned
versions (0.16 Common build-node, 0.20.1 Windows build-node), and **0.23.2 blocks all
reproduction paths while preserving legitimate embedding**.

## 3. SCA scan (VAL-011)

Tool: `pip-audit 2.10.1` (OSV/PyPI advisory backend), requirements-file mode
(`--no-deps --disable-pip`, hash-checked pins honored).

| Audited set | docutils findings | Other findings |
|---|---|---|
| engine requirements @ head (docutils 0.23.2) | **none** | idna 3.7 (PYSEC-2026-215), pillow 13.0.0 (CVE-2026-137940), pytest 8.4.2 (PYSEC-2026-1845), pygments 2.19.2 (PYSEC-2026-2987) |
| engine requirements @ base (docutils 0.15.2) | **CVE-2026-144963, CVE-2026-144966** | identical set of 4 (same versions) |
| docutils 0.15.2 alone | CVE-2026-144963, CVE-2026-144966 | — |
| docutils 0.16 alone | CVE-2026-144963, CVE-2026-144966 | — |
| docutils 0.20.1 alone | CVE-2026-144963, CVE-2026-144966 | — |
| docutils 0.23.2 alone | **none** | — |

Notes:

- CVE-2026-144965 itself is not matched by pip-audit because the OSV record's
  `affected` ranges are unresolved (`unresolved_ranges` — a data-quality limitation of
  that record). The CVE was therefore verified directly against OSV/NVD records **and**
  behaviorally (Section 2). All other docutils CVEs are matched and confirm the version
  analysis.
- The remaining engine findings are pre-existing pins of unrelated packages, identical
  in baseline and candidate, and out of scope for this change (the PR correctly does
  not touch them).

## 4. Target version assessment

- 0.23.2 > 0.23.1 → covers all three CVEs (144963, 144965, 144966).
- Latest release at validation time; not yanked; `Requires-Python >= 3.9` (satisfied by
  engine Python 3.12 and build-node Python 3.10); no runtime dependencies (pure-Python).
- Both pinned hashes match PyPI (see `package-integrity.json`).

## 5. Verdict

- **Security Gate (G07/G08): PASS.** The update eliminates the disclosed vulnerability
  class for the versions in use, introduces no known vulnerability, and preserves
  legitimate functionality.
