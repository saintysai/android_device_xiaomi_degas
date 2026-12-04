#!/usr/bin/env -S PYTHONPATH=../../../tools/extract-utils python3
#
# SPDX-FileCopyrightText: 2024-2026 The LineageOS Project
# SPDX-License-Identifier: Apache-2.0
#

import hashlib
import subprocess
import sys
from pathlib import Path

from extract_utils.fixups_blob import (
    blob_fixup,
    blob_fixups_user_type,
)
from extract_utils.fixups_lib import (
    lib_fixups,
    lib_fixups_user_type,
)
from extract_utils.main import (
    ExtractUtils,
    ExtractUtilsModule,
)

namespace_imports = [
    'device/xiaomi/degas',
    'hardware/mediatek',
    'hardware/xiaomi',
]

THERMAL_AES_KEY = b'thermalopenssl.h'
THERMAL_AES_IV = b'thermalopenssl.h'
THERMAL_NOLIMITS_STOCK_SHA256 = (
    'cbd6b4e7f3ba29a1995411591f544e6dd32fe490356cba205a147384e2924031'
)
THERMAL_NOLIMITS_PATCHED_SHA256 = (
    '10ee39cb83cf1038419c5be395ca70ec0a61ad35384e39aa5a0ac951dae3d0ff'
)
THERMAL_NOLIMITS_OLD_BAT = (
    'trig\t35000\t35800\t36500\t39500\t41000\t42000\t43000\n'
    'clr\t33000\t35000\t35800\t38800\t39500\t41000\t42000\n'
    'target\t101\t404\t707\t1010\t1111\t1414\t1515\n'
)
THERMAL_NOLIMITS_NEW_BAT = (
    'trig\t35000\t36500\t37500\t38000\t38600\t40800\t41500\t43000\t44000\t45000\n'
    'clr\t33000\t35000\t36500\t37500\t38200\t38500\t40800\t41500\t43000\t44000\n'
    'target\t200\t400\t602\t804\t907\t1007\t1109\t1211\t1414\t1515\n'
)
TOUCHFEATURE_RC_REPLACEMENTS = (
    (r'    start touch-kmsg-init-sh\n', ''),
    (
        r'\nservice toucheventcheck /odm/bin/toucheventcheck\n'
        r'    class main\n'
        r'    user root\n'
        r'    group system\n'
        r'    oneshot\n',
        '',
    ),
)
MIFACE_RC_REPLACEMENTS = (
    (r'mkdir /data/vendor/face 775', 'mkdir /data/vendor/face 0775'),
    (
        r'\nservice odm\.miface /odm/bin/hw/mifaced\n'
        r'    class hal\n'
        r'    user system\n'
        r'    group system\n'
        r'    disabled\n',
        '\n',
    ),
)
MIFACE_BOOT_RC_REPLACEMENTS = (
    (r'    start odm\.miface\n', ''),
)
AHARDWAREBUFFER_SYMBOLS = (
    'AHardwareBuffer_allocate',
    'AHardwareBuffer_createFromHandle',
    'AHardwareBuffer_describe',
    'AHardwareBuffer_getNativeHandle',
    'AHardwareBuffer_isSupported',
    'AHardwareBuffer_lock',
    'AHardwareBuffer_lockPlanes',
    'AHardwareBuffer_release',
    'AHardwareBuffer_unlock',
)


def _openssl_aes128_cbc(data: bytes, *, encrypt: bool) -> bytes:
    mode_flag = '-e' if encrypt else '-d'
    proc = subprocess.run(
        [
            'openssl', 'enc', mode_flag, '-aes-128-cbc',
            '-K', THERMAL_AES_KEY.hex(), '-iv', THERMAL_AES_IV.hex(),
        ],
        input=data,
        capture_output=True,
        check=True,
    )
    return proc.stdout


def _aes128_cbc_transform(data: bytes, *, encrypt: bool) -> bytes:
    try:
        from cryptography.hazmat.primitives import padding as sym_padding
        from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

        cipher = Cipher(
            algorithms.AES(THERMAL_AES_KEY), modes.CBC(THERMAL_AES_IV)
        )
        if encrypt:
            padder = sym_padding.PKCS7(128).padder()
            padded = padder.update(data) + padder.finalize()
            encryptor = cipher.encryptor()
            return encryptor.update(padded) + encryptor.finalize()
        decryptor = cipher.decryptor()
        padded = decryptor.update(data) + decryptor.finalize()
        unpadder = sym_padding.PKCS7(128).unpadder()
        return unpadder.update(padded) + unpadder.finalize()
    except ImportError:
        return _openssl_aes128_cbc(data, encrypt=encrypt)


