# Device tree for Xiaomi 14T (`degas`)

Device configuration for Xiaomi 14T (`degas`, MediaTek Dimensity 8300-Ultra / MT6897) targeting AxionOS 2.9 (`lineage-23.2`).

## Device specifications

| Feature | Specification |
| --- | --- |
| SoC | MediaTek Dimensity 8300-Ultra (MT6897) |
| GPU | Arm Mali-G615 MC6 |
| Display | 6.67" AMOLED, 1220 x 2712, 60/90/120/144 Hz |
| Battery | 5000 mAh, 67W fast charging |
| Stock base | OS3.0.4.0.WNEMIXM (Android 16) |

## Sync & build

Copy `axion/degas.xml` into `.repo/local_manifests/degas.xml` and sync:

```sh
mkdir -p .repo/local_manifests
cp device/xiaomi/degas/axion/degas.xml .repo/local_manifests/degas.xml
repo sync -c --no-clone-bundle --no-tags
```

Build AxionOS 2.9:

```sh
source build/envsetup.sh
axion degas userdebug
ax -b
```

To extract blobs from a stock `OS3.0.4.0.WNEMIXM` dump:

```sh
device/xiaomi/degas/extract-files.py <dump-dir>
```

## Credits

Derived from the `duchamp` device tree by mt6897-devs and original `degas` bring-up by Mikhail Mlhcnn (Advnirr). See `LICENSE` and `NOTICE`.
