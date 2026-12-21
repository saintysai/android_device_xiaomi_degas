#!/usr/bin/env -S PYTHONPATH=../../../tools/extract-utils python3
#
# SPDX-FileCopyrightText: 2024-2026 The LineageOS Project
# SPDX-License-Identifier: Apache-2.0
#

import hashlib
import shutil
import struct
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

_DEVICE_DIR = str(Path(__file__).resolve().parent)
if _DEVICE_DIR not in sys.path:
    sys.path.insert(0, _DEVICE_DIR)

from tools.codec2_compat import fix_codec2_memory_backend
from tools.hypercharge_compat import fix_batterysecret_acceleration
from tools.libsink_compat import fix_libsink_fields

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

MIN_ELF_LOAD_ALIGN = 0x10000  # 64 KiB page-size safe PT_LOAD alignment
LIBBASE_V34_SONAME = 'libbase-v34.so'

VNDK_V34_APEX_PATTERN = r'^com\.android\.vndk\.v34\.apex$'
VNDK_V34_DUMP_DIR = 'system_ext/apex/com.android.vndk.v34'


def extract_vndk_v34_apex(ctx, file_path: str, work_dir: str) -> None:
    out_dir = Path(work_dir, VNDK_V34_DUMP_DIR)
    if out_dir.is_dir():
        return None

    with tempfile.TemporaryDirectory() as tmp_dir:
        with zipfile.ZipFile(file_path) as apex:
            payload = apex.extract('apex_payload.img', tmp_dir)
        out_dir.mkdir(parents=True)
        subprocess.run(
            ['debugfs', '-R', f'rdump / {out_dir}', payload],
            check=True,
            capture_output=True,
        )

    if not (out_dir / 'lib64/libbase.so').is_file():
        raise RuntimeError(f'{VNDK_V34_DUMP_DIR}/lib64/libbase.so missing after unpacking {file_path}')

    return None


def _aes128_cbc_decrypt(data: bytes) -> bytes:
    try:
        from cryptography.hazmat.primitives import padding as sym_padding
        from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

        decryptor = Cipher(
            algorithms.AES(THERMAL_AES_KEY), modes.CBC(THERMAL_AES_IV)
        ).decryptor()
        padded = decryptor.update(data) + decryptor.finalize()
        unpadder = sym_padding.PKCS7(128).unpadder()
        return unpadder.update(padded) + unpadder.finalize()
    except ImportError:
        proc = subprocess.run(
            [
                'openssl', 'enc', '-d', '-aes-128-cbc',
                '-K', THERMAL_AES_KEY.hex(), '-iv', THERMAL_AES_IV.hex(),
            ],
            input=data,
            capture_output=True,
            check=True,
        )
        return proc.stdout


def _aes128_cbc_encrypt(plaintext: bytes) -> bytes:
    try:
        from cryptography.hazmat.primitives import padding as sym_padding
        from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

        padder = sym_padding.PKCS7(128).padder()
        padded = padder.update(plaintext) + padder.finalize()
        encryptor = Cipher(
            algorithms.AES(THERMAL_AES_KEY), modes.CBC(THERMAL_AES_IV)
        ).encryptor()
        return encryptor.update(padded) + encryptor.finalize()
    except ImportError:
        proc = subprocess.run(
            [
                'openssl', 'enc', '-e', '-aes-128-cbc',
                '-K', THERMAL_AES_KEY.hex(), '-iv', THERMAL_AES_IV.hex(),
            ],
            input=plaintext,
            capture_output=True,
            check=True,
        )
        return proc.stdout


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
    if plaintext.count(THERMAL_NOLIMITS_OLD_BAT) != 1:
        print(
            'WARNING: [NOLIMITS-MONITOR-BAT] table signature not unique in '
            'odm/etc/thermal-nolimits.conf; leaving stock file unmodified.',
            file=sys.stderr,
        )
        return data

    patched_text = plaintext.replace(
        THERMAL_NOLIMITS_OLD_BAT, THERMAL_NOLIMITS_NEW_BAT, 1
    )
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