def _aes128_cbc_decrypt(data: bytes) -> bytes:
    return _aes128_cbc_transform(data, encrypt=False)


def _aes128_cbc_encrypt(plaintext: bytes) -> bytes:
    return _aes128_cbc_transform(plaintext, encrypt=True)


def _patch_thermal_nolimits_text(plaintext: str) -> str | None:
    if plaintext.count(THERMAL_NOLIMITS_OLD_BAT) != 1:
        return None
    return plaintext.replace(
        THERMAL_NOLIMITS_OLD_BAT, THERMAL_NOLIMITS_NEW_BAT, 1
    )


def patch_thermal_nolimits_bytes(data: bytes) -> bytes:
    digest = hashlib.sha256(data).hexdigest()
    if digest == THERMAL_NOLIMITS_PATCHED_SHA256:
        return data
    if digest != THERMAL_NOLIMITS_STOCK_SHA256:
        print(
            f'WARNING: odm/etc/thermal-nolimits.conf SHA-256 mismatch '
            f'(got {digest}, expected stock {THERMAL_NOLIMITS_STOCK_SHA256}); '
            'leaving stock file unmodified.',
            file=sys.stderr,
        )
        return data

    plaintext = _aes128_cbc_decrypt(data).decode('utf-8')
    patched_text = _patch_thermal_nolimits_text(plaintext)
    if patched_text is None:
        print(
            'WARNING: [NOLIMITS-MONITOR-BAT] table signature not unique in '
            'odm/etc/thermal-nolimits.conf; leaving stock file unmodified.',
            file=sys.stderr,
        )
        return data

    ciphertext = _aes128_cbc_encrypt(patched_text.encode('utf-8'))
    out_digest = hashlib.sha256(ciphertext).hexdigest()
    if out_digest != THERMAL_NOLIMITS_PATCHED_SHA256:
        raise ValueError(
            f'thermal-nolimits.conf round-trip SHA-256 mismatch: {out_digest}'
        )
    return ciphertext


def fix_thermal_nolimits_conf(ctx, file, file_path, *args, **kwargs):
    path = Path(file_path)
    original = path.read_bytes()
    patched = patch_thermal_nolimits_bytes(original)
    if patched != original:
        path.write_bytes(patched)


def _regex_replace_fixup(replacements: tuple[tuple[str, str], ...]):
    fixup = blob_fixup()
    for pattern, replacement in replacements:
        fixup = fixup.regex_replace(pattern, replacement)
    return fixup


def _clear_symbol_versions_fixup(symbols: tuple[str, ...]):
    fixup = blob_fixup()
    for symbol in symbols:
        fixup = fixup.clear_symbol_version(symbol)
    return fixup


def _fixup_miface_rc():
    return _regex_replace_fixup(MIFACE_RC_REPLACEMENTS)


def _fixup_miface_boot_rc():
    return _regex_replace_fixup(MIFACE_BOOT_RC_REPLACEMENTS)


def _fixup_touchfeature_rc():
    return _regex_replace_fixup(TOUCHFEATURE_RC_REPLACEMENTS)


def lib_fixup_vendor_suffix(lib: str, partition: str, *args, **kwargs):
    return f'{lib}-{partition}' if partition == 'vendor' else None


lib_fixups: lib_fixups_user_type = {
    **lib_fixups,
    ('libtflite_mtk',
     'vendor.mediatek.hardware.apuware.utils-V1-ndk',
     'vendor.mediatek.hardware.apuware.utils@2.0',
     'vendor.mediatek.hardware.videotelephony-V1-ndk'): lib_fixup_vendor_suffix,
    ('libHISCppAlgos',
     'libcameraopt',
     'libcom.xiaomi.hwadapter.decoupleutil',
     'libcom.xiaomi.hwadapter.postprocinterface',
     'libhis_face_tracking',
     'libhis_motion_tracker',
     'libmialgo_aio_seg',
     'libmialgo_utils',
     'libremosaic_wrapper',
     'vendor.mediatek.hardware.mbrain-V2-ndk',
     'vendor.mediatek.hardware.pq_aidl-V7-ndk'): lib_fixup_vendor_suffix,
}


