#!/usr/bin/env bash
set -euo pipefail

MODE="${1:---apply}"
TOP="${2:-$PWD}"

usage() {
    echo "Usage: $0 [--apply|--status|--revert] [<pixelos-root>]" >&2
    exit 1
}

case "$MODE" in
    --apply|--status|--revert) ;;
    -h|--help) usage ;;
    *) usage ;;
esac

TOP="$(realpath "$TOP")"
PATCH_ROOT="$(cd "$(dirname "$0")" && pwd)"

PATCHES=(
    "required|external/wpa_supplicant_8|external_wpa_supplicant_8/0001-nl80211-do-not-advertise-WPA_VERSION_3-for-SAE-on-MTK-gen4m.patch"
    "required|hardware/mediatek|hardware_mediatek/0001-degas-use-device-wifi-config-and-vendor-telephony-jars.patch"
    "required|hardware/xiaomi|hardware_xiaomi/0001-fingerprint-include-functional-in-Session.patch"
    "required|frameworks/opt/telephony|frameworks_opt_telephony/0001-UiccPort-set-isEs10-for-ISD-R-logical-channel-APDUs.patch"
    "required|frameworks/native|frameworks_native/0001-Scheduler-do-not-resync-hw-vsync-on-a-powered-off-display.patch"
    "required|frameworks/native|frameworks_native/0002-SurfaceFlinger-do-not-mode-set-a-powered-off-display.patch"
    "required|frameworks/native|frameworks_native/0003-OutputLayer-force-client-composition-for-non-protected-HDR.patch"
    "required|frameworks/base|frameworks_base/0003-udfps-hold-refresh-rate-while-overlay-shown.patch"
    "required|frameworks/base|frameworks_base/0004-RecentsTransitionHandler-consume-unchanged-home-changes.patch"
    "required|frameworks/base|frameworks_base/0007-StorageStatsService-use-block-device-size-when-rounded-size-undercounts-data.patch"
    "required|frameworks/base|frameworks_base/0008-DngCreator-support-remosaic-RAW-dimensions-and-writeJpeg-preview.patch"
    "required|frameworks/base|frameworks_base/0009-hwui-allow-per-app-SkiaGL-fallback-for-Mali-Vulkan-compat.patch"
    "required|packages/apps/Settings|packages_apps_Settings/0001-settings-subscription-network-selection.patch"
    "optional|frameworks/base|frameworks_base/0010-DozeTriggers-open-the-lock-screen-on-a-tap-while-AOD-is-visible.patch"
    "optional|frameworks/base|frameworks_base/0006-LMOFreeform-framework-service-integration.patch"
    "optional|frameworks/base|frameworks_base/0005-LMOFreeform-guard-virtual-displays-and-fix-session-leaks.patch"
    "optional|packages/apps/LMOFreeform|packages_apps_LMOFreeform/0001-LMOFreeform-release-surface-before-destroy-and-A17-UserExtension.patch"
    "optional|packages/apps/ViPER4AndroidFX|packages_apps_ViPER4AndroidFX/0001-v4a-drop-redundant-shared-libs-for-A17.patch"
    "optional|build/soong|build_soong/0001-check-boot-jars-allow-libremobileos-freeform.patch"
    "optional|vendor/apn|vendor_apn/0001-apn-fix-Indonesian-carrier-defaults.patch"
)

rc=0

for entry in "${PATCHES[@]}"; do
    IFS='|' read -r tier repo rel_patch <<< "$entry"
    repo_dir="$TOP/$repo"
    patch_file="$PATCH_ROOT/$rel_patch"

    if [[ ! -f "$patch_file" ]]; then
        echo "[MISSING]  $rel_patch" >&2
        rc=1
        continue
    fi

    if [[ ! -d "$repo_dir/.git" && ! -f "$repo_dir/.git" ]]; then
        if [[ "$tier" == "optional" ]]; then
            echo "[SKIP]     $repo (repo absent; optional)"
            continue
        fi
        echo "[ERROR]    missing git repo: $repo_dir" >&2
        rc=1
        continue
    fi

    if [[ "$MODE" == "--revert" ]]; then
        if git -C "$repo_dir" apply --reverse --check "$patch_file" 2>/dev/null; then
            git -C "$repo_dir" apply --reverse "$patch_file"
            echo "[REVERTED] $repo <- $rel_patch"
        else
            echo "[CLEAN]    $repo <- $rel_patch"
        fi
        continue
    fi

    if git -C "$repo_dir" apply --reverse --check "$patch_file" 2>/dev/null; then
        echo "[APPLIED]  $repo <- $rel_patch"
        continue
    fi

    if [[ "$MODE" == "--status" ]]; then
        if git -C "$repo_dir" apply --check "$patch_file" 2>/dev/null; then
            echo "[PENDING]  $repo <- $rel_patch"
        else
            tag="CONFLICT"
            [[ "$tier" == "optional" ]] && tag="SKIP-OPT"
            echo "[$tag] $repo <- $rel_patch"
            [[ "$tier" == "required" ]] && rc=1
        fi
        continue
    fi

    if git -C "$repo_dir" apply --check "$patch_file" 2>/dev/null; then
        git -C "$repo_dir" apply "$patch_file"
        echo "[OK]       $repo <- $rel_patch"
    else
        if [[ "$tier" == "optional" ]]; then
            echo "[SKIP-OPT] $repo <- $rel_patch (already upstream or ROM diverged)"
        else
            echo "[CONFLICT] $repo <- $rel_patch (needs rebase for this ROM)" >&2
            rc=1
        fi
    fi
done

exit "$rc"