def inspect_elf64_load_align_and_soname(data: bytes) -> tuple[list[int], str | None]:
    if len(data) < 64 or data[:4] != b'\x7fELF' or data[4] != 2 or data[5] != 1:
        raise ValueError('Expected little-endian ELF64 shared library')

    e_phoff = struct.unpack_from('<Q', data, 32)[0]
    e_phentsize, e_phnum = struct.unpack_from('<HH', data, 54)

    load_segments: list[tuple[int, int, int, int]] = []  # (vaddr, offset, filesz, align)
    dyn_off = dyn_size = 0

    for idx in range(e_phnum):
        off = e_phoff + idx * e_phentsize
        p_type, _p_flags, p_offset, p_vaddr, _p_paddr, p_filesz, _p_memsz, p_align = (
            struct.unpack_from('<IIQQQQQQ', data, off)
        )
        if p_type == 1:  # PT_LOAD
            load_segments.append((p_vaddr, p_offset, p_filesz, p_align))
        elif p_type == 2:  # PT_DYNAMIC
            dyn_off, dyn_size = p_offset, p_filesz

    soname: str | None = None
    if dyn_off and dyn_size:
        strtab_vaddr = None
        soname_off = None
        for pos in range(dyn_off, dyn_off + dyn_size, 16):
            d_tag, d_val = struct.unpack_from('<qQ', data, pos)
            if d_tag == 0:  # DT_NULL
                break
            elif d_tag == 5:  # DT_STRTAB
                strtab_vaddr = d_val
            elif d_tag == 14:  # DT_SONAME
                soname_off = d_val
        if strtab_vaddr is not None and soname_off is not None:
            for vaddr, foff, filesz, _align in load_segments:
                if vaddr <= strtab_vaddr < vaddr + filesz:
                    str_file_off = foff + (strtab_vaddr - vaddr) + soname_off
                    end = data.find(b'\x00', str_file_off)
                    if end != -1:
                        soname = data[str_file_off:end].decode('utf-8', errors='replace')
                    break

    return [seg[3] for seg in load_segments], soname


def _resolve_patchelf() -> str:
    try:
        from extract_utils.tools import patchelf_version_path_map

        patchelf_0_18 = patchelf_version_path_map.get('0_18')
        if patchelf_0_18 and Path(patchelf_0_18).exists():
            return str(patchelf_0_18)
    except ImportError:
        pass
    patchelf = shutil.which('patchelf')
    if patchelf:
        return patchelf
    raise RuntimeError('patchelf not found; required to set 64KB-aligned SONAME on libbase-v34.so')


def fix_libbase_v34_soname_64k(ctx, file, file_path, *args, **kwargs):
    path = Path(file_path)
    aligns, soname = inspect_elf64_load_align_and_soname(path.read_bytes())
    if soname == LIBBASE_V34_SONAME and aligns and all(a >= MIN_ELF_LOAD_ALIGN for a in aligns):
        return

    patchelf = _resolve_patchelf()
    subprocess.run(
        [patchelf, '--page-size', str(MIN_ELF_LOAD_ALIGN), '--set-soname', LIBBASE_V34_SONAME, str(path)],
        check=True,
    )

    new_aligns, new_soname = inspect_elf64_load_align_and_soname(path.read_bytes())
    if new_soname != LIBBASE_V34_SONAME:
        raise RuntimeError(f'libbase-v34.so SONAME update failed (got {new_soname!r})')
    if not new_aligns or any(a < MIN_ELF_LOAD_ALIGN for a in new_aligns):
        raise RuntimeError(
            f'libbase-v34.so has non-64KB PT_LOAD alignment: {[hex(a) for a in new_aligns]}'
        )


def lib_fixup_vendor_suffix(lib: str, partition: str, *args, **kwargs):
    return f'{lib}-{partition}' if partition == 'vendor' else None


def lib_fixup_vendor_copy_only(lib: str, partition: str, *args, **kwargs):
    return f'{lib}-vendor' if partition in ('vendor', 'odm') else None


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
    'vendor.xiaomi.hw.touchfeature-V1-ndk': lib_fixup_vendor_copy_only,
}


