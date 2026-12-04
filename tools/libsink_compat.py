# SPDX-FileCopyrightText: The LineageOS Project
# SPDX-License-Identifier: Apache-2.0

from pathlib import Path


PATCHES = (
    (
        bytes.fromhex('800240f9 145842b9 74030035'),
        bytes.fromhex('800240f9 143842b9 74030035'),
    ),
    (
        bytes.fromhex('085440f9 080109cb 092841f9 08010a8b'),
        bytes.fromhex('083840f9 080109cb 091841f9 08010a8b'),
    ),
)


def patch_libsink_bytes(data: bytes) -> bytes:
    result = data
    for original, patched in PATCHES:
        before, after = result.count(original), result.count(patched)
        if before == 1 and after == 0:
            result = result.replace(original, patched, 1)
        elif before != 0 or after != 1:
            raise ValueError('libsink AudioTrack instruction signature is missing or ambiguous')
    return result


def fix_libsink_fields(ctx, file, file_path, *args, **kwargs):
    path = Path(file_path)
    original = path.read_bytes()
    patched = patch_libsink_bytes(original)
    if patched != original:
        path.write_bytes(patched)
