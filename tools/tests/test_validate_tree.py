#!/usr/bin/env python3
# SPDX-FileCopyrightText: The LineageOS Project
# SPDX-License-Identifier: Apache-2.0

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

TOOLS_DIR = Path(__file__).resolve().parent.parent
VALIDATOR_PATH = TOOLS_DIR / "validate-tree.py"

spec = importlib.util.spec_from_file_location("validate_tree", VALIDATOR_PATH)
assert spec is not None and spec.loader is not None
vt = importlib.util.module_from_spec(spec)
spec.loader.exec_module(vt)


def write_file(root: Path, rel: str, content: str | bytes) -> Path:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(content, bytes):
        path.write_bytes(content)
    else:
        path.write_text(content, encoding="utf-8")
    return path


def build_clean_tree(root: Path, profile: str = "axion-2.9") -> Path:
    is_a16 = profile in vt.A16_PROFILES
    is_axion = profile == "axion-2.9"
    sepolicy_branch = "lineage-23.2" if is_a16 else ("cnb" if profile == "evox-a17" else "lineage-24.0")
    spl = "2026-02-01" if is_a16 else "2026-08-01"

    if profile == "halcyon-17":
        prod_name = "halcyon_degas.mk"
        prod_content = (
            "WITH_GMS := true\n"
            "TARGET_PROVIDES_FACE_UNLOCK_HAL := false\n"
            "$(call inherit-product, $(LOCAL_PATH)/device.mk)\n"
            "$(call inherit-product, vendor/halcyon/config/common.mk)\n"
            "PRODUCT_NAME := halcyon_degas\n"
            "PRODUCT_DEVICE := degas\n"
        )
    elif profile == "pixelos-17":
        prod_name = "custom_degas.mk"
        prod_content = (
            "WITH_GMS := true\n"
            "TARGET_PROVIDES_FACE_UNLOCK_HAL := false\n"
            "$(call inherit-product, $(LOCAL_PATH)/device.mk)\n"
            "$(call inherit-product, vendor/custom/config/common_full_phone.mk)\n"
            "PRODUCT_NAME := custom_degas\n"
            "PRODUCT_DEVICE := degas\n"
        )
    elif profile == "evox-a17":
        prod_name = "lineage_degas.mk"
        prod_content = (
            "WITH_GMS := true\n"
            "TARGET_PROVIDES_FACE_UNLOCK_HAL := true\n"
            "EVO_BUILD_TYPE := Official\n"
            "$(call inherit-product, $(LOCAL_PATH)/device.mk)\n"
            "$(call inherit-product, vendor/lineage/config/common_full_phone.mk)\n"
            "PRODUCT_NAME := lineage_degas\n"
            "PRODUCT_DEVICE := degas\n"
        )
    elif profile == "axion-2.9":
        prod_name = "lineage_degas.mk"
        prod_content = (
            "$(call inherit-product, device/xiaomi/degas/device.mk)\n"
            "TARGET_SHIPS_AXION_KERNEL_MODULES := false\n"
            "TARGET_PROVIDES_FACE_UNLOCK_HAL := false\n"
            "AXION_MAINTAINER := saiquer\n"
            "AXION_PROCESSOR := MediaTek_Dimensity_8300-Ultra\n"
            "$(call inherit-product, vendor/lineage/config/common_full_phone.mk)\n"
            "PRODUCT_NAME := lineage_degas\n"
            "PRODUCT_DEVICE := degas\n"
            "PRODUCT_BUILD_PROP_OVERRIDES += \\\n"
            "    BuildDesc=\"missi-user 16 BP2A.250605.031.A3 OS3.0.4.0.WNEMIXM release-keys\"\n"
        )
    elif profile == "lineage-23.2":
        prod_name = "lineage_degas.mk"
        prod_content = (
            "$(call inherit-product, device/xiaomi/degas/device.mk)\n"
            "TARGET_PROVIDES_FACE_UNLOCK_HAL := true\n"
            "$(call inherit-product, vendor/lineage/config/common_full_phone.mk)\n"
            "PRODUCT_NAME := lineage_degas\n"
            "PRODUCT_DEVICE := degas\n"
            "PRODUCT_BUILD_PROP_OVERRIDES += \\\n"
            "    BuildDesc=\"missi-user 16 BP2A.250605.031.A3 OS3.0.4.0.WNEMIXM release-keys\"\n"
        )
    else:
        prod_name = "lineage_degas.mk"
        prod_content = (
            "$(call inherit-product, device/xiaomi/degas/device.mk)\n"
            "TARGET_PROVIDES_FACE_UNLOCK_HAL := true\n"
            "$(call inherit-product, vendor/lineage/config/common_full_phone.mk)\n"
            "PRODUCT_NAME := lineage_degas\n"
            "PRODUCT_DEVICE := degas\n"
        )

    write_file(root, prod_name, prod_content)
    write_file(root, "AndroidProducts.mk", f"PRODUCT_MAKEFILES := $(LOCAL_DIR)/{prod_name}\n")

    write_file(
        root,
        "BoardConfig.mk",
        f"""DEVICE_PATH := device/xiaomi/degas
TARGET_ARCH := arm64
TARGET_ARCH_VARIANT := armv9-a
TARGET_CPU_VARIANT := generic

DEVICE_FRAMEWORK_COMPATIBILITY_MATRIX_FILE += \\
    $(DEVICE_PATH)/configs/vintf/degas_framework_compatibility_matrix.xml
DEVICE_MATRIX_FILE := $(DEVICE_PATH)/compatibility_matrix.xml
DEVICE_MANIFEST_FILE += $(DEVICE_PATH)/manifest.xml
ODM_MANIFEST_FILES += $(DEVICE_PATH)/configs/vintf/touchfeature.xml

BOARD_DO_NOT_STRIP_VENDOR_MODULES := true
BOARD_DO_NOT_STRIP_VENDOR_RAMDISK_MODULES := true

AB_OTA_PARTITIONS += \\
    boot \\
    init_boot \\
    system \\
    vendor \\
    vendor_boot

BOOT_SECURITY_PATCH := {spl}
INIT_BOOT_SECURITY_PATCH := $(BOOT_SECURITY_PATCH)
VENDOR_SECURITY_PATCH := $(BOOT_SECURITY_PATCH)
ENABLE_VENDOR_RIL_SERVICE := true

BOARD_VENDOR_SEPOLICY_DIRS += $(DEVICE_PATH)/sepolicy/vendor
SYSTEM_EXT_PRIVATE_SEPOLICY_DIRS += $(DEVICE_PATH)/sepolicy/private
""",
    )

    write_file(
        root,
        "device.mk",
        """PRODUCT_PACKAGES += \\
    android.hardware.audio.service.degas \\
    checkpoint_gc \\
    e2fsck.vendor_ramdisk \\
    fsck.f2fs.vendor_ramdisk \\
    XiaomiParts

include $(LOCAL_PATH)/vendor_logtag.mk
""",
    )

    write_file(
        root,
        "vendor_logtag.mk",
        """ifeq (eng,$(TARGET_BUILD_VARIANT))
VENDOR_LOG_LEVEL=I
else
VENDOR_LOG_LEVEL=S
endif

PRODUCT_VENDOR_PROPERTIES += \\
    persist.log.tag.RIL-Fusion=$(VENDOR_LOG_LEVEL) \\
    persist.log.tag.hwcomposer=$(VENDOR_LOG_LEVEL)
""",
    )

    write_file(
        root,
        "extract-files.py",
        """#!/usr/bin/env python3
def main():
    add_firmware_proprietary_file = False
    return add_firmware_proprietary_file
""",
    )
    write_file(
        root,
        "proprietary-firmware.txt",
        "# Safe firmware list\napusys.img;AB|6a1b201069081b6204b4ec5a2e6144b9514aaadf\n",
    )
    write_file(root, "proprietary-files.txt", "vendor/lib64/libfoo.so\n")

    deps_file = "evolution.dependencies" if profile == "evox-a17" else "lineage.dependencies"
    write_file(
        root,
        deps_file,
        json.dumps(
            [
                {
                    "repository": "android_device_mediatek_sepolicy_vndr",
                    "branch": sepolicy_branch,
                    "target_path": "device/mediatek/sepolicy_vndr",
                }
            ],
            indent=2,
        ),
    )
    manifest_rel = "axion/degas.xml" if is_axion else "degas.xml"
    write_file(
        root,
        manifest_rel,
        f"""<?xml version="1.0" encoding="UTF-8"?>
<manifest>
    <project path="device/mediatek/sepolicy_vndr" name="LineageOS/android_device_mediatek_sepolicy_vndr" remote="github" revision="{sepolicy_branch}" />
</manifest>
""",
    )

    write_file(
        root,
        "vendor.prop",
        """debug.renderengine.backend=skiavk
ro.surface_flinger.set_idle_timer_ms=1100
ro.lmk.psi_complete_stall_ms=150
ro.lmk.swap_util_max=90
ro.vendor.mtk_log_hide_gps=1
""",
    )

    write_file(
        root,
        "manifest.xml",
        """<manifest version="7.0" type="device" target-level="8">
    <hal format="aidl">
        <name>android.hardware.soundtrigger3</name>
        <version>1</version>
        <fqname>ISoundTriggerHw/default</fqname>
    </hal>
    <hal format="aidl">
        <name>vendor.mediatek.hardware.pq_aidl</name>
        <version>7</version>
        <fqname>IPictureQuality_AIDL/default</fqname>
    </hal>
</manifest>
""",
    )
    write_file(
        root,
        "configs/vintf/degas_framework_compatibility_matrix.xml",
        """<compatibility-matrix version="1.0" type="framework">
    <hal format="aidl" optional="true">
        <name>vendor.xiaomi.hw.touchfeature</name>
        <version>1</version>
        <interface>
            <name>ITouchFeature</name>
            <instance>default</instance>
        </interface>
    </hal>
</compatibility-matrix>
""",
    )
    write_file(
        root,
        "compatibility_matrix.xml",
        """<compatibility-matrix version="7.0" type="device">
    <hal format="hidl" optional="false">
        <name>android.hidl.memory</name>
        <version>1.0</version>
    </hal>
</compatibility-matrix>
""",
    )
    write_file(
        root,
        "configs/vintf/touchfeature.xml",
        """<manifest version="1.0" type="device">
    <hal format="aidl">
        <name>vendor.xiaomi.hw.touchfeature</name>
        <version>1</version>
        <fqname>ITouchFeature/default</fqname>
    </hal>
</manifest>
""",
    )
    write_file(root, "interfaces/displayfeature_aidl/vendor/xiaomi/hardware/displayfeature_aidl/IDisplayFeature.aidl", "interface IDisplayFeature {}\n")
    write_file(
        root,
        "interfaces/displayfeature_aidl/Android.bp",
        """aidl_interface {
    name: "vendor.xiaomi.hardware.displayfeature_aidl",
    srcs: ["vendor/xiaomi/hardware/displayfeature_aidl/*.aidl"],
    stability: "vintf",
    frozen: true,
}
""",
    )

    write_file(root, "audio/service.cpp", "int main() { return 0; }\n")
    write_file(root, "audio/android.hardware.audio.service.degas.rc", "service vendor.audio-hal /vendor/bin/hw/android.hardware.audio.service.degas\n")
    write_file(
        root,
        "audio/Android.bp",
        """cc_binary {
    name: "android.hardware.audio.service.degas",
    overrides: ["android.hardware.audio.service.mediatek"],
    init_rc: ["android.hardware.audio.service.degas.rc"],
    srcs: ["service.cpp"],
    shared_libs: [
        "android.hardware.soundtrigger3-V1-ndk",
    ],
}
""",
    )

    write_file(
        root,
        "configs/media/media_codecs_c2.xml",
        """<?xml version="1.0" encoding="utf-8"?>
<MediaCodecs>
    <Decoders>
        <MediaCodec name="c2.mtk.hevc.decoder" type="video/hevc">
            <Alias name="OMX.MTK.VIDEO.DECODER.HEVC" />
            <Feature name="can-swap-width-height" value="1" />
        </MediaCodec>
    </Decoders>
    <Encoders>
        <MediaCodec name="c2.mtk.hevc.encoder" type="video/hevc">
            <Alias name="OMX.MTK.VIDEO.ENCODER.HEVC" />
            <Feature name="can-swap-width-height" value="1" />
        </MediaCodec>
    </Encoders>
</MediaCodecs>
""",
    )
    write_file(root, "configs/wifi/wpa_supplicant.conf", "update_config=1\nsae_pwe=2\n")
    write_file(root, "configs/nfc/libnfc-nxp.conf", "DEFAULT_ROUTE=0x00\n")

    write_file(
        root,
        "configs/thermal_info_config.json",
        json.dumps(
            {
                "Sensors": [
                    {
                        "Name": "CPU",
                        "Type": "CPU",
                        "ZoneName": "soc_max",
                        "HotThreshold": ["NaN", "NaN", "NaN", 85.0, 90.0, 100.0, 117.0],
                    },
                    {
                        "Name": "mtktsAP",
                        "Type": "SKIN",
                        "HotThreshold": ["NaN", "NaN", "NaN", 43.0, 46.0, 50.0, 55.0],
                        "HotHysteresis": [0.0, 0.0, 0.0, 2.0, 2.0, 2.0, 2.0],
                        "SendCallback": True,
                        "BindedCdevInfo": [{"CdevRequest": "lcd-backlight", "LimitInfo": [0, 0, 0, 1, 2, 3, 4]}],
                    },
                ],
                "CoolingDevices": [
                    {"Name": "lcd-backlight", "Type": "DISPLAY"},
                    {"Name": "flashlight_cooler", "Type": "FLASHLIGHT"},
                ],
            },
            indent=2,
        ),
    )
    write_file(root, "configs/thermald-devices.conf", "[\nname:battery\ncooling_name:battery\n]\n")
    write_file(
        root,
        "configs/powerhint.json",
        json.dumps(
            {
                "Nodes": [
                    {"Name": "CPULittleClusterMinFreq", "Path": "/sys/cpu0/min", "Values": ["2200000", "2000000", "480000"]},
                    {"Name": "CPUMidClusterMinFreq", "Path": "/sys/cpu4/min", "Values": ["3200000", "2850000", "400000"]},
                    {"Name": "UclampTAMin", "Path": "/dev/cpuctl/top-app/cpu.uclamp.min", "Values": ["100", "40", "0"]},
                    {"Name": "GpuPwrLevel", "Path": "/sys/kernel/ged/hal/custom_boost_gpu_freq", "Values": ["0", "38", "64"]},
                    {"Name": "GpuDvfsTimerMargin", "Path": "/sys/kernel/ged/hal/timer_base_dvfs_margin", "Values": ["18743356", "50", "798"]},
                    {"Name": "GpuDvfsLoadingStep", "Path": "/sys/kernel/ged/hal/loading_base_dvfs_step", "Values": ["15", "771", "4"]},
                    {"Name": "PMQoSCpuDmaLatency", "Path": "/dev/cpu_dma_latency", "Values": ["51", "100"], "HoldFd": True},
                ],
                "Actions": [
                    {"PowerHint": "EXPENSIVE_RENDERING", "Node": "CPULittleClusterMinFreq", "Duration": 0, "Value": "2000000"},
                    {"PowerHint": "EXPENSIVE_RENDERING", "Node": "CPUMidClusterMinFreq", "Duration": 0, "Value": "2850000"},
                    {"PowerHint": "EXPENSIVE_RENDERING", "Node": "UclampTAMin", "Duration": 0, "Value": "100"},
                    {"PowerHint": "EXPENSIVE_RENDERING", "Node": "GpuPwrLevel", "Duration": 0, "Value": "38"},
                    {"PowerHint": "EXPENSIVE_RENDERING", "Node": "GpuDvfsTimerMargin", "Duration": 0, "Value": "50"},
                    {"PowerHint": "EXPENSIVE_RENDERING", "Node": "GpuDvfsLoadingStep", "Duration": 0, "Value": "15"},
                    {"PowerHint": "INTERACTION", "Node": "PMQoSCpuDmaLatency", "Duration": 0, "Value": "51"},
                ],
            },
            indent=2,
        ),
    )

    write_file(
        root,
        "configs/displayconfig/display_id_4627039422300187648.xml",
        """<?xml version="1.0" encoding="utf-8"?>
<displayConfiguration>
    <screenBrightnessMap>
        <point><value>0.001</value><nits>2.0</nits></point>
        <point><value>1.0</value><nits>4500.0</nits></point>
    </screenBrightnessMap>
    <highBrightnessMode enabled="true">
        <transitionPoint>0.499938</transitionPoint>
    </highBrightnessMode>
</displayConfiguration>
""",
    )
    write_file(
        root,
        "overlay/DegasFrameworksOverlay/res/values/config.xml",
        """<?xml version="1.0" encoding="utf-8"?>
<resources>
    <integer name="config_brightness_ramp_rate_fast">106</integer>
    <integer name="config_brightness_ramp_rate_slow">61</integer>
    <fraction name="config_autoBrightnessAdjustmentMaxGamma">300%</fraction>
    <integer-array name="config_autoBrightnessLevels">
        <item>10</item>
        <item>100</item>
    </integer-array>
    <array name="config_autoBrightnessDisplayValuesNits">
        <item>5.0</item>
        <item>100.0</item>
        <item>1600.0</item>
    </array>
</resources>
""",
    )
    write_file(
        root,
        "overlay/DegasFrameworksOverlay/res/xml/power_profile.xml",
        """<?xml version="1.0" encoding="utf-8"?>
<device name="Android">
    <item name="cpu.active">20.20</item>
    <item name="cpu.cluster_power.cluster0">2.11</item>
    <item name="cpu.cluster_power.cluster1">2.22</item>
    <item name="cpu.cluster_power.cluster2">2.80</item>
</device>
""",
    )

    write_file(
        root,
        "sepolicy/vendor/genfs_contexts",
        "genfscon sysfs /devices/virtual/thermal/thermal_message u:object_r:sysfs_therm:s0\n",
    )
    write_file(
        root,
        "sepolicy/vendor/hal_health_default.te",
        "allow hal_health_default sysfs_batteryinfo:file rw_file_perms;\n",
    )
    write_file(
        root,
        "sepolicy/private/seapp_contexts",
        "user=_app seinfo=platform name=com.xiaomi.settings domain=devicesettings_app type=app_data_file levelFrom=none\n",
    )

    write_file(
        root,
        "parts/Android.bp",
        """android_app {
    name: "XiaomiParts",
    srcs: ["src/**/*.kt"],
    privileged: true,
    static_libs: ["androidx.core_core"],
}
""",
    )
    write_file(
        root,
        "parts/AndroidManifest.xml",
        """<?xml version="1.0" encoding="utf-8"?>
<manifest xmlns:android="http://schemas.android.com/apk/res/android"
    package="com.xiaomi.settings">
    <uses-permission android:name="android.permission.MANAGE_ACTIVITY_TASKS" />
    <uses-permission android:name="android.permission.WRITE_SECURE_SETTINGS" />
    <application android:label="@string/app_name">
        <receiver android:name=".BootCompletedReceiver" android:exported="false" />
    </application>
</manifest>
""",
    )
    write_file(
        root,
        "configs/permissions/privapp-permissions-com.xiaomi.settings.xml",
        """<?xml version="1.0" encoding="utf-8"?>
<permissions>
    <privapp-permissions package="com.xiaomi.settings">
        <permission name="android.permission.MANAGE_ACTIVITY_TASKS"/>
        <permission name="android.permission.WRITE_SECURE_SETTINGS"/>
    </privapp-permissions>
</permissions>
""",
    )
    write_file(
        root,
        "parts/res/values/strings.xml",
        """<?xml version="1.0" encoding="utf-8"?>
<resources>
    <string name="app_name">XiaomiParts</string>
    <string name="thermal_title">Thermal</string>
    <string-array name="thermal_entries"><item>Default</item></string-array>
    <string-array name="thermal_values"><item>6</item></string-array>
</resources>
""",
    )
    write_file(
        root,
        "parts/res/xml/xiaomi_settings.xml",
        """<?xml version="1.0" encoding="utf-8"?>
<PreferenceScreen xmlns:android="http://schemas.android.com/apk/res/android">
    <ListPreference
        android:key="thermal_profile"
        android:title="@string/thermal_title"
        android:entries="@array/thermal_entries"
        android:entryValues="@array/thermal_values"
        android:defaultValue="6" />
</PreferenceScreen>
""",
    )
    write_file(
        root,
        "parts/src/com/xiaomi/settings/BootCompletedReceiver.kt",
        "package com.xiaomi.settings\nclass BootCompletedReceiver { fun ok() { val x = R.string.app_name } }\n",
    )

    write_file(
        root,
        "init/fstab.mt6897",
        """/dev/block/by-name/userdata /data f2fs noatime,gc_merge,noflush_merge wait,check,formattable
/dev/block/by-name/persist /mnt/vendor/persist ext4 noatime wait,check
/dev/block/by-name/nvcfg /mnt/vendor/nvcfg ext4 noatime wait,check
/dev/block/by-name/nvdata /mnt/vendor/nvdata ext4 noatime wait,check
/dev/block/by-name/protect1 /mnt/vendor/protect_f ext4 noatime wait,check
/dev/block/by-name/protect2 /mnt/vendor/protect_s ext4 noatime wait,check
/dev/block/by-name/md_sec /mnt/vendor/md_sec ext4 noatime wait,check
""",
    )
    write_file(root, "init/fstab.enableswap", "/dev/block/zram0 none swap pri=32758 zramsize=50%\n")
    write_file(root, "init/ueventd.mt6897.rc", "/dev/cpu_dma_latency 0660 root system\n")
    write_file(
        root,
        "init/init.project.rc",
        """on property:sys.boot_completed=1
    write /sys/class/thermal/thermal_message/sconfig 6

service vendor.hwcomposer-3-2 /vendor/bin/hw/android.hardware.graphics.composer@3.2-service
    override
    class hal animation
    task_profiles ProcessCapacityHigh HighPerformance
""",
    )

    if not is_a16:
        write_file(root, "compat/audiotrack/AudioTrackCompat.cpp", "extern \"C\" void degas_at_compat() {}\n")
        write_file(
            root,
            "compat/audiotrack/Android.bp",
            'cc_library_shared {\n    name: "libaudiotrack_compat",\n    srcs: ["AudioTrackCompat.cpp"],\n}\n',
        )

    write_file(
        root,
        "patches/frameworks_native/0001-vsync.patch",
        "--- a/foo.cpp\n+++ b/foo.cpp\n@@ -1 +1 @@\n-a\n+b\n",
    )
    write_file(
        root,
        "patches/README.md",
        "# Patches\n\n- `frameworks_native/0001-vsync.patch`\n",
    )
    write_file(
        root,
        "patches/apply-patches.sh",
        '#!/usr/bin/env bash\nset -euo pipefail\nPATCHES=("required|frameworks/native|frameworks_native/0001-vsync.patch")\necho "${PATCHES[0]}"\n',
    )

    return root