blob_fixups: blob_fixups_user_type = {
    'vendor/bin/batterysecret': blob_fixup()
        .call(fix_batterysecret_acceleration, need_tmp_dir=False),

    'vendor/lib64/hw/audio.primary.mediatek.so': blob_fixup()
        .replace_needed('libalsautils.so', 'libalsautils-v34.so')
        .replace_needed('libtinyxml2.so', 'libtinyxml2-v34.so')
        .replace_needed(
            'vendor.mediatek.hardware.bluetooth.audio-V1-ndk.so',
            'vendor.mediatek.hardware.bluetooth.audio-V1-ndk-vendor.so',
        ),

    'vendor/lib64/hw/android.hardware.audio@7.1-impl-mediatek.so': blob_fixup()
        .replace_needed('android.hardware.audio@7.1-util.so', 'android.hardware.audio@7.1-util-v34.so'),

    'vendor/lib64/hw/android.hardware.soundtrigger3-impl.so': blob_fixup()
        .replace_needed('libaudio_aidl_conversion_common_ndk.so', 'libaudio_aidl_conversion_common_ndk-v34.so'),

    'vendor/lib64/vendor.mediatek.hardware.bluetooth.audio-V1-ndk-vendor.so': blob_fixup()
        .replace_needed('android.hardware.audio.common-V1-ndk.so', 'android.hardware.audio.common-V2-ndk.so'),

    ('vendor/etc/init/hw/init.batterysecret.rc',
     'vendor/etc/init/hw/init.mi_thermald.rc'): blob_fixup()
        .regex_replace('.*seclabel.*\n', ''),

    'vendor/etc/init/tee-supplicant.rc': blob_fixup()
        .regex_replace('chown system system /dev/ufs-bsg0', 'chown root system /dev/ufs-bsg0'),

    'odm/etc/init/vendor.xiaomi.hw.touchfeature-service.rc': blob_fixup()
        .regex_replace(r'    start touch-kmsg-init-sh\n', '')
        .regex_replace(
            r'\nservice toucheventcheck /odm/bin/toucheventcheck\n'
            r'    class main\n'
            r'    user root\n'
            r'    group system\n'
            r'    oneshot\n',
            '',
        ),

    'vendor/etc/init/miface.rc': blob_fixup()
        .regex_replace(r'mkdir /data/vendor/face 775', 'mkdir /data/vendor/face 0775')
        .regex_replace(
            r'\nservice odm\.miface /odm/bin/hw/mifaced\n'
            r'    class hal\n'
            r'    user system\n'
            r'    group system\n'
            r'    disabled\n',
            '\n',
        ),

    'vendor/etc/init/miface_start_with_system_boot.rc': blob_fixup()
        .regex_replace(r'    start odm\.miface\n', ''),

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
     'vendor/lib64/mt6897/libneuralnetworks_sl_driver_mtk_prebuilt.so'): blob_fixup()
        .clear_symbol_version('AHardwareBuffer_allocate')
        .clear_symbol_version('AHardwareBuffer_createFromHandle')
        .clear_symbol_version('AHardwareBuffer_describe')
        .clear_symbol_version('AHardwareBuffer_getNativeHandle')
        .clear_symbol_version('AHardwareBuffer_isSupported')
        .clear_symbol_version('AHardwareBuffer_lock')
        .clear_symbol_version('AHardwareBuffer_lockPlanes')
        .clear_symbol_version('AHardwareBuffer_release')
        .clear_symbol_version('AHardwareBuffer_unlock'),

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
     'vendor/lib64/libaimemc.so',
     'vendor/lib64/vendor.mediatek.hardware.camera.isphal-V1-ndk.so',
     'vendor/lib64/vendor.mediatek.hardware.pq_aidl-V2-ndk.so',
     'vendor/lib64/vendor.mediatek.hardware.pq_aidl-V4-ndk.so',
     'vendor/lib64/vendor.mediatek.hardware.pq_aidl-V7-ndk.so'): blob_fixup()
        .replace_needed('android.hardware.graphics.common-V4-ndk.so', 'android.hardware.graphics.common-V7-ndk.so'),

    'vendor/lib64/hw/mt6897/mapper.mediatek.so': blob_fixup()
        .replace_needed('android.hardware.graphics.common-V4-ndk.so', 'android.hardware.graphics.common-V7-ndk.so')
        .binary_regex_replace(
            b'\xc0\x00\x80\x52\xe1\x03\x1f\xaa\xe3\x03\x15\x2a\xb6\x52\x00\x94',
            b'\xc0\x00\x80\x52\xe1\x03\x1f\xaa\xe3\x03\x15\x2a\x1f\x20\x03\xd5',
        ),

    'vendor/lib64/mt6897/libpqconfig.so': blob_fixup()
        .replace_needed('android.hardware.sensors-V2-ndk.so', 'android.hardware.sensors-V3-ndk.so'),

    ('vendor/etc/init/android.hardware.graphics.allocator-V2-service-mediatek.rc',
     'vendor/etc/init/android.hardware.graphics.composer@3.2-service.rc'): blob_fixup()
        .regex_replace('.*writepid.*\n', ''),

    'vendor/lib64/hw/mt6897/vendor.mediatek.hardware.pq_aidl-impl.so': blob_fixup()
        .replace_needed('libtinyxml2.so', 'libtinyxml2-v34.so')
        .replace_needed('libui.so', 'libui-v34.so'),

    'vendor/lib64/libmicamera_hal_core.so': blob_fixup()
        .replace_needed('libui.so', 'libui-v34.so')
        .replace_needed('libtinyxml2.so', 'libtinyxml2-v34.so'),

    ('vendor/lib64/camera/libzslselectorpool.so',
     'vendor/lib64/libcom.xiaomi.ecoenginemonitor.so',
     'vendor/lib64/libcom.xiaomi.grallocutils.so',
     'vendor/lib64/libcom.xiaomi.ionutils.so',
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
        .remove_needed('libdumpstateutil.so')
        .replace_needed('libcamera2ndk_vendor.so', 'libcamera2ndk_vendor-v34.so'),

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

    'vendor/lib64/libbase-v34.so': blob_fixup()
        .call(fix_libbase_v34_soname_64k, need_tmp_dir=False),

    'vendor/bin/hw/android.hardware.security.keymint@3.0-service.mitee': blob_fixup()
        .replace_needed('lib_android_keymaster_keymint_utils.so', 'lib_android_keymaster_keymint_utils_V3.so')
        .replace_needed('libkeymint.so', 'libkeymint_V3.so'),

    'vendor/lib64/libkeymint_V3.so': blob_fixup()
        .replace_needed('lib_android_keymaster_keymint_utils.so', 'lib_android_keymaster_keymint_utils_V3.so'),

    'vendor/lib64/libkeymint_remote_prov_support_V3.so': blob_fixup()
        .replace_needed('libbase.so', 'libbase-v34.so')
        .add_needed('libcppcose_rkp-V3.so'),

    'odm/lib64/libmt_mitee.so': blob_fixup()
        .replace_needed('lib_android_keymaster_keymint_utils.so', 'lib_android_keymaster_keymint_utils_V3.so')
        .replace_needed('libkeymint.so', 'libkeymint_V3.so')
        .replace_needed('libkeymint_remote_prov_support.so', 'libkeymint_remote_prov_support_V3.so')
        .replace_needed('libkeymint_support.so', 'libkeymint_support_V3.so'),

    'vendor/bin/hw/android.hardware.media.c2@1.2-mediatek-64b': blob_fixup()
        .replace_needed('libcodec2_hidl@1.0.so', 'libcodec2_hidl@1.0-v34.so')
        .replace_needed('libcodec2_hidl@1.1.so', 'libcodec2_hidl@1.1-v34.so')
        .replace_needed('libcodec2_hidl@1.2.so', 'libcodec2_hidl@1.2-v34.so')
        .replace_needed('libcodec2_vndk.so', 'libcodec2_vndk-v34.so'),

    'vendor/etc/vintf/manifest/manifest_media_c2_V1_2_default.xml': blob_fixup()
        .regex_replace('.+dolby.+\n', ''),

    'vendor/lib64/libcodec2_fsr.so': blob_fixup()
        .replace_needed('android.hardware.graphics.common-V4-ndk.so', 'android.hardware.graphics.common-V7-ndk.so')
        .replace_needed('libui.so', 'libui-v34.so'),

    'vendor/lib64/libcodec2_hidl@1.0-v34.so': blob_fixup()
        .replace_needed('libstagefright_bufferqueue_helper.so', 'libstagefright_bufferqueue_helper-v36.so')
        .replace_needed('libcodec2_hidl_plugin.so', 'libcodec2_hidl_plugin-v34.so')
        .replace_needed('libcodec2_vndk.so', 'libcodec2_vndk-v34.so')
        .replace_needed('libui.so', 'libui-v34.so'),

    'vendor/lib64/libcodec2_hidl@1.1-v34.so': blob_fixup()
        .replace_needed('libstagefright_bufferqueue_helper.so', 'libstagefright_bufferqueue_helper-v36.so')
        .replace_needed('libcodec2_hidl@1.0.so', 'libcodec2_hidl@1.0-v34.so')
        .replace_needed('libcodec2_hidl_plugin.so', 'libcodec2_hidl_plugin-v34.so')
        .replace_needed('libcodec2_vndk.so', 'libcodec2_vndk-v34.so')
        .replace_needed('libui.so', 'libui-v34.so'),

    'vendor/lib64/libcodec2_hidl@1.2-v34.so': blob_fixup()
        .replace_needed('libstagefright_bufferqueue_helper.so', 'libstagefright_bufferqueue_helper-v36.so')
        .replace_needed('libcodec2_hidl@1.0.so', 'libcodec2_hidl@1.0-v34.so')
        .replace_needed('libcodec2_hidl@1.1.so', 'libcodec2_hidl@1.1-v34.so')
        .replace_needed('libcodec2_hidl_plugin.so', 'libcodec2_hidl_plugin-v34.so')
        .replace_needed('libcodec2_vndk.so', 'libcodec2_vndk-v34.so')
        .replace_needed('libui.so', 'libui-v34.so'),

    ('vendor/lib64/libcodec2_hidl_plugin-v34.so',
     'vendor/lib64/libsfplugin_ccodec_utils-v34.so'): blob_fixup()
        .replace_needed('libcodec2_vndk.so', 'libcodec2_vndk-v34.so'),

    'vendor/lib64/libcodec2_mtk_vdec.so': blob_fixup()
        .call(fix_codec2_memory_backend, need_tmp_dir=False)
        .replace_needed('libcodec2_soft_common.so', 'libcodec2_soft_common-v34.so')
        .replace_needed('libcodec2_vndk.so', 'libcodec2_vndk-v34.so')
        .replace_needed('libsfplugin_ccodec_utils.so', 'libsfplugin_ccodec_utils-v34.so')
        .replace_needed('libui.so', 'libui-v34.so')
        .replace_needed('libformatter.so', 'libformatter-v34.so'),

    ('vendor/lib64/libcodec2_mtk_c2store.so',
     'vendor/lib64/libcodec2_mtk_venc.so',
     'vendor/lib64/libcodec2_soft_mtk_alacdec.so',
     'vendor/lib64/libcodec2_soft_mtk_imaadpcmdec.so',
     'vendor/lib64/libcodec2_soft_mtk_mp3dec.so',
     'vendor/lib64/libcodec2_soft_mtk_msadpcmdec.so',
     'vendor/lib64/libcodec2_vpp_fa_plugin.so',
     'vendor/lib64/libcodec2_vpp_frc_plugin.so',
     'vendor/lib64/libcodec2_vpp_qt_plugin.so',
     'vendor/lib64/libcodec2_vpp_rs_plugin.so'): blob_fixup()
        .replace_needed('libcodec2_soft_common.so', 'libcodec2_soft_common-v34.so')
        .replace_needed('libcodec2_vndk.so', 'libcodec2_vndk-v34.so')
        .replace_needed('libsfplugin_ccodec_utils.so', 'libsfplugin_ccodec_utils-v34.so')
        .replace_needed('libui.so', 'libui-v34.so')
        .replace_needed('libformatter.so', 'libformatter-v34.so'),

    'vendor/lib64/libcodec2_soft_common-v34.so': blob_fixup()
        .replace_needed('libcodec2_vndk.so', 'libcodec2_vndk-v34.so')
        .replace_needed('libsfplugin_ccodec_utils.so', 'libsfplugin_ccodec_utils-v34.so')
        .replace_needed('libui.so', 'libui-v34.so'),

    'vendor/lib64/libcodec2_vndk-v34.so': blob_fixup()
        .replace_needed('libui.so', 'libui-v34.so')
        .replace_needed('android.hardware.media.bufferpool2-V1-ndk.so', 'android.hardware.media.bufferpool2-V2-ndk.so'),

    'system_ext/lib64/libimsma.so': blob_fixup()
        .replace_needed('libsink.so', 'libsink-mtk.so'),

    'system_ext/lib64/libsink-mtk.so': blob_fixup()
        .call(fix_libsink_fields, need_tmp_dir=False)
        .add_needed('libaudiotrack_degas_shim.so')
        .add_needed('libstagefright_surface_utils.so'),

    'odm/bin/hw/vendor.xiaomi.sensor.citsensorservice.aidl': blob_fixup()
        .replace_needed('libtinyxml2.so', 'libtinyxml2-v34.so')
        .replace_needed('libui.so', 'libui-v34.so'),

    'vendor/bin/mnld': blob_fixup()
        .replace_needed('libmnl.so', 'libmnl-v34.so'),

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
    extract_fns={
        VNDK_V34_APEX_PATTERN: extract_vndk_v34_apex,
    },
)

module.add_proprietary_file('proprietary-files-face.txt').add_copy_files_guard(
    'TARGET_PROVIDES_FACE_UNLOCK_HAL', 'true'
)

if __name__ == '__main__':
    utils = ExtractUtils.device(module)
    utils.run()
