# Proposed title

Fix silent Windows artifact cache truncation in GitHub Actions

# Proposed PR description

## What does this PR do?

Addresses #19773 by replacing the Windows GitHub Actions cache archive writer and reader. Windows libarchive TAR can silently omit files while returning exit code 0 (libarchive/libarchive#1630).

- Use the runner's preinstalled 7-Zip executable to create and extract the existing `cache.tar`.
- Check native exit codes, reject missing or empty archive output, and prevent artifact upload after compression failure.
- Remove partially extracted cache roots on extraction failure before continuing with a rebuilt cache.
- Preserve the archive name, four cache roots and artifact configuration. This adds no dependency for ordinary local O3DE development.

The Windows and Android AssetProcessor build profiles are unchanged from development, including `--zeroAnalysisMode`. Selective recovery of previously missing products is a separate follow-up. Existing silently damaged caches may need to be invalidated or regenerated; this PR is not a general cache repair mechanism.

## How was this PR tested?

Production HEAD: `b0ce95302c8a325405b7469fa7f3c38d8f4c69ec`. The diff contains only `.github/workflows/windows-build.yml` (blob `bc7827741c603b4be70137e833dff9ef7075339e`).

### Upstream checks

- [x] [Validation](https://github.com/o3de/o3de/actions/runs/47528207397) — SUCCESS at the exact current HEAD.
- [x] [AR](https://github.com/o3de/o3de/actions/runs/47528207398) — SUCCESS at the exact current HEAD; all 14 executed jobs passed. Mac-Test and iOS-Test were skipped.
- [x] DCO check — SUCCESS.
- [x] Both AssetProcessor build configuration blobs match the base revision `8a928aa113c98592d93d70c156dbbe8076307390`.

### Archive integrity and warm-cache performance

- [x] Earlier isolated archive validation: 5/5 jobs, 20,021 paths and SHA-256 hashes across Windows runners, including Unicode, long paths and all four cache roots; valid, corrupt and blocked archive fixtures, upload guard and cleanup.
- [x] [Real MSVC ccache comparison](https://github.com/NYGsatoshi/o3de/actions/runs/47221112709): all 128 restored-cache compilations hit the cache with identical object hashes.
- [x] [Full AutomatedTesting archive-only comparison](https://github.com/NYGsatoshi/o3de/actions/runs/47528483852) — SUCCESS. Tested the identical production archive workflow blob using the earlier engine revision `ce0ac419d7af988d926a4166b39cace2050390fb` with zero analysis enabled. Five trials each for legacy TAR, 7-Zip TAR and direct copy used the same restored project cache. All 15 trials restored 35,477 files with matching contents, preserved product and database records, and processed zero assets with zero reported errors.

| Metric | Legacy TAR | 7-Zip TAR |
| --- | ---: | ---: |
| Archive creation (one measurement per method) | 4.711 s | 3.219 s |
| Archive size | 3,242,560,512 bytes | 3,220,589,568 bytes |
| Median extraction (5 trials) | 35.167 s | 22.340 s |
| Median AP wall time (5 trials) | 8.033 s | 7.866 s |

Median paired 7-Zip minus legacy differences: extraction −10.990 s; AP −0.034 s. Extraction measurements varied between trials; creation measurements are single observations, not a paired benchmark. 7-Zip changed the subsecond mtimes of 5,287 restored files (maximum difference 0.999937 s); it did not cause extra AP jobs in this workload. No metadata equivalence or universal performance guarantee is claimed.

- [ ] Complete the five-round paired archive creation/extraction benchmark on all four real production cache roots from the verified current-head Windows AR artifact, comparing paths, sizes and hashes and reporting timestamps separately. The [test harness](https://github.com/NYGsatoshi/o3de/tree/test/pr20230-four-root-archive-20261206) is prepared in the fork; no run result has been recorded yet.

### Scope and limitations

The earlier [full-project comparison](https://github.com/NYGsatoshi/o3de/actions/runs/47505943977) found substantial overhead when zero analysis was disabled, and the Windows normal-analysis case failed its stability gate. Those changes were removed from this PR; they are not current-head regressions. Selective recovery and its performance acceptance criteria will be evaluated separately.

The original NTFS file-index collision has not been deterministically reproduced. The production workflow does not compare a complete source-to-archive manifest on every run. Existing damaged-cache migration and selective missing-product recovery remain separate considerations.

---

## Follow-up (fork-only, not part of the PR description)

Prototype branch: https://github.com/NYGsatoshi/o3de/tree/fix/asset-processor-selective-cache-recovery

The opt-in `--verifyCachedProducts` switch is intended to preserve default fast-scan behavior. It checks completed product existence in a bulk DB pass, selects affected sources and lets existing AnalyzeJob logic determine which jobs to run. This is unvalidated and must not be advertised as merge ready. Required acceptance: native tests; missing normal and intermediate products; disabled platforms; no unrelated processing; correctness and paired performance on intact and deliberately damaged full caches for Windows and Android; diagnostic review; explicit maintainer agreement on the performance budget. Check path normalization, scan lifecycle, database error fallback, and existing cache corruption migration.
