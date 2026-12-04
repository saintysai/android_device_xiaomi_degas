# SPDX-FileCopyrightText: The LineageOS Project
# SPDX-License-Identifier: Apache-2.0

import hashlib
from pathlib import Path


STORE_SIGNATURE = bytes.fromhex(
    '00218052 93010094 a88300d1 f30300aa '
    'b0010094 a18300d1 e00313aa b1010094'
)

MEMORY_SIGNATURE = bytes.fromhex(
    'd50b0294 56010035 34010037 1f2003d5 '
    '212ca470 00020036 22faffd0'
)

FIXES = {
    'store': (
        '46aeada816718c4963b642934fa0adcab5608772667fb26efe8ba97373324a2a',
        'ecb549c005cb01e8ff8908d2f5edb1ef8bd628f0131fb6a9c8640e100be064c5',
        STORE_SIGNATURE,
        bytes.fromhex('00248052') + STORE_SIGNATURE[4:],
    ),
    'memory': (
        'ac36eaf28b6d73711741c3ea235bc0d2a7163cf67059973ff47730144f596535',
        '00bbb57dc51b50d56608c958a17b460ca3d1e797ec317fa76b456e61d6225185',
        MEMORY_SIGNATURE,
        MEMORY_SIGNATURE[:8] + bytes.fromhex('20010035') + MEMORY_SIGNATURE[12:],
    ),
}


def patch_codec2_bytes(data: bytes, kind: str) -> bytes:
    original_hash, fixed_hash, original, fixed = FIXES[kind]
    digest = hashlib.sha256(data).hexdigest()
    if digest == fixed_hash:
        return data
    if data.count(fixed) == 1 and data.count(original) == 0:
        return data
    if digest != original_hash or data.count(original) != 1:
        raise ValueError(f'Unsupported MTK Codec2 {kind} blob: {digest}')
    result = data.replace(original, fixed, 1)
    if hashlib.sha256(result).hexdigest() != fixed_hash:
        raise ValueError(f'MTK Codec2 {kind} patch output mismatch')
    return result


def fix_codec2_store_size(ctx, file, file_path, *args, **kwargs):
    path = Path(file_path)
    original = path.read_bytes()
    patched = patch_codec2_bytes(original, 'store')
    if patched != original:
        path.write_bytes(patched)


def fix_codec2_memory_backend(ctx, file, file_path, *args, **kwargs):
    path = Path(file_path)
    original = path.read_bytes()
    patched = patch_codec2_bytes(original, 'memory')
    if patched != original:
        path.write_bytes(patched)