class ValidateTreeTest(unittest.TestCase):
    def _run(
        self,
        root: Path,
        *,
        profile: str = "auto",
        strict: bool = True,
        official: bool = True,
    ) -> vt.TreeValidator:
        v = vt.TreeValidator(root, profile=profile, strict=strict, official=official)
        v.run_all()
        return v

    def _error_messages(self, v: vt.TreeValidator, stage: str | None = None) -> list[str]:
        return [e["message"] for e in v.errors if stage is None or e["stage"] == stage]

    def test_all_six_profiles_clean_pass_strict_official(self) -> None:
        for profile in vt.PROFILES:
            with self.subTest(profile=profile):
                with tempfile.TemporaryDirectory() as td:
                    root = build_clean_tree(Path(td), profile=profile)
                    v = self._run(root, profile="auto", strict=True, official=True)
                    self.assertEqual(v.profile, profile, f"Auto-detect mismatch for {profile}")
                    self.assertEqual(v.errors, [], f"Unexpected errors on clean {profile}: {v.errors}")
                    self.assertEqual(v.warnings, [], f"Unexpected warnings on clean {profile}: {v.warnings}")

    def test_cli_json_strict_and_github_annotations(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = build_clean_tree(Path(td), profile="axion-2.9")
            proc = subprocess.run(
                [sys.executable, str(VALIDATOR_PATH), "--root", str(root), "--strict", "--official", "--json"],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            payload: dict[str, Any] = json.loads(proc.stdout)
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["profile"], "axion-2.9")
            self.assertEqual(payload["summary"]["stages_run"], 12)
            self.assertEqual(payload["summary"]["errors"], 0)
            self.assertEqual(payload["summary"]["warnings"], 0)

            bc = root / "BoardConfig.mk"
            bc.write_text(bc.read_text() + "\nBUILD_BROKEN_DUP_RULES := true\n", encoding="utf-8")

            p_norm = subprocess.run(
                [sys.executable, str(VALIDATOR_PATH), "--root", str(root), "--json"],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(p_norm.returncode, 0)
            self.assertGreater(json.loads(p_norm.stdout)["summary"]["warnings"], 0)

            p_strict = subprocess.run(
                [sys.executable, str(VALIDATOR_PATH), "--root", str(root), "--strict", "--github-annotations"],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(p_strict.returncode, 1)
            self.assertIn("::error file=BoardConfig.mk", p_strict.stdout)

    def test_stage01_syntax_xml_json_py_sh_and_bp_list_refs(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = build_clean_tree(Path(td), profile="lineage-24.0")
            write_file(root, "overlay/DegasFrameworksOverlay/res/values/config.xml", "<!-- --bad -->\n<resources/>\n")
            write_file(root, "configs/extra.json", '{"a": 1, "a": 2}\n')
            write_file(root, "tools/broken.py", "def bad(:\n    pass\n")
            write_file(root, "tools/broken.sh", "#!/usr/bin/env bash\nif true; then\n")
            write_file(
                root,
                "audio/Android.bp",
                'cc_binary {\n    name: "android.hardware.audio.service.degas",\n'
                '    overrides: ["android.hardware.audio.service.mediatek"],\n'
                '    init_rc: ["nonexistent.rc"],\n'
                '    vintf_fragments: ["missing_vintf.xml"],\n'
                '    srcs: ["missing.cpp"],\n'
                '    shared_libs: ["android.hardware.soundtrigger3-V1-ndk",\n}\n',
            )
            v = self._run(root, profile="lineage-24.0")
            msgs = "\n".join(self._error_messages(v, "stage01_syntax"))
            self.assertIn("XML parse error", msgs)
            self.assertIn("Duplicate JSON key", msgs)
            self.assertIn("Python syntax error", msgs)
            self.assertIn("Shell syntax error", msgs)
            self.assertIn("Missing init_rc path 'nonexistent.rc'", msgs)
            self.assertIn("Missing vintf_fragments path 'missing_vintf.xml'", msgs)
            self.assertIn("Missing srcs path 'missing.cpp'", msgs)
            self.assertIn("Unbalanced delimiter", msgs)

    def test_stage02_ota_and_firmware_brick_guard(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = build_clean_tree(Path(td), profile="lineage-24.0")
            write_file(root, "extract-files.py", "add_firmware_proprietary_file = True\n")
            write_file(
                root,
                "proprietary-firmware.txt",
                "preloader_raw.img;AB|abc\npreloader.img|def\nlk.img;AB|123\nlogo.img|456\n",
            )
            bc = root / "BoardConfig.mk"
            bc.write_text(
                bc.read_text()
                .replace("BOARD_DO_NOT_STRIP_VENDOR_MODULES := true", "")
                .replace("BOARD_DO_NOT_STRIP_VENDOR_RAMDISK_MODULES := true", "")
                + "\nAB_OTA_PARTITIONS += lk dtbo\n",
                encoding="utf-8",
            )
            write_file(root, "device.mk", "PRODUCT_PACKAGES += android.hardware.audio.service.degas\n")
            write_file(
                root,
                "init/fstab.mt6897",
                "/dev/block/by-name/persist /mnt/vendor/persist ext4 noatime wait,check,formattable\n"
                "/dev/block/by-name/nvdata /mnt/vendor/nvdata ext4 noatime wait,formattable\n",
            )
            v = self._run(root, profile="lineage-24.0")
            msgs = "\n".join(self._error_messages(v, "stage02_ota_firmware"))
            self.assertIn("add_firmware_proprietary_file=True", msgs)
            self.assertIn("preloader_raw.img", msgs)
            self.assertIn("lk.img", msgs)
            self.assertIn("logo.img", msgs)
            self.assertIn("Forbidden firmware partitions in AB_OTA_PARTITIONS", msgs)
            self.assertIn("BOARD_DO_NOT_STRIP_VENDOR_MODULES", msgs)
            self.assertIn("BOARD_DO_NOT_STRIP_VENDOR_RAMDISK_MODULES", msgs)
            self.assertIn("checkpoint_gc", msgs)
            self.assertIn("e2fsck.vendor_ramdisk", msgs)
            self.assertIn("fsck.f2fs.vendor_ramdisk", msgs)
            self.assertIn("must NOT set 'formattable'", msgs)

    def test_stage03_board_device_scoping_and_ordering(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = build_clean_tree(Path(td), profile="axion-2.9")
            write_file(
                root,
                "BoardConfig.mk",
                """TARGET_CPU_VARIANT := cortex-a55
BOARD_SEPOLICY_DIRS += device/xiaomi/degas/sepolicy/vendor
PRODUCT_FS_COMPRESSION := 1
WIFI_HIDL_UNIFIED_SUPPLICANT_SERVICE_RC_ENTRY := true
WPA_SUPPLICANT_VERSION := VER_0_8_X
WIFI_FEATURE_SUPPLICANT_11AX := true
BUILD_BROKEN_ELF_PREBUILT_PRODUCT_COPY_FILES := true
""",
            )
            write_file(
                root,
                "device.mk",
                """VENDOR_SECURITY_PATCH := 2026-02-01
ENABLE_VENDOR_RIL_SERVICE := true
""",
            )
            write_file(
                root,
                "lineage_degas.mk",
                """TARGET_DISABLE_EPPE := true
$(call inherit-product, vendor/lineage/config/common_full_phone.mk)
AXION_MAINTAINER := Maintained_by_@saiquer
TARGET_PROVIDES_FACE_UNLOCK_HAL := false
""",
            )
            v = self._run(root, profile="axion-2.9", strict=True, official=True)
            msgs = "\n".join(self._error_messages(v, "stage03_board_device"))
            self.assertIn("TARGET_CPU_VARIANT must be 'generic'", msgs)
            self.assertIn("Deprecated BOARD_SEPOLICY_DIRS", msgs)
            self.assertIn("PRODUCT_FS_COMPRESSION", msgs)
            self.assertIn("WIFI_HIDL_UNIFIED_SUPPLICANT_SERVICE_RC_ENTRY", msgs)
            self.assertIn("belongs in BoardConfig.mk", msgs)
            self.assertIn("BUILD_BROKEN_ELF_PREBUILT_PRODUCT_COPY_FILES", msgs)
            self.assertIn("TARGET_DISABLE_EPPE", msgs)
            self.assertIn("must be set BEFORE common_full_phone.mk", msgs)
            self.assertIn("clean official handle", msgs)

        for prof, mk_file in (("evox-a17", "lineage_degas.mk"), ("halcyon-17", "halcyon_degas.mk")):
            with tempfile.TemporaryDirectory() as td:
                root = build_clean_tree(Path(td), profile=prof)
                write_file(
                    root,
                    mk_file,
                    "$(call inherit-product, $(LOCAL_PATH)/device.mk)\n"
                    "WITH_GMS := true\n"
                    "TARGET_PROVIDES_FACE_UNLOCK_HAL := false\n",
                )
                v = self._run(root, profile=prof)
                msgs = "\n".join(self._error_messages(v, "stage03_board_device"))
                self.assertIn("WITH_GMS := true", msgs)
                self.assertIn("BEFORE inherit-product device.mk", msgs)

    def test_stage04_binary_purity_and_private_leaks(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = build_clean_tree(Path(td), profile="lineage-24.0")
            write_file(root, "compat/libbase-v34/libbase-v34.so", b"\x7fELF\x02\x01\x01\x00")
            write_file(root, "configs/thermal-nolimits.conf", b"\xde\xad\xbe\xef")
            write_file(root, "axion/degas-full.xml", "<manifest/>")
            write_file(
                root,
                "README.md",
                "Clone https://github.com/saintysai/device-tree-xiaomi-degas\n"
                "Old https://github.com/saiquer/repo\n"
                "Addon saintysai/vendor_xiaomi_degas-dolby and saintysai/degas-kernel\n",
            )
            write_file(
                root,
                "lineage.dependencies",
                json.dumps([{"repository": "android_vendor_xiaomi_degas", "remote": "saintysai", "target_path": "vendor/xiaomi/degas"}]),
            )
            v = self._run(root, profile="lineage-24.0", strict=True, official=True)
            msgs = "\n".join(self._error_messages(v, "stage04_binary_private"))
            self.assertIn("Checked-in ELF binary", msgs)
            self.assertIn("thermal-nolimits.conf", msgs)
            self.assertIn("axion/degas-full.xml", msgs)
            self.assertIn("saintysai/device-tree-xiaomi-degas", msgs)
            self.assertIn("saiquer/", msgs)
            self.assertIn("saintysai/vendor_xiaomi_degas-", msgs)
            self.assertIn("saintysai/degas-kernel", msgs)
            self.assertIn("unsupported roomservice remote 'saintysai'", msgs)

    def test_stage05_selinux_policy_guard(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = build_clean_tree(Path(td), profile="lineage-24.0")
            write_file(root, "sepolicy/private/keystore.te", "allow keystore adb_data_file:file read;\nallow keystore shell_data_file:file read;\n")
            write_file(root, "sepolicy/private/audioserver.te", "allow audioserver unlabeled:file { read write };\n")
            write_file(
                root,
                "sepolicy/vendor/bad.te",
                "allow hal_audio_default self:process execmem;\n"
                "allow vendor_mi_thermald self:capability { sys_boot };\n"
                "allow vendor_batterysecret sysfs:file rw_file_perms;\n"
                "binder_call(hal_face_default, cameraserver);\n",
            )
            write_file(root, "sepolicy/vendor/seapp_contexts", "user=system name=com.foo domain=system_app levelFrom=all\n")
            write_file(
                root,
                "sepolicy/private/genfs_contexts",
                "genfscon sysfs /devices/virtual/thermal/thermal_message u:object_r:sysfs_therm:s0\n",
            )
            v = self._run(root, profile="lineage-24.0")
            msgs = "\n".join(self._error_messages(v, "stage05_selinux"))
            self.assertIn("sepolicy/private/keystore.te", str(v.errors))
            self.assertIn("sepolicy/private/audioserver.te", str(v.errors))
            self.assertIn("execmem", msgs)
            self.assertIn("adb_data_file", msgs)
            self.assertIn("shell_data_file", msgs)
            self.assertIn("unlabeled:file", msgs)
            self.assertIn("sys_boot", msgs)
            self.assertIn("sysfs:file", msgs)
            self.assertIn("sepolicy/vendor/", msgs)
            self.assertIn("levelFrom=all", msgs)
            self.assertIn("Duplicate genfscon", msgs)
            self.assertIn("Stray trailing semicolon", msgs)

    def test_stage06_vintf_and_aidl_guard(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = build_clean_tree(Path(td), profile="lineage-24.0")
            write_file(
                root,
                "manifest.xml",
                """<manifest version="7.0" type="device" target-level="8">
    <hal format="aidl">
        <name>android.hardware.soundtrigger3</name>
        <version>3</version>
        <fqname>ISoundTriggerHw/default</fqname>
    </hal>
    <hal format="aidl">
        <name>vendor.mediatek.hardware.pq_aidl</name>
        <version>6</version>
        <fqname>IPictureQuality_AIDL/default</fqname>
    </hal>
    <hal format="aidl">
        <name>vendor.mediatek.hardware.nvram</name>
        <fqname>INvram/default</fqname>
    </hal>
</manifest>
""",
            )
            (root / "compatibility_matrix.xml").unlink()
            (root / "configs/vintf/touchfeature.xml").unlink()
            bc = root / "BoardConfig.mk"
            bc.write_text(
                bc.read_text()
                .replace("DEVICE_FRAMEWORK_COMPATIBILITY_MATRIX_FILE +=", "DEVICE_FRAMEWORK_COMPATIBILITY_MATRIX_FILE :=")
                .replace("DEVICE_MATRIX_FILE := $(DEVICE_PATH)/compatibility_matrix.xml", "")
                .replace("ODM_MANIFEST_FILES += $(DEVICE_PATH)/configs/vintf/touchfeature.xml", ""),
                encoding="utf-8",
            )
            write_file(
                root,
                "interfaces/displayfeature_aidl/Android.bp",
                'aidl_interface {\n    name: "vendor.xiaomi.hardware.displayfeature_aidl",\n    stability: "vintf",\n}\n',
            )
            v = self._run(root, profile="lineage-24.0")
            msgs = "\n".join(self._error_messages(v, "stage06_vintf_aidl"))
            self.assertIn("soundtrigger3 version must be == 1", msgs)
            self.assertIn("pq_aidl version must be >= 7", msgs)
            self.assertIn("Implicit-version AIDL HAL 'vendor.mediatek.hardware.nvram'", msgs)
            self.assertIn("DEVICE_FRAMEWORK_COMPATIBILITY_MATRIX_FILE +=", msgs)
            self.assertIn("DEVICE_MATRIX_FILE", msgs)
            self.assertIn("ODM_MANIFEST_FILES must include touchfeature.xml", msgs)
            self.assertIn("frozen: true", msgs)

    def test_stage07_xiaomiparts_manifest_and_privapp(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = build_clean_tree(Path(td), profile="axion-2.9")
            write_file(
                root,
                "parts/AndroidManifest.xml",
                """<?xml version="1.0" encoding="utf-8"?>
<manifest xmlns:android="http://schemas.android.com/apk/res/android"
    package="com.xiaomi.settings">
    <uses-permission android:name="android.permission.MANAGE_ACTIVITY_TASKS" />
    <uses-permission android:name="android.permission.WRITE_SECURE_SETTINGS" />
    <uses-permission android:name="android.permission.WRITE_SETTINGS" />
    <application android:label="@string/app_name">
        <receiver android:name=".BootCompletedReceiver" android:exported="true" />
    </application>
</manifest>
""",
            )
            write_file(
                root,
                "configs/permissions/privapp-permissions-com.xiaomi.settings.xml",
                '<permissions><privapp-permissions package="com.xiaomi.settings"></privapp-permissions></permissions>\n',
            )
            write_file(
                root,
                "parts/Android.bp",
                'android_app { name: "XiaomiParts", static_libs: ["org.lineageos.settings.resources"], }\n',
            )
            write_file(
                root,
                "parts/src/com/xiaomi/settings/BootCompletedReceiver.kt",
                "package com.xiaomi.settings\nval x = com.android.internal.R.bool.config_searchAllEntrypointsEnabledDefault\n",
            )
            v = self._run(root, profile="axion-2.9")
            msgs = "\n".join(self._error_messages(v, "stage07_xiaomiparts"))
            self.assertIn("MANAGE_ACTIVITY_TASKS", msgs)
            self.assertIn("WRITE_SECURE_SETTINGS", msgs)
            self.assertIn("WRITE_SETTINGS", msgs)
            self.assertIn('android:exported="false"', msgs)
            self.assertIn("org.lineageos.settings.resources", msgs)
            self.assertIn("Circle to Search", msgs)

    def test_stage08_thermal_and_powerhal_guard(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = build_clean_tree(Path(td), profile="lineage-24.0")
            write_file(
                root,
                "configs/thermal_info_config.json",
                json.dumps(
                    {
                        "Sensors": [
                            {"Name": "CPU", "Type": "CPU", "ZoneName": "soc_max", "SendCallback": True, "HotThreshold": ["NaN"] * 7},
                            {"Name": "GPU", "Type": "GPU", "ZoneName": "soc_max", "SendCallback": True, "HotThreshold": ["NaN"] * 7},
                        ],
                        "CoolingDevices": [
                            {"Name": "lcd-backlight", "Type": "BATTERY"},
                            {"Name": "flashlight_cooler", "Type": "BATTERY"},
                        ],
                    }
                ),
            )
            write_file(
                root,
                "configs/thermald-devices.conf",
                "name:tzdriver_current_mode\npath:/sys/class/mi_display/disp-DSI-0/thermal_hbm_disabled\n",
            )
            write_file(
                root,
                "configs/powerhint.json",
                json.dumps(
                    {
                        "Nodes": [
                            {"Name": "GpuPwrLevel", "Path": "/sys/gpu", "Values": ["64", "38", "0"], "DefaultIndex": 0},
                            {"Name": "UclampTAMin", "Path": "/dev/uclamp", "Values": ["0", "40", "100"], "DefaultIndex": 0},
                            {"Name": "GpuDvfsTimerMargin", "Path": "/sys/tm", "Values": ["50", "18743356", "798"]},
                            {"Name": "GpuDvfsLoadingStep", "Path": "/sys/ls", "Values": ["4", "771", "15"], "DefaultIndex": 0},
                            {"Name": "PMQoSCpuDmaLatency", "Path": "/dev/cpu_dma_latency", "Values": ["1000"], "HoldFd": True},
                        ],
                        "Actions": [
                            {"PowerHint": "INTERACTION", "Node": "GpuPwrLevel", "Duration": 0, "Value": "38"},
                            {"PowerHint": "INTERACTION", "Node": "UclampTAMin", "Duration": 0, "Value": "40"},
                            {"PowerHint": "INTERACTION", "Node": "GpuDvfsTimerMargin", "Duration": 0, "Value": "50"},
                            {"PowerHint": "INTERACTION", "Node": "GpuDvfsLoadingStep", "Duration": 0, "Value": "15"},
                            {"PowerHint": "INTERACTION", "Node": "PMQoSCpuDmaLatency", "Duration": 0, "Value": "1000"},
                        ],
                    }
                ),
            )
            write_file(root, "init/ueventd.mt6897.rc", "/dev/mali0 0666 system graphics\n")
            v = self._run(root, profile="lineage-24.0")
            msgs = "\n".join(self._error_messages(v, "stage08_thermal_powerhal"))
            self.assertIn("Aliased sensor 'CPU'", msgs)
            self.assertIn("Duplicate ZoneName 'soc_max'", msgs)
            self.assertIn("lcd-backlight CoolingDevice must be Type='DISPLAY'", msgs)
            self.assertIn("flashlight_cooler CoolingDevice must be Type='FLASHLIGHT'", msgs)
            self.assertIn("tzdriver_current_mode", msgs)
            self.assertIn("thermal_hbm_disabled", msgs)
            self.assertIn("GpuPwrLevel Values must be strictly ascending", msgs)
            self.assertIn("Node UclampTAMin Values must be strictly descending", msgs)
            self.assertIn("GpuDvfsTimerMargin Values must be strictly descending", msgs)
            self.assertIn("GpuDvfsLoadingStep idle default '4' must be the last element", msgs)
            self.assertIn("4 bytes", msgs)
            self.assertIn("/dev/cpu_dma_latency", msgs)

    def test_stage09_display_sf_overlays_and_lmkd(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = build_clean_tree(Path(td), profile="lineage-24.0")
            write_file(
                root,
                "vendor.prop",
                """debug.sf.set_idle_timer_ms=1100
persist.vendor.EnableP3ColorSpace=1
debug.sf.early.sf.duration.144=11500000
ro.lmk.psi_complete_stall_ms=700
ro.lmk.swap_util_max=100
ro.vendor.mtk_log_hide_gps=1
""",
            )
            write_file(root, "product.prop", "debug.renderengine.backend=skiavkthreaded\n")
            (root / "configs/displayconfig/display_id_4627039422300187648.xml").unlink()
            write_file(
                root,
                "overlay/DegasFrameworksOverlay/res/values/config.xml",
                """<resources>
    <integer-array name="config_autoBrightnessLcdBacklightValues">
        <item>36</item><item>4095</item>
    </integer-array>
</resources>
""",
            )
            write_file(
                root,
                "overlay/DegasFrameworksOverlay/res/xml/power_profile.xml",
                """<device name="Android">
    <item name="cpu.active">20.20</item>. <item name="cpu.cluster_power.cluster0">2.11</item>
</device>
""",
            )
            v = self._run(root, profile="lineage-24.0")
            errs = [e for e in v.errors if e["stage"] == "stage09_display_overlays_lmkd"]
            msgs = "\n".join(e["message"] for e in errs)
            re_errs = [e for e in errs if "skiavkthreaded" in e["message"]]
            self.assertEqual(len(re_errs), 1)
            self.assertTrue(re_errs[0]["path"].startswith("product.prop:"))

            self.assertIn("Dead debug.sf.set_idle_timer_ms", msgs)
            self.assertIn("Missing ro.surface_flinger.set_idle_timer_ms", msgs)
            self.assertIn("EnableP3ColorSpace=1", msgs)
            self.assertIn("debug.sf.early.sf.duration.144", msgs)
            self.assertIn("config_autoBrightnessLcdBacklightValues", msgs)
            self.assertIn("Missing HBM display config XML", msgs)
            self.assertIn("cpu.cluster_power.cluster2", msgs)
            self.assertIn("Stray '. ' text typo", msgs)
            self.assertIn("ro.lmk.psi_complete_stall_ms='700'", msgs)
            self.assertIn("ro.lmk.swap_util_max='100'", msgs)

    def test_stage10_media_audio_and_connectivity(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = build_clean_tree(Path(td), profile="lineage-24.0")
            write_file(root, "audio/android.hardware.audio.service.mediatek.rc", "service x /bin/x\n")
            write_file(
                root,
                "configs/media/media_codecs_c2.xml",
                """<MediaCodecs>
    <Decoders>
        <MediaCodec name="c2.android.mp3.decoder" type="audio/mpeg" />
        <MediaCodec name="c2.mtk.hevc.decoder" type="video/hevc">
            <Alias name="OMX.MTK.VIDEO.DECODER.HEVC" />
            <Feature name="can-swap-width-height" />
        </MediaCodec>
        <MediaCodec name="c2.dolby.decoder.hevc" type="video/dolby-vision">
            <Alias name="OMX.MTK.VIDEO.DECODER.HEVC" />
        </MediaCodec>
    </Decoders>
</MediaCodecs>
""",
            )
            write_file(root, "configs/wifi/wpa_supplicant.conf", "update_config=1\nbeacon_prot=1\n")
            write_file(root, "configs/nfc/libnfc-nxp.conf", "DEFAULT_ROUTE=0xC0\n")
            vp = root / "vendor.prop"
            vp.write_text(vp.read_text().replace("ro.vendor.mtk_log_hide_gps=1", "ro.vendor.mtk_log_hide_gps=0"), encoding="utf-8")
            write_file(
                root,
                "vendor_logtag.mk",
                "PRODUCT_VENDOR_PROPERTIES += \\\n    persist.log.tag.RIL-Fusion=S \\\n    persist.log.tag.RIL-Fusion=S\n",
            )
            v = self._run(root, profile="lineage-24.0")
            msgs = "\n".join(self._error_messages(v, "stage10_media_audio_connectivity"))
            self.assertIn("Orphan android.hardware.audio.service.mediatek.rc", msgs)
            self.assertIn("Duplicate SW audio codec 'c2.android.mp3.decoder'", msgs)
            self.assertIn("Duplicate codec Alias 'OMX.MTK.VIDEO.DECODER.HEVC'", msgs)
            self.assertIn("no-op bare can-swap-width-height", msgs)
            self.assertIn("beacon_prot=1", msgs)
            self.assertIn("DEFAULT_ROUTE='0xC0'", msgs)
            self.assertIn("ro.vendor.mtk_log_hide_gps='0'", msgs)
            self.assertIn("Duplicate logtag 'persist.log.tag.RIL-Fusion'", msgs)

    def test_stage11_generation_wall_a16_and_a17(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = build_clean_tree(Path(td), profile="axion-2.9")
            write_file(root, "extract-files.py", "add_firmware_proprietary_file = False\n# libbase-v34 libcodec2_hidl@1.2-v34\n")
            write_file(root, "compat/audiotrack/AudioTrackCompat.cpp", "void f() {}\n")
            write_file(root, "init/fstab.enableswap", "/dev/block/zram0 none swap defaults zramsize=50%,zram_backingdev_size=1G\n")
            write_file(root, "configs/axion/Android.bp", 'prebuilt_etc { name: "ax_km", src: "a.xml", }\n')
            write_file(root, "configs/axion/a.xml", "<x/>\n")
            lmk = root / "lineage_degas.mk"
            lmk.write_text(lmk.read_text().replace("TARGET_PROVIDES_FACE_UNLOCK_HAL := false", "TARGET_PROVIDES_FACE_UNLOCK_HAL := true"), encoding="utf-8")
            v = self._run(root, profile="axion-2.9")
            msgs = "\n".join(self._error_messages(v, "stage11_generation_wall"))
            self.assertIn("libbase-v34", msgs)
            self.assertIn("Codec2 -v34", msgs)
            self.assertIn("AudioTrackCompat", msgs)
            self.assertIn("zram_backingdev_size=1G", msgs)
            self.assertIn("configs/axion/Android.bp", msgs)
            self.assertIn("TARGET_PROVIDES_FACE_UNLOCK_HAL := false", msgs)

        with tempfile.TemporaryDirectory() as td:
            root = build_clean_tree(Path(td), profile="lineage-23.2")
            write_file(root, "axion/degas.xml", "<manifest/>\n")
            lmk = root / "lineage_degas.mk"
            lmk.write_text(lmk.read_text() + "\nAXION_MAINTAINER := saiquer\n", encoding="utf-8")
            v = self._run(root, profile="lineage-23.2")
            msgs = "\n".join(self._error_messages(v, "stage11_generation_wall"))
            self.assertIn("AxionOS directory", msgs)
            self.assertIn("AXION_* flag leaked", msgs)

        with tempfile.TemporaryDirectory() as td:
            root = build_clean_tree(Path(td), profile="pixelos-17")
            cmk = root / "custom_degas.mk"
            cmk.write_text(
                cmk.read_text().replace("TARGET_PROVIDES_FACE_UNLOCK_HAL := false", "TARGET_PROVIDES_FACE_UNLOCK_HAL := true")
                + "\nPRODUCT_BUILD_PROP_OVERRIDES += BuildFingerprint=Xiaomi/degas:16/x/OS3:user/release-keys\n",
                encoding="utf-8",
            )
            (root / "compat/audiotrack/AudioTrackCompat.cpp").unlink()
            write_file(
                root,
                "lineage.dependencies",
                json.dumps([{"repository": "android_device_mediatek_sepolicy_vndr", "branch": "lineage-23.2", "target_path": "device/mediatek/sepolicy_vndr"}]),
            )
            v = self._run(root, profile="pixelos-17")
            msgs = "\n".join(self._error_messages(v, "stage11_generation_wall"))
            self.assertIn("BuildFingerprint=", msgs)
            self.assertIn("TARGET_PROVIDES_FACE_UNLOCK_HAL := false", msgs)
            self.assertIn("AudioTrackCompat.cpp", msgs)
            self.assertIn("A16 sepolicy_vndr", msgs)

    def test_stage12_patch_parity_and_init_hygiene(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = build_clean_tree(Path(td), profile="lineage-24.0")
            write_file(root, "patches/hardware_mediatek/0002-undoc.patch", "--- a/x\n+++ b/x\n")
            write_file(
                root,
                "patches/README.md",
                "# Patches\n- `frameworks_native/0001-vsync.patch`\n- `frameworks_base/9999-deleted.patch`\n",
            )
            write_file(
                root,
                "init/init.project.rc",
                """on boot
    chmod +r /sys/foo
    mkdir /data/vendor/bad 0777 root root
    write /proc/sys/kernel/sched_migration_cost_ns 200000
    write /dev/cpuset/foreground/boost/cpus 0-7
    chmod 0440 /dev/mtk_almk
    chmod 0664 /sys/class/mi_display/disp-DSI-0/thermal_hbm_disabled
    write /sys/class/thermal/thermal_message/sconfig 50
""",
            )
            px = root / "parts/res/xml/xiaomi_settings.xml"
            px.write_text(px.read_text().replace('defaultValue="6"', 'defaultValue="50"'), encoding="utf-8")
            v = self._run(root, profile="lineage-24.0")
            msgs = "\n".join(self._error_messages(v, "stage12_patches_init_hygiene"))
            self.assertIn("Undocumented patch on disk", msgs)
            self.assertIn("Orphan deleted patch referenced", msgs)
            self.assertIn("Unapplied orphan patch", msgs)
            self.assertIn("Invalid chmod mode '+r'", msgs)
            self.assertIn("World-writable mkdir 0777", msgs)
            self.assertIn("sched_migration_cost_ns", msgs)
            self.assertIn("/dev/cpuset/foreground/boost/cpus", msgs)
            self.assertIn("/dev/mtk_almk", msgs)
            self.assertIn("thermal_hbm_disabled", msgs)
            self.assertIn("Missing 'service vendor.hwcomposer-3-2' override", msgs)
            self.assertIn("Thermal sconfig defaults to '50'", msgs)
            self.assertIn("thermal_profile defaultValue='50'", msgs)

    def test_edge_cases_zero_false_positives_and_extra_regressions(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = build_clean_tree(Path(td), profile="lineage-23.2")
            write_file(
                root,
                "sepolicy/vendor/hal_health_ro.te",
                "allow hal_health_default sysfs:file r_file_perms;\n",
            )
            proc = subprocess.run(
                [sys.executable, str(VALIDATOR_PATH), "--strict", "--official"],
                cwd=str(root),
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

            write_file(
                root,
                "rootdir/etc/init.hwc.rc",
                "service vendor.hwcomposer-3-2 /vendor/bin/hw/android.hardware.graphics.composer@3.2-service\n"
                "    override\n"
                "    task_profiles ServiceCapacityLow\n",
            )
            write_file(root, "README.md", "Built with KernelSU at /home/alice/aosp\n")
            v = self._run(root, profile="lineage-23.2", strict=True, official=True)
            all_msgs = "\n".join(self._error_messages(v))
            self.assertIn("ServiceCapacityLow", all_msgs)
            self.assertIn("forbidden root/spoofing reference", all_msgs)
            self.assertIn("host-local path leak", all_msgs)

        for prof, mk_file, bad_val, expected_msg in (
            ("evox-a17", "lineage_degas.mk", "false", "TARGET_PROVIDES_FACE_UNLOCK_HAL := true"),
            ("halcyon-17", "halcyon_degas.mk", "true", "TARGET_PROVIDES_FACE_UNLOCK_HAL := false"),
        ):
            with tempfile.TemporaryDirectory() as td:
                root = build_clean_tree(Path(td), profile=prof)
                p = root / mk_file
                p.write_text(
                    p.read_text().replace(
                        f"TARGET_PROVIDES_FACE_UNLOCK_HAL := {'true' if bad_val == 'false' else 'false'}",
                        f"TARGET_PROVIDES_FACE_UNLOCK_HAL := {bad_val}",
                    ),
                    encoding="utf-8",
                )
                v = self._run(root, profile=prof)
                self.assertIn(expected_msg, "\n".join(self._error_messages(v, "stage11_generation_wall")))

        with tempfile.TemporaryDirectory() as td:
            root = build_clean_tree(Path(td), profile="lineage-24.0")
            old_priv = root / "configs/permissions/privapp-permissions-com.xiaomi.settings.xml"
            write_file(root, "parts/permissions/privapp-permissions-com.xiaomi.settings.xml", old_priv.read_text())
            old_priv.unlink()
            write_file(
                root,
                "configs/media/media_codecs_c2.xml",
                '<MediaCodecs><Include href="media_codecs_c2_mtk.xml" /></MediaCodecs>\n',
            )
            write_file(
                root,
                "configs/media/media_codecs_c2_mtk.xml",
                '<Included><Decoders><MediaCodec name="c2.mtk.avc.decoder" type="video/avc">'
                '<Feature name="can-swap-width-height" value="1" /></MediaCodec></Decoders></Included>\n',
            )
            v = self._run(root, profile="lineage-24.0")
            self.assertEqual(v.errors, [], f"Unexpected errors with parts/permissions + Include media XML: {v.errors}")

            write_file(
                root,
                "configs/media/media_codecs_c2_mtk.xml",
                '<Included><Decoders><MediaCodec name="c2.android.aac.decoder" type="audio/mp4a-latm" />'
                '<MediaCodec name="c2.mtk.avc.decoder" type="video/avc" /></Decoders></Included>\n',
            )
            v2 = self._run(root, profile="lineage-24.0")
            msgs2 = "\n".join(self._error_messages(v2, "stage10_media_audio_connectivity"))
            self.assertIn("c2.android.aac.decoder", msgs2)
            self.assertIn("can-swap-width-height", msgs2)

    def test_powerhint_monotonic_values_and_hex_pm_qos(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = build_clean_tree(Path(td), profile="axion-2.9")
            powerhint_path = root / "configs/powerhint.json"
            base = json.loads(powerhint_path.read_text(encoding="utf-8"))
            base["Nodes"].append(
                {
                    "Name": "Dex2oatThreads",
                    "Path": "vendor.powerhal.dalvik.vm.dex2oat-threads",
                    "Values": ["1", "2", "4", "6", "8"],
                    "Type": "Property",
                }
            )
            base["Nodes"].append(
                {
                    "Name": "CustomDescKnob",
                    "Path": "vendor.powerhal.custom",
                    "Values": ["300", "200", "100"],
                    "Type": "Property",
                }
            )
            for node in base["Nodes"]:
                if node["Name"] == "PMQoSCpuDmaLatency":
                    node["Values"] = ["1a", "33", "64", "ff"]
            for act in base["Actions"]:
                if act.get("Node") == "PMQoSCpuDmaLatency":
                    act["Value"] = "33"
            base["Actions"].append(
                {"PowerHint": "LOW_POWER", "Node": "Dex2oatThreads", "Duration": 0, "Value": "2"}
            )
            base["Actions"].append(
                {"PowerHint": "LOW_POWER", "Node": "CustomDescKnob", "Duration": 0, "Value": "200"}
            )
            write_file(root, "configs/powerhint.json", json.dumps(base, indent=2))
            v_ok = self._run(root, profile="axion-2.9")
            self.assertEqual(v_ok.errors, [], f"Unexpected errors on valid powerhint: {v_ok.errors}")
            self.assertEqual(v_ok.warnings, [], f"Unexpected warnings on valid powerhint: {v_ok.warnings}")

            bad1 = json.loads(json.dumps(base))
            for node in bad1["Nodes"]:
                if node["Name"] == "Dex2oatThreads":
                    node["Values"] = ["1", "6", "2", "8"]
                elif node["Name"] == "PMQoSCpuDmaLatency":
                    node["Values"] = ["33", "zz"]
            write_file(root, "configs/powerhint.json", json.dumps(bad1, indent=2))
            v_bad1 = self._run(root, profile="axion-2.9")
            msgs1 = "\n".join(self._error_messages(v_bad1, "stage08_thermal_powerhal"))
            self.assertIn("Node Dex2oatThreads numeric Values must be monotonic", msgs1)
            self.assertIn("Node PMQoSCpuDmaLatency Values must be valid base-16 strings", msgs1)

            bad2 = json.loads(json.dumps(base))
            for node in bad2["Nodes"]:
                if node["Name"] == "PMQoSCpuDmaLatency":
                    node["Values"] = ["64", "33"]
                    node["DefaultIndex"] = 0
            write_file(root, "configs/powerhint.json", json.dumps(bad2, indent=2))
            v_bad2 = self._run(root, profile="axion-2.9")
            msgs2 = "\n".join(self._error_messages(v_bad2, "stage08_thermal_powerhal"))
            self.assertIn("Node PMQoSCpuDmaLatency hex Values must be strictly ascending", msgs2)
            self.assertIn("Node PMQoSCpuDmaLatency must not set DefaultIndex=0", msgs2)

            bad3 = json.loads(json.dumps(base))
            for node in bad3["Nodes"]:
                if node["Name"] == "PMQoSCpuDmaLatency":
                    node["Values"] = ["0x33", "64"]
            for act in bad3["Actions"]:
                if act.get("Node") == "PMQoSCpuDmaLatency":
                    act["Value"] = "0x33"
            write_file(root, "configs/powerhint.json", json.dumps(bad3, indent=2))
            v_bad3 = self._run(root, profile="axion-2.9")
            msgs3 = "\n".join(self._error_messages(v_bad3, "stage08_thermal_powerhal"))
            self.assertIn("Node PMQoSCpuDmaLatency Values must be valid base-16 strings", msgs3)
            self.assertIn("4 bytes", msgs3)

    def test_thermal_duplicate_sensors_and_callback_thresholds(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = build_clean_tree(Path(td), profile="axion-2.9")
            valid_thermal = {
                "Sensors": [
                    {
                        "Name": "CPU",
                        "Type": "CPU",
                        "ZoneName": "soc_max",
                        "HotThreshold": ["NaN", "NaN", "NaN", 85.0, 90.0, 100.0, 117.0],
                    },
                    {
                        "Name": "battery",
                        "Type": "BATTERY",
                        "HotThreshold": ["NaN", "NaN", "NaN", 50.0, 55.0, 59.0, 60.0],
                        "SendCallback": True,
                    },
                    {
                        "Name": "mtktsAP",
                        "Type": "SKIN",
                        "HotThreshold": ["NaN", 41.0, 45.0, 50.0, 60.0, 70.0, 80.0],
                        "ColdThreshold": ["NaN", "NaN", 10.0, 5.0, 0.0, -5.0, -10.0],
                        "HotHysteresis": [0.0, 2.0, 2.0, 2.0, 2.0, 2.0, 2.0],
                        "SendCallback": True,
                        "BindedCdevInfo": [{"CdevRequest": "lcd-backlight", "LimitInfo": [0, 0, 0, 1, 2, 3, 4]}],
                    },
                ],
                "CoolingDevices": [
                    {"Name": "lcd-backlight", "Type": "DISPLAY"},
                    {"Name": "flashlight_cooler", "Type": "FLASHLIGHT"},
                ],
            }
            write_file(root, "configs/thermal_info_config.json", json.dumps(valid_thermal, indent=2))
            v_ok = self._run(root, profile="axion-2.9")
            self.assertEqual(v_ok.errors, [], f"Unexpected errors on valid thermal config: {v_ok.errors}")
            self.assertEqual(v_ok.warnings, [], f"Unexpected warnings on valid thermal config: {v_ok.warnings}")

            bad_dup = json.loads(json.dumps(valid_thermal))
            bad_dup["Sensors"][1]["HotThreshold"] = ["NaN", 41.0, 45.0, 45.0, 50.0, 60.0, 70.0]
            bad_dup["Sensors"][2]["ColdThreshold"] = ["NaN", "NaN", 10.0, 10.0, 5.0, 0.0, -5.0]
            bad_dup["Sensors"].append(
                {
                    "Name": "CPU",
                    "Type": "CPU",
                    "ZoneName": "soc_max",
                    "HotThreshold": ["NaN", "NaN", "NaN", 85.0, 90.0, 100.0, 117.0],
                }
            )
            write_file(root, "configs/thermal_info_config.json", json.dumps(bad_dup, indent=2))
            v_bad = self._run(root, profile="axion-2.9")
            msgs = "\n".join(self._error_messages(v_bad, "stage08_thermal_powerhal"))
            self.assertIn("Duplicate Sensor name 'CPU'", msgs)
            self.assertIn("SendCallback sensor 'battery' has duplicate HotThreshold value 45.0", msgs)
            self.assertIn("SendCallback sensor 'mtktsAP' has duplicate ColdThreshold value 10.0", msgs)

    def test_vintf_duplicate_hal_declarations(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = build_clean_tree(Path(td), profile="axion-2.9")
            write_file(
                root,
                "manifest.xml",
                (
                    '<manifest version="7.0" type="device" target-level="8">\n'
                    '    <hal format="hidl">\n'
                    '        <name>android.hardware.audio</name>\n'
                    '        <transport>hwbinder</transport>\n'
                    '        <fqname>@7.1::IDevicesFactory/default</fqname>\n'
                    '    </hal>\n'
                    '    <hal format="aidl">\n'
                    '        <name>android.hardware.audio</name>\n'
                    '        <version>1</version>\n'
                    '        <fqname>IConfig/default</fqname>\n'
                    '    </hal>\n'
                    '    <hal format="aidl">\n'
                    '        <name>android.hardware.soundtrigger3</name>\n'
                    '        <version>1</version>\n'
                    '        <fqname>ISoundTriggerHw/default</fqname>\n'
                    '    </hal>\n'
                    '    <hal format="aidl">\n'
                    '        <name>vendor.mediatek.hardware.pq_aidl</name>\n'
                    '        <version>7</version>\n'
                    '        <fqname>IPictureQuality_AIDL/default</fqname>\n'
                    '    </hal>\n'
                    '</manifest>\n'
                ),
            )
            write_file(
                root,
                "configs/vintf/degas_framework_compatibility_matrix.xml",
                (
                    '<compatibility-matrix version="1.0" type="framework">\n'
                    '    <hal format="aidl" optional="true">\n'
                    '        <name>vendor.mediatek.hardware.pq_aidl</name>\n'
                    '        <version>7</version>\n'
                    '    </hal>\n'
                    '    <hal format="aidl" optional="true">\n'
                    '        <name>vendor.xiaomi.hw.touchfeature</name>\n'
                    '        <version>1</version>\n'
                    '    </hal>\n'
                    '</compatibility-matrix>\n'
                ),
            )
            v_ok = self._run(root, profile="axion-2.9")
            self.assertEqual(v_ok.errors, [], f"Unexpected errors on valid VINTF files: {v_ok.errors}")
            self.assertEqual(v_ok.warnings, [], f"Unexpected warnings on valid VINTF files: {v_ok.warnings}")

            write_file(
                root,
                "manifest.xml",
                (
                    '<manifest version="7.0" type="device" target-level="8">\n'
                    '    <hal format="aidl">\n'
                    '        <name>android.hardware.soundtrigger3</name>\n'
                    '        <version>1</version>\n'
                    '        <fqname>ISoundTriggerHw/default</fqname>\n'
                    '    </hal>\n'
                    '    <hal format="aidl">\n'
                    '        <name>vendor.mediatek.hardware.pq_aidl</name>\n'
                    '        <version>7</version>\n'
                    '        <fqname>IPictureQuality_AIDL/default</fqname>\n'
                    '    </hal>\n'
                    '    <hal format="aidl">\n'
                    '        <name>vendor.mediatek.hardware.pq_aidl</name>\n'
                    '        <version>7</version>\n'
                    '        <fqname>IPictureQuality_AIDL/extra</fqname>\n'
                    '    </hal>\n'
                    '    <hal format="aidl">\n'
                    '        <name>vendor.xiaomi.hw.touchfeature</name>\n'
                    '        <version>1</version>\n'
                    '        <fqname>ITouchFeature/default</fqname>\n'
                    '    </hal>\n'
                    '</manifest>\n'
                ),
            )
            write_file(
                root,
                "configs/vintf/degas_framework_compatibility_matrix.xml",
                (
                    '<compatibility-matrix version="1.0" type="framework">\n'
                    '    <hal format="aidl" optional="true">\n'
                    '        <name>vendor.xiaomi.hw.touchfeature</name>\n'
                    '        <version>1</version>\n'
                    '    </hal>\n'
                    '    <hal format="aidl" optional="true">\n'
                    '        <name>vendor.xiaomi.hw.touchfeature</name>\n'
                    '        <version>1</version>\n'
                    '    </hal>\n'
                    '</compatibility-matrix>\n'
                ),
            )
            v_bad = self._run(root, profile="axion-2.9")
            vintf_errs = [e for e in v_bad.errors if e["stage"] == "stage06_vintf_aidl"]
            self.assertTrue(
                any(
                    e["path"] == "manifest.xml"
                    and "Duplicate <hal> declaration 'vendor.mediatek.hardware.pq_aidl' (format='aidl')" in e["message"]
                    for e in vintf_errs
                ),
                vintf_errs,
            )
            self.assertTrue(
                any(
                    e["path"] == "configs/vintf/degas_framework_compatibility_matrix.xml"
                    and "Duplicate <hal> declaration 'vendor.xiaomi.hw.touchfeature' (format='aidl')" in e["message"]
                    for e in vintf_errs
                ),
                vintf_errs,
            )
            self.assertTrue(
                any(
                    e["path"] == "configs/vintf/touchfeature.xml"
                    and "already declared in manifest.xml" in e["message"]
                    for e in vintf_errs
                ),
                vintf_errs,
            )

    def test_fstab_factory_partition_formattable_guard(self) -> None:
        factory_parts = ("persist", "nvcfg", "nvdata", "nvram", "protect1", "protect2", "proinfo")
        with tempfile.TemporaryDirectory() as td:
            root = build_clean_tree(Path(td), profile="axion-2.9")
            write_file(
                root,
                "init/fstab.mt6897",
                (
                    "/dev/block/by-name/metadata /metadata f2fs noatime wait,check,formattable\n"
                    "/dev/block/by-name/userdata /data f2fs noatime wait,check,formattable\n"
                    "/dev/block/by-name/persist /mnt/vendor/persist ext4 noatime wait,check\n"
                    "/dev/block/by-name/nvcfg /mnt/vendor/nvcfg ext4 noatime wait,check\n"
                    "/dev/block/by-name/nvdata /mnt/vendor/nvdata ext4 noatime wait,check\n"
                    "/dev/block/by-name/nvram /nvram emmc defaults defaults\n"
                    "/dev/block/by-name/protect1 /mnt/vendor/protect_f ext4 noatime wait,check\n"
                    "/dev/block/by-name/protect2 /mnt/vendor/protect_s ext4 noatime wait,check\n"
                    "/dev/block/by-name/proinfo /proinfo emmc defaults defaults\n"
                ),
            )
            write_file(
                root,
                "init/fstab.recovery",
                (
                    "/dev/block/by-name/nvram /nvram emmc defaults defaults\n"
                    "/dev/block/by-name/proinfo /proinfo emmc defaults defaults\n"
                ),
            )
            v_ok = self._run(root, profile="axion-2.9")
            self.assertEqual(v_ok.errors, [], f"Unexpected errors on clean fstab: {v_ok.errors}")
            self.assertEqual(v_ok.warnings, [], f"Unexpected warnings on clean fstab: {v_ok.warnings}")

            for part in factory_parts:
                with self.subTest(partition=part):
                    write_file(
                        root,
                        "init/fstab.mt6897",
                        f"/dev/block/by-name/{part} /mnt/vendor/{part} ext4 noatime wait,check,formattable\n",
                    )
                    v_bad = self._run(root, profile="axion-2.9")
                    msgs = "\n".join(self._error_messages(v_bad, "stage02_ota_firmware"))
                    self.assertIn("must NOT set 'formattable'", msgs)
                    self.assertIn(part, msgs)

            write_file(
                root,
                "init/fstab.mt6897",
                "/dev/block/by-name/userdata /data f2fs noatime wait,check,formattable\n",
            )
            write_file(
                root,
                "init/fstab.recovery",
                (
                    "/dev/block/by-name/nvram /nvram emmc defaults defaults,formattable\n"
                    "/dev/block/by-name/proinfo /proinfo emmc defaults wait,formattable\n"
                ),
            )
            v_rec = self._run(root, profile="axion-2.9")
            rec_errs = [
                e for e in v_rec.errors
                if e["stage"] == "stage02_ota_firmware" and e["path"].startswith("init/fstab.recovery:")
            ]
            self.assertEqual(len(rec_errs), 2, rec_errs)
            self.assertTrue(any("nvram" in e["message"] for e in rec_errs), rec_errs)
            self.assertTrue(any("proinfo" in e["message"] for e in rec_errs), rec_errs)

    def test_kotlin_delimiters_and_package_declarations(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = build_clean_tree(Path(td), profile="axion-2.9")
            write_file(
                root,
                "parts/src/com/xiaomi/settings/display/Helper.kt",
                (
                    "@file:Suppress(\"DEPRECATION\")\n"
                    "package com.xiaomi.settings.display\n"
                    "class Helper {\n"
                    "    fun ok(v: Int): String {\n"
                    "        val s = \"{[(literal\"\n"
                    "        val c = '{'\n"
                    "        return s + c + v.toString()\n"
                    "    }\n"
                    "}\n"
                ),
            )
            v_ok = self._run(root, profile="axion-2.9")
            self.assertEqual(v_ok.errors, [], f"Unexpected errors on valid Kotlin source: {v_ok.errors}")
            self.assertEqual(v_ok.warnings, [], f"Unexpected warnings on valid Kotlin source: {v_ok.warnings}")

            write_file(
                root,
                "parts/src/com/xiaomi/settings/display/UnclosedBrace.kt",
                "package com.xiaomi.settings.display\nclass UnclosedBrace {\n    fun broken() {\n}\n",
            )
            write_file(
                root,
                "parts/src/com/xiaomi/settings/display/BadParen.kt",
                "package com.xiaomi.settings.display\nclass BadParen { fun f(a: Int)) {} }\n",
            )
            write_file(
                root,
                "parts/src/com/xiaomi/settings/display/BadComment.kt",
                "package com.xiaomi.settings.display\n/* unclosed\nclass BadComment {}\n",
            )
            write_file(
                root,
                "parts/src/com/xiaomi/settings/display/NoPkg.kt",
                "// package com.xiaomi.settings.display\nclass NoPkg {}\n",
            )
            write_file(
                root,
                "parts/src/com/xiaomi/settings/display/InvalidPkg.kt",
                "package 123.bad\nclass InvalidPkg {}\n",
            )
            write_file(
                root,
                "parts/src/com/xiaomi/settings/display/WrongDir.kt",
                "package com.xiaomi.settings.thermal\nclass WrongDir {}\n",
            )
            write_file(
                root,
                "parts/src/com/xiaomi/settings/display/DupPkg.kt",
                "package com.xiaomi.settings.display\npackage com.xiaomi.settings.other\nclass DupPkg {}\n",
            )
            v_bad = self._run(root, profile="axion-2.9")
            parts_errs = [e for e in v_bad.errors if e["stage"] == "stage07_xiaomiparts"]
            msgs_by_path: dict[str, list[str]] = {}
            for err in parts_errs:
                msgs_by_path.setdefault(err["path"], []).append(err["message"])

            self.assertTrue(
                any("Unclosed delimiter" in m for m in msgs_by_path.get("parts/src/com/xiaomi/settings/display/UnclosedBrace.kt", [])),
                msgs_by_path,
            )
            self.assertTrue(
                any("Unbalanced delimiter ')'" in m for m in msgs_by_path.get("parts/src/com/xiaomi/settings/display/BadParen.kt", [])),
                msgs_by_path,
            )
            self.assertTrue(
                any("Unterminated block comment" in m for m in msgs_by_path.get("parts/src/com/xiaomi/settings/display/BadComment.kt", [])),
                msgs_by_path,
            )
            self.assertTrue(
                any("Missing package declaration" in m for m in msgs_by_path.get("parts/src/com/xiaomi/settings/display/NoPkg.kt", [])),
                msgs_by_path,
            )
            self.assertTrue(
                any("Invalid Kotlin package declaration '123.bad'" in m for m in msgs_by_path.get("parts/src/com/xiaomi/settings/display/InvalidPkg.kt", [])),
                msgs_by_path,
            )
            self.assertTrue(
                any("does not match directory path 'com.xiaomi.settings.display'" in m for m in msgs_by_path.get("parts/src/com/xiaomi/settings/display/WrongDir.kt", [])),
                msgs_by_path,
            )
            self.assertTrue(
                any("Multiple package declarations" in m for m in msgs_by_path.get("parts/src/com/xiaomi/settings/display/DupPkg.kt", [])),
                msgs_by_path,
            )

    def test_cross_partition_prop_duplicate_detection(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = build_clean_tree(Path(td), profile="axion-2.9")
            base_vendor = (root / "vendor.prop").read_text(encoding="utf-8")
            write_file(root, "vendor.prop", base_vendor + "ro.vendor.degas.sample=1\n")
            write_file(root, "odm.prop", "ro.odm.degas.mode=fast\n")
            write_file(root, "product.prop", "ro.product.degas.flag=true\n")
            write_file(root, "system_ext.prop", "ro.system_ext.degas.tag=clean\n")
            v_ok = self._run(root, profile="axion-2.9")
            self.assertEqual(v_ok.errors, [], f"Unexpected errors on clean multi-partition props: {v_ok.errors}")
            self.assertEqual(v_ok.warnings, [], f"Unexpected warnings on clean multi-partition props: {v_ok.warnings}")

            write_file(
                root,
                "vendor.prop",
                base_vendor + "ro.vendor.degas.sample=1\npersist.vendor.degas.dup=1\npersist.vendor.degas.dup=1\n",
            )
            write_file(root, "product.prop", "ro.vendor.degas.sample=2\n")
            write_file(root, "system_ext.prop", "ro.odm.degas.mode=slow\n")
            v_bad = self._run(root, profile="axion-2.9")
            prop_errs = [e for e in v_bad.errors if e["check"] == "props"]
            self.assertTrue(
                any(
                    e["path"].startswith("vendor.prop:") and "Duplicate property 'persist.vendor.degas.dup'" in e["message"]
                    for e in prop_errs
                ),
                prop_errs,
            )
            self.assertTrue(
                any(
                    e["path"].startswith("product.prop:") and "Conflicting value for 'ro.vendor.degas.sample'" in e["message"]
                    for e in prop_errs
                ),
                prop_errs,
            )
            self.assertTrue(
                any(
                    e["path"].startswith("system_ext.prop:") and "Conflicting value for 'ro.odm.degas.mode'" in e["message"]
                    for e in prop_errs
                ),
                prop_errs,
            )


if __name__ == "__main__":
    unittest.main()
