# SM-X205 XEV · DXJ5 B5 profile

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
