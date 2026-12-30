# LineageOS 24.0 for Samsung Galaxy Tab A8 LTE

Unofficial personal build for **SM-X205** (`gta8`). Android 17, ARM64 with 32-bit application support. These are build instructions and CI experiments. There are no flashing or bootloader operations in the workflows. Do not use source archives, emulator images or intermediate artifacts as update packages.

## SM-X205 DXJ5 B5 r3

[This run](https://github.com/TKieen/lineage24-gta8/actions/runs/52694249719) at [b355db8](https://github.com/TKieen/lineage24-gta8/tree/b355db8b8d72db5515010f4151a5142d4e023701) reused 28 verified build 8 artifacts and the standalone RC1 image. Only image and verification jobs ran. The [r3 workflow](.github/workflows/gta8-dxj5-r3.yml) requires the pinned, unexpired inputs. It never falls back to a full source build automatically.

| Full block OTA | Verified output |
|---|---|
| [Direct artifact](https://github.com/TKieen/lineage24-gta8/actions/runs/52694249719/artifacts/18218841835) | `lineage-24.0-UNOFFICIAL-gta8-SM-X205-DXJ5-B5-r3.zip` |
| Bytes | 1,575,416,841 |
| ZIP SHA-256 | `d3f4a9d0281e4f70722f0b9689bd43b937e0766317b683e39486f31ed30da48e` |
| Boot SHA-256 | `63ccdbb5e255d29e866c8c02164108212cb1e3b3f53e94a780c806e7622d26bd` |
| Recovery SHA-256 | `a1b74a944d64f9ba2e6dbe7ec08196066efd129944346ec5d1f7a7b3498940d4` |

Both images carry the SRPUI28A005 board name. The kernel, boot ramdisk and DTB remain unchanged. The OTA embeds the exact RC1 recovery and a new vendor patch verified against every byte of RC1. The installer keeps the original model and firmware guards and does not force a recovery write. See [how recovery updates work](ci-gta8/b5/README.md#r3-integration). Device boot, Samsung trust and recovery installation remain untested. Check the full ZIP digest because the internal Android fingerprint is shared with earlier builds.

## Standalone SM-X205 DXJ5 recovery RC1

The [recovery-only workflow](.github/workflows/gta8-recovery-dxj5.yml) reuses the r2 OTA below. [Run 52691804403](https://github.com/TKieen/lineage24-gta8/actions/runs/52691804403) completed in 2 minutes 37 seconds on one hosted runner. It reproduced the original signed recovery byte for byte, selected board `SRPUI28A005` and embedded all five entries of the public X205XXS5DXJ5 recovery DTBO. The kernel, ramdisk and DTB are unchanged.

| Standalone output | Verified value |
|---|---|
| [RC1 image](https://github.com/TKieen/lineage24-gta8/actions/runs/52691804403/artifacts/18216700885) | `lineage-24.0-recovery-gta8-SM-X205-DXJ5-B5-r2-RC1.img` |
| Size | 67,108,864 bytes |
| SHA-256 | `a1b74a944d64f9ba2e6dbe7ec08196066efd129944346ec5d1f7a7b3498940d4` |
| Trust | Same Android development identity as r2. No Samsung signature or physical boot test. |

The r2 ZIP and its older embedded recovery, boot image and top-level vbmeta are unchanged. The raw RC1 image is a separate test candidate. See [provenance, validation and limitations](ci-gta8/b5/README.md#standalone-recovery-rc1) before evaluating it. Actions artifacts expire after one day.

## Earlier DXJ5 B5 r2 build for the SM-X205

[The r2 run](https://github.com/TKieen/lineage24-gta8/actions/runs/52678766933) completed both jobs at [4881c84](https://github.com/TKieen/lineage24-gta8/commit/4881c848a7f451626135c69cfa568b114e17dc08). It reused 28 verified artifacts from build 8. The [DXJ5 profile](ci-gta8/b5/README.md) adds signed verification paths to the retained Samsung partitions `socko`, `prism` and `optics`. The installer requires the exact bootloader property `X205XXS5DXJ5`. There is no Samsung bootloader or modem update in the ZIP.

| r2 output | Verified value |
|---|---|
| Full recovery OTA | `lineage-24.0-UNOFFICIAL-gta8-SM-X205-DXJ5-B5-r2.zip` |
| Length | 1,575,246,125 bytes |
| SHA-256 | `4bf1b6c4e2c637f8a13f74494af89ef4d112ef71fd8aa2b14bc1980edb318a08` |
| Hardware testing | Pending. The development keys, recovery, driver loading and first boot have no device validation for this build. |

While all pinned artifacts are available, use [DXJ5 packaging](.github/workflows/gta8-dxj5.yml) to repeat the two jobs. After expiry, a future full run can select `dxj5_b5` in [the split workflow](.github/workflows/gta8-split.yml). This optional input defaults to off. It was added after the successful two-job run. Its source build path has only been checked offline against the original plan. The workflow has no automatic fallback to a fresh build.

## Distributed OTA workflow

[Split LineageOS 24 OTA for SM-X205](https://github.com/TKieen/lineage24-gta8/actions/workflows/gta8-split.yml) is the primary workflow. It runs only by manual dispatch from the main branch. It uses standard Ubuntu GitHub-hosted runners in this public repository. [Build one stage](.github/workflows/gta8-stage.yml) is a reusable workflow called by the parent. No local build or paid runner is required to launch it.

1. Prepare the physical [LTE hardware overlay](ci-gta8/ci/device.py). Check the public OTA, kernel, model and vendor manifest. Do not upload a stock backup or private credentials.
2. Prepare the pinned source set and construct the Soong and Kati graph for `lineage_gta8-cp2a-user` and `otapackage`. Fail if commands are unresolved. Project the actual dependencies into the [stage plan](ci-gta8/scripts/plan.py).
3. Schedule small batches of host utilities, generated files, native objects, framework dependencies, applications, installation and partitions. The job count depends on the graph. The plan reserves 8 GiB of free space during monitored stages.
4. Reassemble the target files, create the full block OTA and independently verify it in another job. The final build target is `lineage_gta8-ota.zip`. A successful verify job publishes this file as a direct one-day Actions artifact. Check its SHA-256 against the job summary.

The primary workflow uses temporary handoffs scoped to the same run. The receiving job checks the plan digest, run, source commit and file checksums. It selects the needed paths from each parent. A failed stage stops downstream assembly. An expired handoff requires a fresh run. Source compilation receives no GitHub token.

The [image-only workflow](.github/workflows/gta8-package.yml) has one explicit exception for [build 8](https://github.com/TKieen/lineage24-gta8/actions/runs/52569146700). Until those temporary artifacts expire, its image job can use only the 28 [pinned inputs](config/package-8.json) that the original image job restored. It checks the snapshot commit, plan, hardware and source trees, every archive ID, size and SHA-256, then the receipt and compressed payload. Verification still reads only the new image job's output. There is no user-selectable remote run or archive.

The image job corrects the upstream OpenCL aliases in vendor/lib and vendor/lib64. The versioned links now point into egl/ where the actual Mali drivers reside. The job checks ELF class, ARM type and OpenCL entry point names and resolves all eight aliases before building the filesystem images. No driver is replaced.

Source extraction uses up to four CPU processes. Nested Android projects wait for their parent directories. The workflow can run up to ten independent jobs per wave. Long operations report free disk space, available memory and swap every 90 seconds. The Soong bootstrap count (often 286 steps) covers the tool and Android.bp analysis only.

An optional checkpoint stores the verified graph, configured inputs and Ninja manifests before scheduling the jobs. A cache hit still runs the projection, stage checks and packaging. The cache key includes the hardware tree digest, source locks and graph generator. An archive above 1.45 GB or a repository cache usage estimate above 9.6 GB skips the checkpoint. The worker handoffs and ROM are excluded from this cache.

## Earlier build and test status (r1)

The first full SM-X205 block OTA passed both GitHub Actions verification jobs on December 30, 2026. [Build 8](https://github.com/TKieen/lineage24-gta8/actions/runs/52569146700) completed the first 52 jobs at [0de4f88](https://github.com/TKieen/lineage24-gta8/commit/0de4f88633d183f42d6998749a385bf651ed1fe9). A broken OpenCL symlink stopped image assembly. [Packaging and verification](https://github.com/TKieen/lineage24-gta8/actions/runs/52665884346) then passed at [7305f59](https://github.com/TKieen/lineage24-gta8/commit/7305f590849cf6646535e58a3eafaa4ad863274f), reusing those original inputs with the link correction.

| Output | Recorded value |
|---|---|
| File | `lineage_gta8-ota.zip` |
| Size | 1,575,247,855 bytes |
| SHA-256 | `a1d5e05175bd6dc5274a3f2842e435515b4af46fb7b3c61186e63af77af1b18a` |
| Checks | ZIP integrity, OTA certificate and CMS, pinned kernel, Android 17, block layout, X205 installer guard and vbmeta header |
| Hardware status | Untested on a device. No confirmation of recovery trust, boot or firmware compatibility. |

The Actions download expires after one day. Retain the exact ZIP and its digest separately. This earlier ZIP lacks the DXJ5 verification paths described above.

- [Hardware input check](https://github.com/TKieen/lineage24-gta8/actions/runs/52528365565) exercised public OTA extraction and the device overlay.
- [Three-job transfer test](https://github.com/TKieen/lineage24-gta8/actions/runs/52529193999) exercised synthetic graphs, metadata integrity and selective extraction on separate runners. It did not build Android.
- [First distributed build attempt](https://github.com/TKieen/lineage24-gta8/actions/runs/52528907612). See [workflow history](https://github.com/TKieen/lineage24-gta8/actions/workflows/gta8-split.yml) for later attempts. A successful plan alone is insufficient to establish ROM availability.
- [Single-runner experiment](.github/workflows/build.yml) is retained separately. It uses a conventional checkout and the `bacon` goal, with a 400 GB planning budget. That budget stopped [the original attempt](https://github.com/TKieen/lineage24-gta8/actions/runs/52520069232). The distributed workflow does not use that threshold.

## Provenance and scope

The [hardware inputs](config/source.json) are pinned to the [December 19, 2026 device configuration](https://github.com/ismail-demirbas/android_device_samsung_gta8common/tree/b87364e65c59a5f846eac25dc24a091c87d73719) and the [gta8 release](https://github.com/ismail-demirbas/android_device_samsung_gta8common/releases/tag/ota-linegeos24-20261219) by ismail-demirbas. The workflow uses the prebuilt LTE kernel, DTB and declared vendor files. [One pinned vendor library](https://github.com/iann404-t/vendor_samsung_gta8_x205/blob/a29b172f915619756205a4d2139d3aed193015a8/proprietary_full/lib/libwapi.so) supplies libwapi.so when missing from the package. All third-party material retains the applicable terms of its owners.

The split platform uses the [locked AOSStudio-derived Android sources](ci-gta8/locks/lineage-24.0.xml) dated November 21, 2026, with [additional physical-device inputs](ci-gta8/locks/gta8-archives.json). These revisions differ from the full-checkout experiment. It is a port, not a byte-for-byte reproduction of the author's release. See [attribution](ci-gta8/NOTICE), [patch list](ci-gta8/patches/lineage/series.tsv) and [toolchain pins](ci-gta8/locks/inputs.json).

This target excludes the emulator kernel, emulator package, microG, F-Droid, root and GApps. It uses Android's normal signed vbmeta output and restricts the OTA installer to the SM-X205. Experimental Android test keys are not production credentials. Whole-file CMS checks verify internal consistency. They cannot establish Samsung or recovery trust. Boot, LTE, encryption, firmware compatibility and recovery remain unverified. No additional performance, kernel or Dual Audio modifications are included.

## Storage experiments

[Measure Android 17 input sizes](.github/workflows/measure.yml) is a separate, manual benchmark on a standard Ubuntu runner. It measures one project at a time using allocated bytes for Git metadata, the checked-out files and a separate read-only SquashFS image compressed with Zstd. Temporary copies are discarded after each project.

- The [full profile](https://github.com/TKieen/lineage24-gta8/actions/runs/52521239488) measured seven repositories. The initial Clang transfer exceeded the per-command time budget, so that run is marked incomplete.
- The [Linux profile](https://github.com/TKieen/lineage24-gta8/actions/runs/52524076592) measured all four selected checkouts. For the same commits of build-tools, Rust and JDK 21, allocated Git and file space fell from 11.62 GiB to 4.41 GiB. Clang is excluded from that comparison.
- Taking the four Linux measurements plus the four other original checkouts gives 26.89 GiB for Git plus files, or 8.96 GiB for the read-only images alone. These are sums over eight input projects. They exclude intermediate build outputs, scratch space and packaging. The images have not been mounted or used to compile Android.
