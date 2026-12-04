# Patches

```sh
bash device/xiaomi/degas/patches/apply-patches.sh --apply "$ANDROID_BUILD_TOP"
bash device/xiaomi/degas/patches/apply-patches.sh --status "$ANDROID_BUILD_TOP"
bash device/xiaomi/degas/patches/apply-patches.sh --revert "$ANDROID_BUILD_TOP"
```

| Patch | Target |
| --- | --- |
| `external_wpa_supplicant_8/0001-nl80211-do-not-advertise-WPA_VERSION_3-for-SAE-on-MTK-gen4m.patch` | `external/wpa_supplicant_8` |
| `frameworks_base/0001-udfps-session-refresh-rate.patch` | `frameworks/base` |
| `frameworks_base/0004-RecentsTransitionHandler-consume-unchanged-home-changes.patch` | `frameworks/base` |
| `frameworks_base/0005-udfps-idle-aod-refresh-rate.patch` | `frameworks/base` |
| `frameworks_native/0001-Scheduler-do-not-resync-hw-vsync-on-a-powered-off-display.patch` | `frameworks/native` |
| `frameworks_native/0002-SurfaceFlinger-do-not-mode-set-a-powered-off-display.patch` | `frameworks/native` |
| `frameworks_native/0003-OutputLayer-force-client-composition-for-non-protected-HDR.patch` | `frameworks/native` |
| `frameworks_opt_telephony/0001-UiccPort-set-isEs10-for-ISD-R-logical-channel-APDUs.patch` | `frameworks/opt/telephony` |
| `packages_apps_Settings/0001-settings-subscription-network-selection.patch` | `packages/apps/Settings` |
