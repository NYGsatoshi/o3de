# API Compatibility Report (VAL-007)

## 1. How O3DE uses docutils

Repo-wide usage analysis (ripgrep over the repository tree + GitHub code search over
`o3de/o3de` development):

- `import docutils` / `from docutils ...`: **0 hits** — no engine or script code imports
  docutils directly.
- docutils appears only as a pinned entry in exactly 3 requirements files:
  - `python/requirements.txt` (engine runtime Python; annotation `# botocore` — a
    historical, legacy pin)
  - `scripts/build/build_node/Platform/Common/requirements.txt` (pre-SCM build-node env)
  - `scripts/build/build_node/Platform/Windows/requirements.txt` (pre-SCM build-node env)
- Consumers are pip-level installs only (`get_python.sh` → `pip install --no-deps -r
  python/requirements.txt`; build-node provisioning via `pip3 install -r`).
- No pinned package imposes an upper bound on docutils: wheel metadata verified for
  botocore 1.19.18 / 1.29.135 / 1.43.121 — none declares a docutils dependency anymore.
  The pin is vestigial but retained deliberately by the PR to keep the diff minimal.

**Consequence:** the API-compatibility surface relevant to O3DE is "docutils installs
and imports cleanly alongside the pinned set", plus the public API exercised by generic
tooling that could plausibly run in those environments (rst → HTML/ODT conversion).

## 2. Public API surface exercised and verified

The 14-case battery (see `functional-test-results.json`) compares the old pins
(0.15.2 / 0.16 / 0.20.1) with the candidate (0.23.2) on identical inputs:

| API / behavior | 0.15.2 | 0.16 | 0.20.1 | 0.23.2 |
|---|---|---|---|---|
| `import docutils`, `docutils.__version__` | ok | ok | ok | ok |
| `docutils.core.publish_doctree` (section traversal w/ `traverse`→`findall` fallback) | ok | ok | ok | ok |
| `docutils.core.publish_string` writer `html5` | ok | ok | ok | ok |
| writer `html4css1` (classic html4) | ok | ok | ok | ok (html4css2 also available) |
| writer `odf_odt` | broken on py≥3.9 (pre-existing) | ok | ok | ok |
| `publish_parts` (`title` etc.) | ok | ok | ok | ok |
| Unicode/UTF-8 document (CJK + accented text) | ok | ok | ok | ok |
| Malformed rst → system messages without crash | ok | ok | ok | ok |
| CLI entry point `rst2html` | ok | ok | ok | ok |
| Image embedding (positive control, `file_insertion_enabled=True`) | n/a | n/a | ok | ok |

Version-behavior notes (all pre-existing, none block the update):

- `findall` on doctrees exists since docutils 0.18; older versions use `traverse`. The
  battery handles both — this is a docutils-internal API change, irrelevant to O3DE
  since nothing in O3DE calls it.
- 0.23 deprecates the legacy `embed_images` setting in favor of `image_loading: embed`
  (warning emitted if the old setting is used); the new setting is what the security
  fix keys on. No O3DE code configures either.

## 3. Removal risk assessment

Because no in-repo code imports docutils, the only realistic consumers are:

1. pip itself during installation of the requirements closure — verified compatible
   (installs clean, `pip check` clean, on the engine's Python 3.12 and, for the
   docutils pin alone, on win_amd64/Python 3.10).
2. Hypothetical external tooling in the build-node pre-SCM environments — the public
   rst→HTML/ODT API and CLI remain present and tested on 0.23.2.

**Verdict: PASS** — no O3DE-relevant API surface is affected by 0.15.2/0.16/0.20.1 →
0.23.2.
