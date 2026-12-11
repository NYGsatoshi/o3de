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

- [x] [Four-root production archive comparison](https://github.com/NYGsatoshi/o3de/actions/runs/48815256103) — SUCCESS, 10/10 trials. The test used the Windows profile cache artifact from the exact current-head successful upstream AR (run 47528207398, artifact 15938319753), verified its ZIP digest and run provenance, and verified the production workflow blob. On the same Windows NTFS runner, five alternating paired rounds restored all 48,920 files and 1,254 directories (14,048,605,758 bytes of source data), with zero missing, extra or changed paths or file contents in every trial. The four roots contained 13,309 ccache files, 2 Python package files, 132 third-party package files and 35,477 AutomatedTesting cache files.

| Metric (5 trials per method) | Legacy TAR | 7-Zip TAR |
| --- | ---: | ---: |
| Median creation wall time | 80.509 s | 80.379 s |
| Median extraction wall time | 116.423 s | 90.436 s |
| Median total creation + extraction wall time | 196.482 s | 173.012 s |
| Archive size | 14,138,823,680 bytes | 14,102,863,872 bytes |

The median paired differences (7-Zip minus legacy) were −0.139 s for creation, −20.366 s for extraction, and −17.951 s for creation plus extraction. The total was lower in all five pairs; creation alone varied between rounds (including two slower candidate trials). Archive size decreased by 35,959,808 bytes (0.254%). Each method produced identical archive SHA-256 hashes across its own five trials. The already-restored seed had no measured mtime changes in these round trips; this does not establish preservation of subsecond timestamps because the seed was previously archived by 7-Zip. This comparison excludes artifact transport and AP execution, which were evaluated separately within the scopes above.

<details>
<summary>Paired archive timings (seconds)</summary>

| Round | Legacy create | 7-Zip create | Legacy extract | 7-Zip extract | Total delta |
| --- | ---: | ---: | ---: | ---: | ---: |
| 1 | 82.738 | 80.379 | 116.423 | 102.073 | -16.710 |
| 2 | 80.509 | 80.371 | 115.973 | 98.161 | -17.951 |
| 3 | 63.643 | 81.430 | 108.874 | 88.509 | -2.578 |
| 4 | 103.824 | 77.703 | 118.892 | 89.384 | -55.628 |
| 5 | 63.598 | 82.576 | 127.395 | 90.436 | -17.981 |

[Raw reports and manifests (retention-limited)](https://github.com/NYGsatoshi/o3de/actions/runs/48815256103/artifacts/16546889017); verification commit `df97127e87715daba7f3e1efab21b7013711c86d`.

</details>

### Scope and limitations

The earlier [full-project comparison](https://github.com/NYGsatoshi/o3de/actions/runs/47505943977) found substantial overhead when zero analysis was disabled, and the Windows normal-analysis case failed its stability gate. Those changes were removed from this PR; they are not current-head regressions. Selective recovery and its performance acceptance criteria will be evaluated separately.

The original NTFS file-index collision has not been deterministically reproduced. The production workflow does not compare a complete source-to-archive manifest on every run. Existing damaged-cache migration and selective missing-product recovery remain separate considerations.

### Suggested rollout

After merge, maintainers may dispatch the existing AR workflow on development with `CLEAN_ARTIFACTS=true`, `windows_build=true` and the other platform switches disabled if only Windows caches need regeneration. The Windows Profile and Release jobs then skip the previous-run artifact lookup; the Asset and Test jobs consume artifacts from the new run. Confirm that the fresh artifacts were generated and uploaded and that the applicable jobs succeeded before relying on them. No existing artifact deletion is required by this proposal. This operational rollout has not been executed and is subject to maintainer approval. A structurally valid but already incomplete legacy archive may still restore successfully, so replacing the archive writer alone does not recover previously lost products.

---

## Follow-up (fork-only, not part of the PR description)

### Integration status (2026-12-12 JST)

The upstream development tip observed at audit was `94af235b378ad9aaf774e8a13b4ad1df4cf9e975`, 24 commits beyond the PR merge base. The upstream Windows workflow blob and both Windows/Android AP configuration blobs are unchanged since that merge base; the PR diff remains one file. The recorded full AR is for the existing PR head, not a new merged tree against that tip. GitHub reports the PR mergeable, but maintainer review, any branch freshness requirements, and the final merge-candidate checks still apply. Do not rebase solely for cosmetic freshness without checking the repository requirements.

The upstream PR title and description remain stale because the connected integration previously returned HTTP 403 on update. Copy the proposed title and description above into the upstream PR; keep the fork-only notes out of the upstream description.

### Separate selective-recovery prototype

Prototype branch: https://github.com/NYGsatoshi/o3de/tree/fix/asset-processor-selective-cache-recovery

The opt-in `--verifyCachedProducts` switch is intended to preserve default fast-scan behavior. It checks completed product existence in a bulk DB pass, selects affected sources and lets existing AnalyzeJob logic determine which jobs to run. This is unvalidated and must not be advertised as merge ready. Required acceptance: native tests; missing normal and intermediate products; disabled platforms; no unrelated processing; correctness and paired performance on intact and deliberately damaged full caches for Windows and Android; diagnostic review; explicit maintainer agreement on the performance budget. Check path normalization, scan lifecycle, database error fallback, and existing cache corruption migration.
