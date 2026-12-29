# LineageOS 24.0 for Galaxy Tab A8 LTE

Personal, unofficial GitHub Actions build recipes for **SM-X205** (`gta8`). The initial target is an unmodified Android 17 build using the hardware configuration and prebuilt kernel from [ismail-demirbas](https://github.com/ismail-demirbas/android_device_samsung_gta8common/tree/b87364e65c59a5f846eac25dc24a091c87d73719).

The runner check measures available resources and verifies the developer's [December 19, 2026 release](https://github.com/ismail-demirbas/android_device_samsung_gta8common/releases/tag/ota-linegeos24-20261219). A successful check does not constitute a source build or a device test.

No tablet backups, account credentials or signing keys belong here. This repository has no flashing steps. The SM-X200 Wi-Fi model is outside the target. Firmware compatibility needs independent device testing.

## Current result

**No new ROM ZIP was produced.** The [first source workflow run](https://github.com/TKieen/lineage24-gta8/actions/runs/52520069232) verified the OTA's SHA-256, CRCs and CMS integrity, staged 1,073 declared vendor files and generated the vendor makefiles. The standard runner had 4 CPUs, 15 GiB of RAM and 88 GiB free at the start. The capacity check stopped the job before the full Android sync with 85 GiB remaining. Compilation, linking, signing and output checks have not run. The initial pre-sync project counter showed zero checked-out projects. The script now counts the resolved manifest instead. That reporting change has not been rerun.

## Workflows

- [Runner and upstream checks](.github/workflows/check.yml) measure actual disk and RAM, check the input digest, test ZIP CRCs and inspect the Android version.
- [Build from source](.github/workflows/build.yml) runs on manual dispatch from `main` on the standard public Ubuntu runner. The workflow uses read-only repository permissions. The compiler never runs on the developer PC.
- The workflow stops with a failed capacity check if the full sync does not fit the selected budget. This intentionally produces **no ROM artifact**. The 400 GB budget follows [LineageOS build guidance for recent branches](https://lineageos.github.io/lineage_wiki/devices/b0s/build/). It is a planning allowance, not a measured lower bound for gta8. The same guide recommends 64 GB RAM. GitHub limits [hosted jobs](https://docs.github.com/en/actions/reference/limits) to six hours. Rerunning on the same class of runner will usually have the same limitation.

## Storage experiments

[Measure Android 17 input sizes](.github/workflows/measure.yml) is a separate, manual benchmark on a standard Ubuntu runner. It measures one project at a time using allocated bytes for Git metadata, the checked-out files and a separate read-only SquashFS image compressed with Zstd. Temporary copies are discarded after each project.

- The [full profile](https://github.com/TKieen/lineage24-gta8/actions/runs/52521239488) measured seven repositories. The initial Clang transfer exceeded the per-command time budget, so that run is marked incomplete.
- The [Linux profile](https://github.com/TKieen/lineage24-gta8/actions/runs/52524076592) measured all four selected checkouts. For the same commits of build-tools, Rust and JDK 21, allocated Git and file space fell from 11.62 GiB to 4.41 GiB. Clang is excluded from that comparison.
- Taking the four Linux measurements plus the four other original checkouts gives 26.89 GiB for Git plus files, or 8.96 GiB for the read-only images alone. These are sums over eight input projects. They exclude intermediate build outputs, scratch space and packaging. The images have not been mounted or used to compile Android.

The next research target is an OTA dependency graph for gta8. [AOSStudio's staged build](https://github.com/aosstudio/avd/actions/runs/51070080423) demonstrates a possible approach for an Android 17 emulator. Its graph, kernel, partitions and final package are unsuitable for a physical Galaxy Tab A8. The full ROM workflow retains its original capacity policy.

## Input provenance

[Source pins](config/source.json) cover the manifest, device configuration, extraction utilities, vendor configuration, kernel and published base ZIP. Android platform projects may still follow their manifest branches. A successful full sync records the resolved revisions on the runner. A byte-for-byte reproduction of the upstream release is not promised.

The device tree comes from [ismail-demirbas](https://github.com/ismail-demirbas/android_device_samsung_gta8common). The scripts read the LTE vendor image inside the public release offline. Only paths listed in the device tree are staged. The pinned [libwapi.so source](https://github.com/iann404-t/vendor_samsung_gta8_x205/blob/a29b172f915619756205a4d2139d3aed193015a8/proprietary_full/lib/libwapi.so) supplies one file if absent. Third-party binaries remain subject to their owners’ terms. No vendor tree or device backups are committed here.

## Output policy

The target is `lineage_gta8-cp2a-user`, built by `m bacon` with the prebuilt kernel of the LTE device tree. No additional kernel, performance, root, GApps or Bluetooth patches are applied. The output check requires an Android 17 full block OTA, LTE model checks, a matching kernel, a valid ZIP and a matching whole-file signature. CMS verification checks consistency with the embedded certificate. It cannot establish that a particular recovery trusts it.

A successful run uploads the new ROM ZIP directly as a one-day Actions artifact. Compare its SHA-256 with the job summary. Never substitute a source archive or an outer ZIP for an OTA. No successful source build or hardware compatibility is claimed until independently verified.
