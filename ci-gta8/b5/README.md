# SM-X205 XEV · DXJ5 B5 profile

## R3 integration

[The two-job workflow](../../.github/workflows/gta8-dxj5-r3.yml) combines [build 8](../../config/package-8.json) with the verified [RC1 artifact](https://github.com/TKieen/lineage24-gta8/actions/runs/52691804403/artifacts/18216700885). The job verifies the original run, commit, digest, exact size, board and five factory overlay digests. It overlaps up to three transfers, then checks and extracts each input in order. No user backup, private key or device data is used.

[The r3 profile](r3.py) changes the normal boot board field to SRPUI28A005, keeps the existing external DTBO arrangement, provides RC1 to the Android target files before [make_recovery_patch](https://github.com/LineageOS/android_build/blob/90d006387398ae6899145e6531a304500cfa0f70/tools/releasetools/make_recovery_patch.py) and then verifies the recovery patch and metadata. The standard non-A/B packaging path regenerates vendor, the normal AVB verification graph and the signed OTA. The ZIP contains the exact RC1 image. Job image verifies the vendor patch maps the new boot image to RC1. Both jobs check the device gate, unchanged physical write policy, boot contents and RC1 digest.

The updater still writes boot, vbmeta and four logical partitions. The existing conditional vendor service can install the recovery from the patch if `persist.vendor.recovery_update=true`. R3 does not set this property or force an additional recovery write. The development key does not provide Samsung production trust. [Run 52694249719](https://github.com/TKieen/lineage24-gta8/actions/runs/52694249719) did not test any tablet, wipe data or change bootloader revision.

## Standalone recovery RC1

The separate [manual job](../../.github/workflows/gta8-recovery-dxj5.yml) reads only the verified, raw ZIP in artifact `18213240863` from [the successful r2 run](https://github.com/TKieen/lineage24-gta8/actions/runs/52678766933). [Input verification](recovery_inputs.py) checks the repository, run, commit, status, expiry, size and SHA-256 before selecting the original recovery. It stops on expiry and never schedules a full build.

[The image rule](recovery_only.py) uses Android's pinned mkbootimg and avbtool with the public Android development test fixture already used for r2. It first reproduces the original signed image byte for byte. Then it uses board name `SRPUI28A005`, includes an [Android recovery DTBO](https://source.android.com/docs/core/architecture/bootloader/recovery-images) and signs the resulting recovery with unchanged flags and rollback index. It independently unpacks the result, compares each component and verifies the image hash, signature and key identity before uploading a single raw 64 MiB file. There is no kernel, userspace, boot or ROM rebuild.

[Table provenance](table-origin.json) records the exact public XEV Samsung X205XXS5DXJ5 distribution, AP archive members and five entry digests. The 564,970-byte device-tree table in this directory comes from the public firmware's recovery DTBO section. Its bytes also match the Android DT table within that release's dtbo.img. The original Samsung signatures for both source images were checked against the stock verification chains. The table contains no per-device backup data. No complete Samsung image or user backup was uploaded.

The [RC1 run](https://github.com/TKieen/lineage24-gta8/actions/runs/52691804403) used [5d491eb](https://github.com/TKieen/lineage24-gta8/commit/5d491ebf2d052889cd207e1081ec0d31ee32f9c4). The output digest is `a1b74a944d64f9ba2e6dbe7ec08196066efd129944346ec5d1f7a7b3498940d4`. The r2 OTA still contains its prior recovery with board label `SRPUI28B006`. The initial ramdisk is identical in the two recoveries, so matching its individual files cannot identify RC1.

Matching the board label and DTBO does not confer Samsung approval. RC1 has a development signature, lacks the factory SignerVer02 data and uses a different key from Samsung's recovery chain. The image is untested on hardware. No device operation, bootloader update or installation is included.

## Full r2 OTA

This profile reuses the 28 inputs in [the run 8 package lock](../../config/package-8.json). The [manual workflow](../../.github/workflows/gta8-dxj5.yml) only runs the image and verify jobs. Its inputs expire with the original artifacts. No user system image, modem, bootloader or backup is an input to GitHub Actions.

The [r2 workflow run](https://github.com/TKieen/lineage24-gta8/actions/runs/52678766933) used the original compiled files and ran only [image](https://github.com/TKieen/lineage24-gta8/actions/runs/52678766933/job/163027494862) and [verify](https://github.com/TKieen/lineage24-gta8/actions/runs/52678766933/job/163043045334). Inspect the SHA-256 in both job summaries and the [repository overview](../../README.md). The direct OTA has `DXJ5-B5-r2` in its name. The temporary `gta8-image-try1` transfer is only a CI input.

The manual [split workflow](../../.github/workflows/gta8-split.yml) additionally accepts an optional `dxj5_b5` checkbox for a future full build after the 28 artifacts expire. This path runs the public reference and packaging recipe checks at the planning stage, before the expensive compilation jobs. Image assembly rechecks the rule and inserts the same signing step. A missing, duplicated or changed rule stops the build. Review changes in the generated target files command before updating the expected digest. Never substitute handoffs from other builds. No workflow automatically launches a fresh build on expiry.

## Why change the verification graph?

The Samsung vendor fstab contains a verified mount for socko. The boot ramdisk also names prism and optics. The first image build did not make their hash trees reachable from its root. Its numeric locations for system, product and vendor overlapped the original stock locations 9–11.

The new image rule runs after the standard Android target files exist and before the OTA packaging and whole-file signing command. It checks the original input layout, Android image signatures and public key identities. The root is signed by Android's pinned development key with AVB flags zero. Its contents follow the [Android design for dynamic partitions](https://source.android.com/docs/core/ota/dynamic_partitions/implement#avb-configuration-changes) and use [standard AVB descriptors](https://android.googlesource.com/platform/external/avb/+/refs/heads/main/README.md).

| Partition | Verification |
|---|---|
| boot | Signed child at location 2 with the existing ROM development key |
| system, product, vendor, system_ext | Exact per-image hashtree descriptors covered directly by the signed root |
| prism, optics, socko | Original Samsung keys and locations 9, 10 and 11, respectively. Contents stay on the device |
| recovery | Independent signed recovery on this non-A/B target |

No anti-rollback value is incremented by this build. The location numbers above identify slots in AVB metadata. They do not denote Samsung bootloader revisions.

## Public reference and verification

[dxj5-public-avb.json](dxj5-public-avb.json) contains only three detached, signed AVB metadata records, their provenance and public hashes. The records are from the stock X205XXS5DXJ5 XEV package. Each record is 2,176 bytes and has one hashtree descriptor. The public key in every record is checked against the key declared by the stock top-level metadata. The original firmware ZIP and the user device are never uploaded. A separate local check must verify actual retained partition contents and firmware identity.

The build uses the detached records only to authenticate the OEM key, check partition identity and calculate the metadata digest for this exact firmware. It never places those records as flash payloads in target files. Before uploading, CI checks the full block OTA, signed root, four dynamic hashtrees during image assembly and the expected chain mapping. Both jobs check the OTA certificate, metadata and physical write targets. The installer requires the exact DXJ5 bootloader string before the SM-X205 model check. An unavailable or different bootloader property is a stop condition.

Using the same build inputs retains the original Android fingerprint. Distinguish the r2 ZIP by its full filename and SHA-256. Never use a packaging checkpoint as a ROM. The development key is not a Samsung production credential. Passing static checks cannot guarantee bootloader trust, a working recovery, decryption or successful driver loading.