blob_fixups: blob_fixups_user_type = {
    'vendor/lib64/hw/audio.primary.mediatek.so': blob_fixup()
        .replace_needed('libalsautils.so', 'libalsautils-v34.so')
        .replace_needed('libtinyxml2.so', 'libtinyxml2-v34.so'),

    'vendor/lib64/vendor.mediatek.hardware.bluetooth.audio-V1-ndk.so': blob_fixup()
        .replace_needed('android.hardware.audio.common-V1-ndk.so', 'android.hardware.audio.common-V2-ndk.so'),

    ('vendor/etc/init/hw/init.batterysecret.rc',
     'vendor/etc/init/hw/init.mi_thermald.rc'): blob_fixup()
        .regex_replace('.*seclabel.*\n', ''),

    'vendor/etc/init/tee-supplicant.rc': blob_fixup()
        .regex_replace('chown system system /dev/ufs-bsg0', 'chown root system /dev/ufs-bsg0'),

    'odm/etc/init/vendor.xiaomi.hw.touchfeature-service.rc': _fixup_touchfeature_rc(),

    'vendor/etc/init/miface.rc': _fixup_miface_rc(),

    'vendor/etc/init/miface_start_with_system_boot.rc': _fixup_miface_boot_rc(),

    'odm/etc/thermal-nolimits.conf': blob_fixup()
        .call(fix_thermal_nolimits_conf, need_tmp_dir=False),

    ('vendor/lib64/libarmnn_ndk.mtk.vndk.so',
     'vendor/lib64/mt6897/lib3a.ae.stat.so'): blob_fixup()
        .add_needed('liblog.so'),

    ('vendor/lib64/libaaa_afassistctrl.so',
     'vendor/lib64/libaaa_afassist_V2.so'): blob_fixup()
        .add_needed('libc++_shared.so'),

    ('vendor/lib64/mt6897/libmtkcam_grallocutils.so',
     'vendor/lib64/libmtkcam_grallocutils_aidlv1helper.so'): blob_fixup()
        .replace_needed('android.hardware.graphics.allocator-V1-ndk.so', 'android.hardware.graphics.allocator-V2-ndk.so')
        .replace_needed('android.hardware.graphics.common-V4-ndk.so', 'android.hardware.graphics.common-V7-ndk.so')
        .replace_needed('libui.so', 'libui-v34.so'),

    ('odm/lib64/libAncHumanVideoBokehV4.so',
     'odm/lib64/libMiVideoFilter.so',
     'odm/lib64/libTrueSight.so',
     'odm/lib64/libwa_widelens_undistort.so',
     'vendor/etc/camera/beauty/libTrueSight.so',
     'vendor/etc/camera/ldc/libwa_widelens_undistort.so',
     'vendor/lib64/libMiPhotoFilter.so',
     'vendor/lib64/libmcve.so',
     'vendor/lib64/mt6897/libneuralnetworks_sl_driver_mtk_prebuilt.so'): _clear_symbol_versions_fixup(
         AHARDWAREBUFFER_SYMBOLS
     ),

    ('vendor/lib64/mt6897/libmtkcam_hwnode.jpegnode.so',
     'odm/lib64/camera/plugins/com.xiaomi.plugin.gainmap.so',
     'odm/lib64/camera/plugins/com.xiaomi.plugin.jpegrAggr.so'): blob_fixup()
        .replace_needed('libultrahdr.so', 'libultrahdr-v34.so'),

    'vendor/lib64/libultrahdr-v34.so': blob_fixup()
        .replace_needed('libjpegencoder.so', 'libjpegencoder-v34.so')
        .replace_needed('libjpegdecoder.so', 'libjpegdecoder-v34.so'),

    ('vendor/bin/hw/mt6897/android.hardware.graphics.allocator-V2-service-mediatek.mt6897',
     'vendor/lib64/egl/mt6897/libGLES_mali.so',
     'vendor/lib64/hw/mt6897/android.hardware.graphics.allocator-V2-mediatek.so',
     'vendor/lib64/hw/mt6897/android.hardware.graphics.mapper@4.0-impl-mediatek.so',
     'vendor/lib64/hw/mt6897/mapper.mediatek.so',
     'vendor/lib64/libaimemc.so',
     'vendor/lib64/libcodec2_fsr.so',
     'vendor/lib64/vendor.mediatek.hardware.camera.isphal-V1-ndk.so',
     'vendor/lib64/vendor.mediatek.hardware.pq_aidl-V2-ndk.so',
     'vendor/lib64/vendor.mediatek.hardware.pq_aidl-V4-ndk.so',
     'vendor/lib64/vendor.mediatek.hardware.pq_aidl-V7-ndk.so'): blob_fixup()
        .replace_needed('android.hardware.graphics.common-V4-ndk.so', 'android.hardware.graphics.common-V7-ndk.so'),

    'vendor/lib64/mt6897/libpqconfig.so': blob_fixup()
        .replace_needed('android.hardware.sensors-V2-ndk.so', 'android.hardware.sensors-V3-ndk.so'),

    ('vendor/etc/init/android.hardware.graphics.allocator-V2-service-mediatek.rc',
     'vendor/etc/init/android.hardware.graphics.composer@3.2-service.rc'): blob_fixup()
        .regex_replace('.*writepid.*\n', ''),

    'vendor/lib64/hw/mt6897/vendor.mediatek.hardware.pq_aidl-impl.so': blob_fixup()
        .replace_needed('libtinyxml2.so', 'libtinyxml2-v34.so')
        .replace_needed('libui.so', 'libui-v34.so'),

    # GraphicBufferMapper::lock/unlock (old libui API removed in A16).
    'vendor/lib64/libmicamera_hal_core.so': blob_fixup()
        .replace_needed('libui.so', 'libui-v34.so')
        .replace_needed('libtinyxml2.so', 'libtinyxml2-v34.so'),

    ('vendor/lib64/camera/libzslselectorpool.so',
     'vendor/lib64/libcom.xiaomi.ecoenginemonitor.so',
     'vendor/lib64/libcom.xiaomi.grallocutils.so',
     'vendor/lib64/libcom.xiaomi.pluginutils.so',
     'vendor/lib64/libcom.xiaomi.sensorpolicy.so',
     'vendor/lib64/libecoengine.so',
     'vendor/lib64/libmialgoengine.so',
     'vendor/lib64/mt6897/libmtkcam_thirdparty.customer.so',
     'odm/lib64/camera/plugins/com.xiaomi.plugin.beautydeformation.so',
     'odm/lib64/camera/plugins/com.xiaomi.plugin.filter.so',
     'odm/lib64/camera/plugins/com.xiaomi.plugin.videofilter.so'): blob_fixup()
        .replace_needed('libui.so', 'libui-v34.so'),

    'vendor/lib64/libcameraopt.so': blob_fixup()
        .add_needed('libprocessgroup_shim.so'),

    'vendor/lib64/libmiface.so': blob_fixup()
        .remove_needed('libdumpstateutil.so'),

    'odm/lib64/libmiremosaic.so': blob_fixup()
        .add_needed('libremosaic_wrapper.so'),

    ('odm/lib64/camera/plugins/com.xiaomi.plugin.mialgoainr.so',
     'odm/lib64/hw/displayfeature.default.so',
     'vendor/lib64/libHardwareBacklightcore.so',
     'vendor/lib64/libaudiocloudctrl.so',
     'vendor/lib64/libmicamera_aidl_provider.so',
     'vendor/lib64/libpqxmlflagparser.so',
     'vendor/lib64/libpqxmlparser.so',
     'vendor/lib64/librt_extamp_intf.so',
     'vendor/lib64/libsilkybrightnesscore.so',
     'vendor/lib64/mt6897/libmmlpqImpl.so'): blob_fixup()
        .replace_needed('libtinyxml2.so', 'libtinyxml2-v34.so'),

    ('odm/lib64/libmt_mitee.so',
     'vendor/bin/hw/android.hardware.security.keymint@3.0-service.mitee'): blob_fixup()
        .replace_needed('android.hardware.security.keymint-V3-ndk.so', 'android.hardware.security.keymint-V3-ndk-v34.so'),

    'vendor/etc/vintf/manifest/manifest_media_c2_V1_2_default.xml': blob_fixup()
        .regex_replace('.+dolby.+\n', ''),

    'system_ext/lib64/libimsma.so': blob_fixup()
        .replace_needed('libsink.so', 'libsink-mtk.so'),

    'odm/bin/hw/vendor.xiaomi.sensor.citsensorservice.aidl': blob_fixup()
        .replace_needed('libtinyxml2.so', 'libtinyxml2-v34.so')
        .replace_needed('libui.so', 'libui-v34.so'),

    'vendor/etc/permissions/camera_extensions.xml': blob_fixup()
        .regex_replace(
            r'/androidx\.camera\.extensions\.impl\.jar',
            '/androidx.camera.extensions.impl.xiaomi.jar',
        ),

    'system_ext/priv-app/ImsService/ImsService.apk': blob_fixup()
        .apktool_patch('blob-patches/ImsService'),
}  # fmt: skip

module = ExtractUtilsModule(
    'degas',
    'xiaomi',
    blob_fixups=blob_fixups,
    lib_fixups=lib_fixups,
    namespace_imports=namespace_imports,
    add_firmware_proprietary_file=False,
)

module.add_proprietary_file('proprietary-files-face.txt').add_copy_files_guard(
    'TARGET_PROVIDES_FACE_UNLOCK_HAL', 'true'
)

if __name__ == '__main__':
    utils = ExtractUtils.device(module)
    utils.run()
