# Proposed title

Fix silent Windows artifact cache truncation in GitHub Actions

# Proposed PR description

## What does this PR do?

Addresses #19773 by changing the Windows GitHub Actions artifact archive producer and consumer. The Windows libarchive TAR implementation can silently omit files and return success (libarchive/libarchive#1630).

- Use the preinstalled 7-Zip executable to create and extract the existing `cache.tar`.
- Check native exit codes, reject missing or empty archive output, and prevent upload after compression failure.
- Clear the four cache roots after unsuccessful extraction, preserving the fallback to rebuilding the cache.
- Preserve the archive name, input roots and artifact configuration. No dependency is added for ordinary local O3DE development.

The Windows and Android AssetProcessor profiles match development, including `--zeroAnalysisMode`. Selective recovery of already-missing products is a separate follow-up, not part of this PR. Existing damaged caches may require invalidation or regeneration; this change is not a general cache repair mechanism.

## How was this PR tested?

Production HEAD at the time of this draft: `b0ce95302c8a325405b7469fa7f3c38d8f4c69ec`. The PR diff contains only `.github/workflows/windows-build.yml`. Its blob is unchanged from the previously tested revision `ce0ac419d7af988d926a4166b39cace2050390fb`; both asset profiles match the base revision `8a928aa113c98592d93d70c156dbbe8076307390`.

- [x] Earlier isolated archive validation: 5/5 jobs, 20,021 paths and SHA-256 hashes across Windows runners, including Unicode, long paths and all four cache roots; valid, corrupt and blocked TAR fixtures, upload guard and cleanup.
- [x] Real MSVC ccache 4.14.4 comparison: all 128 restored-cache compilations hit the cache, with identical object hashes ([run](https://github.com/NYGsatoshi/o3de/actions/runs/47221112709)).
- [x] Previous full AutomatedTesting counterfactual comparison ([run](https://github.com/NYGsatoshi/o3de/actions/runs/47505943977)). Under zero analysis, both TAR methods restored the same cache bytes and processed zero assets with zero reported errors in every intact trial (five trials per condition). Per-condition AP wall-time medians were 10.761 s for legacy TAR and 10.884 s for 7-Zip; the median paired difference was +0.022 s, excluding archive creation/extraction.
- [x] Historical upstream Validation and AR passed at the previous revision ([Validation](https://github.com/o3de/o3de/actions/runs/47336658965), [AR](https://github.com/o3de/o3de/actions/runs/47336659079)).
- [ ] Exact-current-head upstream [Validation](https://github.com/o3de/o3de/actions/runs/47528207397) and [AR](https://github.com/o3de/o3de/actions/runs/47528207398).
- [ ] Archive-only full-project comparison with production zero-analysis options, including archive creation and extraction wall times ([run](https://github.com/NYGsatoshi/o3de/actions/runs/47528483852)).

### Scope adjustment

The full-project comparison found significant overhead after disabling zero analysis: Android 6.479/35.502 s (zero/normal, no asset jobs) and Windows legacy/7-Zip normal-analysis medians of 344.094/344.298 s (802 processed assets and eight reported errors each). The normal-analysis Windows comparison failed its product/database stability gate. Direct-copy controls and intermediate-assets-only copy diagnostic trials had zero extra jobs. Neither asset profile is changed by this PR.

7-Zip TAR stores mtimes at second resolution. The previous full comparison found no extra AP jobs for intact zero-analysis caches, but metadata equivalence is not claimed. Production does not perform a full source-to-archive manifest comparison on every run, and the original NTFS collision was not deterministically reproduced. Existing corrupted-cache migration and selective missing-product recovery remain separate considerations.

---

## Follow-up (fork-only, not part of the PR description)

Prototype branch: https://github.com/NYGsatoshi/o3de/tree/fix/asset-processor-selective-cache-recovery

The opt-in `--verifyCachedProducts` switch is intended to preserve default fast-scan behavior. It checks completed product existence in a bulk DB pass, selects affected sources and lets existing AnalyzeJob logic determine which jobs to run. This is unvalidated and must not be advertised as merge ready. Required acceptance: native tests; missing normal and intermediate products; disabled platforms; no unrelated processing; correctness and paired performance on intact and deliberately damaged full caches for Windows and Android; diagnostic review; explicit maintainer agreement on the performance budget. Check path normalization, scan lifecycle, database error fallback, and existing cache corruption migration.
