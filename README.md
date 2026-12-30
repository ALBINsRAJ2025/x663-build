# X663 build

Public GitHub Actions build and validation repository for the Infinix Note 11
(`X663`, MediaTek MT6768 / Helio G88) crDroid Android 13 and TWRP 12.1 work.

Related repositories:

- Device tree: `Transsion-MT6768-Community-Development/android_device_infinix_X663`
- Vendor tree: `Transsion-MT6768-Community-Development/android_vendor_infinix_X663`
- TWRP device tree: `Transsion-MT6768-Community-Development/twrp_device_infinix_X663`

## Workflows

| Workflow | Trigger | Purpose |
|---|---|---|
| `validate-hook.yml` | push, PR, manual | Checks out device tree branch `crdroid-13`, builds the Magisk-compatible boot redirector with clang/lld, verifies it is static and has no contiguous `/system/bin/init` literal, tests `tools/repack_boot_ramdisk.py`, and uploads the compiled `init` artifact. |
| `validate-patches.yml` | push, PR, manual | Checks out TWRP device tree branch `crdroid-13`, fetches the exact TeamWin 12.1 `bootable/recovery`, `system/core` and `system/update_engine` bases, applies `patches/apply.sh` twice (idempotency), and checks the active-slot patch markers. |
| `build-twrp.yml` | manual (`workflow_dispatch`) | Syncs the TWRP 12.1 minimal manifest on `ubuntu-22.04`, adds the X663 TWRP device tree (`crdroid-13`) and vendor tree (`crdroid-13`), applies the tracked patch series, builds `vendorbootimage`, audits the `VNDRBOOT` magic, and uploads `vendor_boot.img` with its SHA-256 as an artifact. |

## Scope and limits

- `build-twrp.yml` builds TWRP `vendor_boot.img` only. It does not flash a handset and does not publish a release.
- A full LineageOS 19.1 build is not run on standard GitHub-hosted runners: the source tree is about 91 GB and needs a larger disk and RAM than the free runner provides. That build still needs a build host or a larger/self-hosted GitHub runner.
- Output artifacts are unverified on hardware until flashed with explicit approval. Do not flash anything automatically from this repository.
