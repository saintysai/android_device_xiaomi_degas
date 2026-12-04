#!/usr/bin/env python3
# SPDX-FileCopyrightText: The LineageOS Project
# SPDX-License-Identifier: Apache-2.0

from __future__ import annotations

import argparse
import ast
import json
import os
import re
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

PROFILES = (
    "lineage-23.2",
    "axion-2.9",
    "lineage-24.0",
    "evox-a17",
    "pixelos-17",
    "halcyon-17",
)

A16_PROFILES = frozenset({"lineage-23.2", "axion-2.9"})
A17_PROFILES = frozenset({"lineage-24.0", "evox-a17", "pixelos-17", "halcyon-17"})
GMS_ORDER_PROFILES = frozenset({"evox-a17", "halcyon-17", "pixelos-17"})
PUBLIC_PROFILES = frozenset({"lineage-23.2", "axion-2.9", "lineage-24.0"})

EXPECTED_FACE_HAL: dict[str, str] = {
    "axion-2.9": "false",
    "pixelos-17": "false",
    "halcyon-17": "false",
    "lineage-24.0": "true",
    "evox-a17": "true",
}

TEMPERATURE_TYPES = frozenset(
    {
        "UNKNOWN",
        "CPU",
        "GPU",
        "BATTERY",
        "SKIN",
        "USB_PORT",
        "POWER_AMPLIFIER",
        "BCL_VOLTAGE",
        "BCL_CURRENT",
        "BCL_PERCENTAGE",
        "NPU",
        "TPU",
        "DISPLAY",
        "MODEM",
        "SOC",
        "WIFI",
        "CAMERA",
        "FLASHLIGHT",
        "SPEAKER",
        "AMBIENT",
        "POGO",
    }
)

COOLING_TYPES = frozenset(
    {
        "FAN",
        "BATTERY",
        "CPU",
        "GPU",
        "MODEM",
        "NPU",
        "COMPONENT",
        "TPU",
        "POWER_AMPLIFIER",
        "DISPLAY",
        "SPEAKER",
        "WIFI",
        "CAMERA",
        "FLASHLIGHT",
        "USB_PORT",
    }
)

POWERHINT_ALLOWLIST = frozenset(
    {
        "INTERACTION",
        "DISPLAY_UPDATE_IMMINENT",
        "ML_ACC",
        "AUDIO_LAUNCH",
        "CAMERA_LAUNCH",
        "CAMERA_SHOT",
        "DOUBLE_TAP_TO_WAKE",
        "LOW_POWER",
        "SUSTAINED_PERFORMANCE",
        "FIXED_PERFORMANCE",
        "VR",
        "LAUNCH",
        "EXPENSIVE_RENDERING",
        "INTERACTIVE",
        "DEVICE_IDLE",
        "DISPLAY_INACTIVE",
        "AUDIO_STREAMING_LOW_LATENCY",
        "CAMERA_STREAMING_SECURE",
        "CAMERA_STREAMING_LOW",
        "CAMERA_STREAMING_MID",
        "CAMERA_STREAMING_HIGH",
        "GAME",
        "GAME_LOADING",
        "DISPLAY_CHANGE",
        "AUTOMOTIVE_PROJECTION",
        "APP_START",
        "UI_ANIMATION",
        "SYSTEM_UI",
        "FLING",
        "CPU_BENCHMARK",
        "GPU_BENCHMARK",
        "DISPLAY_IDLE",
        "POWER_SAVE",
    }
)

FORBIDDEN_FIRMWARE_IMAGES = frozenset({"preloader", "preloader_raw", "lk", "logo"})

FORBIDDEN_OTA_PARTITIONS = frozenset(
    {
        "lk",
        "preloader",
        "preloader_raw",
        "tee",
        "gz",
        "spmfw",
        "sspm",
        "mcupm",
        "dpm",
        "pi_img",
        "scp",
        "ccu",
        "vcp",
        "gpueb",
        "audio_dsp",
        "md1img",
        "connsys_bt",
        "connsys_gnss",
        "connsys_wifi",
        "logo",
    }
)

FACTORY_PARTITIONS = frozenset(
    {
        "persist",
        "nvcfg",
        "nvdata",
        "nvram",
        "protect_f",
        "protect_s",
        "protect1",
        "protect2",
        "proinfo",
        "md_sec",
    }
)

DEAD_HIDL_WIFI_FLAGS = (
    "WIFI_HIDL_UNIFIED_SUPPLICANT_SERVICE_RC_ENTRY",
    "WPA_SUPPLICANT_VERSION",
    "WIFI_FEATURE_SUPPLICANT_11AX",
    "WIFI_HIDL_FEATURE_DUAL_INTERFACE",
)

PRIVATE_LEAK_PATTERNS = (
    ("saintysai/device-tree-xiaomi-degas", "private device-tree repository URL"),
    ("saiquer/", "dead/private saiquer/ repository URL"),
    ("saintysai/vendor_xiaomi_degas-", "private vendor_xiaomi_degas-* add-on URL"),
    ("saintysai/degas-kernel", "private degas-kernel repository URL"),
    ("axion/degas-full.xml", "private axion/degas-full.xml manifest reference"),
)

OFFICIAL_FORBIDDEN_PATTERNS = (
    (r"\b(?:kernelsu|susfs|apatch|trickystore)\b", "forbidden root/spoofing reference"),
    (r"(?:^|[\s\"'=(])(?:/home/[a-zA-Z0-9_.-]+/|/Users/[a-zA-Z0-9_.-]+/|/path/to/)", "host-local path leak"),
    (r"\bgit@github\.com:", "SSH private git URL"),
)

PRIVILEGED_ANDROID_PERMISSIONS = frozenset(
    {
        "android.permission.CONNECTIVITY_USE_RESTRICTED_NETWORKS",
        "android.permission.CONTROL_DISPLAY_BRIGHTNESS",
        "android.permission.CONFIGURE_DISPLAY_BRIGHTNESS",
        "android.permission.DUMP",
        "android.permission.FORCE_STOP_PACKAGES",
        "android.permission.INTERACT_ACROSS_USERS",
        "android.permission.MANAGE_ACTIVITY_TASKS",
        "android.permission.MANAGE_USERS",
        "android.permission.MODIFY_PHONE_STATE",
        "android.permission.MOUNT_UNMOUNT_FILESYSTEMS",
        "android.permission.PACKAGE_USAGE_STATS",
        "android.permission.READ_LOGS",
        "android.permission.READ_PRECISE_PHONE_STATE",
        "android.permission.READ_PRIVILEGED_PHONE_STATE",
        "android.permission.REAL_GET_TASKS",
        "android.permission.REBOOT",
        "android.permission.RECOVERY",
        "android.permission.START_ACTIVITIES_FROM_BACKGROUND",
        "android.permission.STATUS_BAR_SERVICE",
        "android.permission.UPDATE_DEVICE_STATS",
        "android.permission.WRITE_SECURE_SETTINGS",
    }
)

STAGE_NAMES = (
    "stage01_syntax",
    "stage02_ota_firmware",
    "stage03_board_device",
    "stage04_binary_private",
    "stage05_selinux",
    "stage06_vintf_aidl",
    "stage07_xiaomiparts",
    "stage08_thermal_powerhal",
    "stage09_display_overlays_lmkd",
    "stage10_media_audio_connectivity",
    "stage11_generation_wall",
    "stage12_patches_init_hygiene",
)


def strip_c_comments(text: str, *, preserve_strings: bool = True) -> tuple[str, list[str]]:
    out: list[str] = []
    errors: list[str] = []
    i = 0
    n = len(text)
    line = 1

    while i < n:
        ch = text[i]
        nxt = text[i + 1] if i + 1 < n else ""

        if ch == "/" and nxt == "/":
            i += 2
            while i < n and text[i] != "\n":
                i += 1
            continue

        if ch == "/" and nxt == "*":
            start_line = line
            i += 2
            closed = False
            while i < n:
                if text[i] == "\n":
                    line += 1
                    out.append("\n")
                    i += 1
                elif text[i] == "*" and i + 1 < n and text[i + 1] == "/":
                    i += 2
                    closed = True
                    break
                else:
                    i += 1
            if not closed:
                errors.append(f"Unterminated block comment starting at line {start_line}")
            else:
                out.append(" ")
            continue

        if ch == '"' and text[i : i + 3] == '"""':
            start_line = line
            if preserve_strings:
                out.append('"""')
            else:
                out.append("   ")
            i += 3
            closed = False
            while i < n:
                if text[i : i + 3] == '"""':
                    if preserve_strings:
                        out.append('"""')
                    else:
                        out.append("   ")
                    i += 3
                    closed = True
                    break
                if text[i] == "\n":
                    line += 1
                    out.append("\n")
                else:
                    out.append(text[i] if preserve_strings else " ")
                i += 1
            if not closed:
                errors.append(f"Unterminated triple-quoted string starting at line {start_line}")
            continue

        if ch == '"':
            start_line = line
            out.append('"' if preserve_strings else " ")
            i += 1
            closed = False
            while i < n:
                c = text[i]
                if c == "\\" and i + 1 < n:
                    if preserve_strings:
                        out.append(c)
                        out.append(text[i + 1])
                    else:
                        out.append("  ")
                    if text[i + 1] == "\n":
                        line += 1
                    i += 2
                    continue
                if c == '"':
                    out.append('"' if preserve_strings else " ")
                    i += 1
                    closed = True
                    break
                if c == "\n":
                    errors.append(f"Unterminated string literal at line {start_line}")
                    line += 1
                    out.append("\n")
                    i += 1
                    closed = True
                    break
                out.append(c if preserve_strings else " ")
                i += 1
            if not closed:
                errors.append(f"Unterminated string literal starting at line {start_line}")
            continue

        if ch == "'" and not preserve_strings:
            if i + 2 < n and text[i + 1] != "\\" and text[i + 2] == "'":
                out.append("   ")
                i += 3
                continue
            if i + 3 < n and text[i + 1] == "\\" and text[i + 3] == "'":
                out.append("    ")
                i += 4
                continue

        if ch == "\n":
            line += 1
        out.append(ch)
        i += 1

    return "".join(out), errors


def strip_mk_comments(text: str) -> str:
    cleaned: list[str] = []
    for raw in text.splitlines():
        s = raw.lstrip()
        if s.startswith("#"):
            cleaned.append("")
        else:
            cleaned.append(raw)
    return "\n".join(cleaned)


def join_mk_continuations(text: str) -> str:
    return re.sub(r"\\\n[ \t]*", " ", strip_mk_comments(text))


def detect_profile(root: Path) -> str:
    if (root / "halcyon_degas.mk").exists():
        return "halcyon-17"
    if (root / "custom_degas.mk").exists():
        return "pixelos-17"

    lineage_mk = root / "lineage_degas.mk"
    lineage_txt = lineage_mk.read_text(encoding="utf-8", errors="replace") if lineage_mk.exists() else ""

    if (root / "evolution.dependencies").exists() or (root / "evox").is_dir():
        return "evox-a17"
    if re.search(r"^\s*(?:EVO_BUILD_TYPE|TARGET_USES_PICO_GAPPS|SURFACE_FLINGER_BOOST)\b", lineage_txt, re.M):
        return "evox-a17"

    if re.search(r"^\s*(?:AXION_MAINTAINER|AXION_PROCESSOR|TARGET_SHIPS_AXION_KERNEL_MODULES)\b", lineage_txt, re.M):
        return "axion-2.9"

    deps_path = root / "lineage.dependencies"
    if deps_path.exists():
        deps_txt = deps_path.read_text(encoding="utf-8", errors="replace")
        if '"lineage-24.0"' in deps_txt:
            return "lineage-24.0"
        if '"lineage-23.2"' in deps_txt:
            return "lineage-23.2"

    degas_xml = root / "degas.xml"
    if degas_xml.exists():
        xml_txt = degas_xml.read_text(encoding="utf-8", errors="replace")
        if 'revision="lineage-24.0"' in xml_txt:
            return "lineage-24.0"
        if 'revision="lineage-23.2"' in xml_txt:
            return "lineage-23.2"

    if (root / "compat/audiotrack/AudioTrackCompat.cpp").exists():
        return "lineage-24.0"

    extract_py = root / "extract-files.py"
    if extract_py.exists():
        ext_txt = extract_py.read_text(encoding="utf-8", errors="replace")
        if any(tok in ext_txt for tok in ("libbase-v34", "libcodec2_hidl@1.2-v34", "libsink_compat", "codec2_compat")):
            return "lineage-24.0"

    if "OS3.0.306" in lineage_txt:
        return "lineage-24.0"
    if "OS3.0.4" in lineage_txt:
        return "lineage-23.2"

    bc = root / "BoardConfig.mk"
    if bc.exists():
        bc_txt = bc.read_text(encoding="utf-8", errors="replace")
        if re.search(r"VENDOR_SECURITY_PATCH\s*:=\s*2026-0[89]|2026-1|2027-", bc_txt):
            return "lineage-24.0"
        if re.search(r"VENDOR_SECURITY_PATCH\s*:=\s*2026-0[1-6]|2025-", bc_txt):
            return "lineage-23.2"

    return "lineage-24.0"


def decode_ged_timer_margin(val: int) -> int:
    margin = val & 0xFF
    return max(5, min(99, margin))


class TreeValidator:
    def __init__(
        self,
        root: Path,
        *,
        profile: str = "auto",
        strict: bool = False,
        official: bool = False,
    ) -> None:
        self.root = root.resolve()
        self.profile = detect_profile(self.root) if profile == "auto" else profile
        if self.profile not in PROFILES:
            raise ValueError(f"Unsupported profile: {self.profile}")
        self.strict = strict
        self.official = official

        self.errors: list[dict[str, str]] = []
        self.warnings: list[dict[str, str]] = []
        self.stage_stats: dict[str, dict[str, int]] = {
            name: {"errors": 0, "warnings": 0} for name in STAGE_NAMES
        }
        self._current_stage: str = STAGE_NAMES[0]

        self.xml_cache: dict[Path, ET.Element] = {}
        self.json_cache: dict[Path, Any] = {}
        self.props_by_file: dict[str, dict[str, tuple[int, str]]] = {}
        self._props_loaded = False

    def err(self, check: str, path: str, msg: str) -> None:
        self.errors.append(
            {"stage": self._current_stage, "check": check, "path": path, "message": msg}
        )
        self.stage_stats[self._current_stage]["errors"] += 1

    def warn(self, check: str, path: str, msg: str) -> None:
        self.warnings.append(
            {"stage": self._current_stage, "check": check, "path": path, "message": msg}
        )
        self.stage_stats[self._current_stage]["warnings"] += 1

    def rel(self, path: Path) -> str:
        try:
            return path.resolve().relative_to(self.root).as_posix()
        except ValueError:
            return path.as_posix()

    def iter_files(self, pattern: str = "*") -> list[Path]:
        results: list[Path] = []
        for path in sorted(self.root.rglob(pattern)):
            if any(part in (".git", "__pycache__") for part in path.parts):
                continue
            if path.is_file():
                results.append(path)
        return results

    def is_self_tool(self, path: Path) -> bool:
        rel = self.rel(path)
        return rel == "tools/validate-tree.py" or rel.startswith("tools/tests/")

    def read_text(self, path: Path) -> str:
        return path.read_text(encoding="utf-8", errors="replace")

    def get_product_makefile(self) -> Path | None:
        preferred = {
            "halcyon-17": ["halcyon_degas.mk"],
            "pixelos-17": ["custom_degas.mk", "pixelos_degas.mk"],
            "evox-a17": ["lineage_degas.mk", "evolution_degas.mk"],
            "axion-2.9": ["lineage_degas.mk", "axion_degas.mk"],
            "lineage-23.2": ["lineage_degas.mk"],
            "lineage-24.0": ["lineage_degas.mk"],
        }.get(self.profile, ["lineage_degas.mk"])
        for fname in preferred:
            p = self.root / fname
            if p.exists():
                return p
        for fname in ("lineage_degas.mk", "custom_degas.mk", "halcyon_degas.mk"):
            p = self.root / fname
            if p.exists():
                return p
        return None

    def load_props(self) -> None:
        if self._props_loaded:
            return
        self._props_loaded = True
        for fname in ("vendor.prop", "odm.prop", "product.prop", "system_ext.prop"):
            path = self.root / fname
            if not path.exists():
                continue
            seen: dict[str, tuple[int, str]] = {}
            for lineno, raw in enumerate(self.read_text(path).splitlines(), 1):
                if raw != raw.rstrip(" \t"):
                    self.err("props", f"{fname}:{lineno}", "Trailing whitespace")
                line = raw.strip()
                if not line or line.startswith("#"):
                    continue
                if "=" not in line:
                    self.err("props", f"{fname}:{lineno}", f"Malformed prop line: {line!r}")
                    continue
                key, val = line.split("=", 1)
                if key in seen:
                    self.err("props", f"{fname}:{lineno}", f"Duplicate property {key!r}")
                seen[key] = (lineno, val)
            self.props_by_file[fname] = seen

    def find_prop(self, key: str) -> list[tuple[str, int, str]]:
        self.load_props()
        hits: list[tuple[str, int, str]] = []
        for fname, pmap in self.props_by_file.items():
            if key in pmap:
                lineno, val = pmap[key]
                hits.append((fname, lineno, val))
        return hits

    def _load_json_strict(self, path: Path) -> Any:
        def hook(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
            out: dict[str, Any] = {}
            for k, v in pairs:
                if k in out:
                    self.err("json", self.rel(path), f"Duplicate JSON key: {k!r}")
                out[k] = v
            return out

        try:
            with path.open(encoding="utf-8") as fh:
                return json.load(fh, object_pairs_hook=hook)
        except Exception as exc:
            self.err("json", self.rel(path), f"Invalid JSON: {exc}")
            return None

    def stage01_syntax(self) -> None:
        for path in self.iter_files("*.xml"):
            try:
                tree = ET.parse(path)
            except Exception as exc:
                self.err("xml", self.rel(path), f"XML parse error: {exc}")
                continue

            root_el = tree.getroot()
            self.xml_cache[path.resolve()] = root_el

            if root_el.tag == "resources":
                seen_res: set[tuple[str, str]] = set()
                for child in root_el:
                    name = child.attrib.get("name")
                    if not name:
                        continue
                    key = (child.attrib.get("type", child.tag), name)
                    if key in seen_res:
                        self.err("xml", self.rel(path), f"Duplicate resource {key[0]}/{key[1]}")
                    seen_res.add(key)

        self._check_carrier_config_xml()

        json_targets = list(self.iter_files("*.json"))
        for dep in sorted(self.root.glob("*.dependencies")):
            if dep.is_file() and dep not in json_targets:
                json_targets.append(dep)
        for path in sorted(set(json_targets)):
            parsed = self._load_json_strict(path)
            if parsed is not None:
                self.json_cache[path.resolve()] = parsed

        for path in self.iter_files("*.py"):
            try:
                ast.parse(self.read_text(path), filename=self.rel(path))
            except SyntaxError as exc:
                self.err("python", f"{self.rel(path)}:{exc.lineno or 1}", f"Python syntax error: {exc.msg}")

        bash_bin = shutil.which("bash")
        if bash_bin:
            for path in self.iter_files("*.sh"):
                proc = subprocess.run(
                    [bash_bin, "-n", str(path)],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                if proc.returncode != 0:
                    detail = (proc.stderr or proc.stdout).strip().splitlines()
                    msg = detail[0] if detail else f"bash -n exited {proc.returncode}"
                    self.err("shell", self.rel(path), f"Shell syntax error: {msg}")

        module_names: dict[str, str] = {}
        for path in self.iter_files("*.bp"):
            text = self.read_text(path)
            no_comments, quote_errs = strip_c_comments(text, preserve_strings=True)
            for qe in quote_errs:
                self.err("soong", self.rel(path), qe)

            no_strings, _ = strip_c_comments(text, preserve_strings=False)
            self._check_balanced_delimiters(path, no_strings, "soong")

            for mod_name in self._extract_soong_top_level_names(no_comments):
                if mod_name in module_names:
                    self.err(
                        "soong",
                        self.rel(path),
                        f"Duplicate Soong module name {mod_name!r} (also in {module_names[mod_name]})",
                    )
                else:
                    module_names[mod_name] = self.rel(path)

            for field in ("src", "srcs", "init_rc", "vintf_fragments"):
                for ref in self._extract_soong_field_strings(no_comments, field):
                    if not ref or ref.startswith(":") or "$(" in ref:
                        continue
                    if any(glob_ch in ref for glob_ch in ("*", "?", "[")):
                        if not any(path.parent.glob(ref)):
                            self.err("soong", self.rel(path), f"Glob {field} pattern {ref!r} matches zero files")
                    else:
                        if not (path.parent / ref).exists():
                            self.err("soong", self.rel(path), f"Missing {field} path {ref!r}")

    def _check_balanced_delimiters(self, path: Path, stripped: str, check: str) -> None:
        stack: list[str] = []
        pairs = {"{": "}", "[": "]", "(": ")"}
        closing = {"}": "{", "]": "[", ")": "("}
        for ch in stripped:
            if ch in pairs:
                stack.append(ch)
            elif ch in closing:
                if not stack or stack[-1] != closing[ch]:
                    self.err(check, self.rel(path), f"Unbalanced delimiter {ch!r}")
                    return
                stack.pop()
        if stack:
            self.err(check, self.rel(path), f"Unclosed delimiter(s): {''.join(stack)!r}")

    def _extract_soong_top_level_names(self, no_comments: str) -> list[str]:
        names: list[str] = []
        depth = 0
        i = 0
        n = len(no_comments)
        name_re = re.compile(r'\bname\s*:\s*"([^"]+)"')
        while i < n:
            ch = no_comments[i]
            if ch == '"':
                i += 1
                while i < n:
                    if no_comments[i] == "\\" and i + 1 < n:
                        i += 2
                        continue
                    if no_comments[i] == '"':
                        i += 1
                        break
                    i += 1
                continue
            if ch == "{":
                depth += 1
                i += 1
                continue
            if ch == "}":
                depth = max(0, depth - 1)
                i += 1
                continue
            if depth == 1 and no_comments[i : i + 4] == "name":
                if i == 0 or not (no_comments[i - 1].isalnum() or no_comments[i - 1] == "_"):
                    m = name_re.match(no_comments, i)
                    if m:
                        names.append(m.group(1))
                        i = m.end()
                        continue
            i += 1
        return names

    def _extract_soong_field_strings(self, no_comments: str, field: str) -> list[str]:
        refs: list[str] = []
        for m in re.finditer(rf'\b{field}\s*:\s*"([^"]+)"', no_comments):
            refs.append(m.group(1))
        for m in re.finditer(rf"\b{field}\s*:\s*\[([^\]]*)\]", no_comments, re.S):
            for sm in re.finditer(r'"([^"]+)"', m.group(1)):
                refs.append(sm.group(1))
        return refs

    def _check_carrier_config_xml(self) -> None:
        path = self.root / "overlay/DegasCarrierConfigOverlay/res/xml/vendor.xml"
        root_el = self.xml_cache.get(path.resolve())
        if root_el is None:
            return
        valid_tags = {"boolean", "int", "long", "double", "string", "string-array", "int-array", "pbundle_as_map"}
        seen_blocks: set[tuple[tuple[str, str], ...]] = set()
        for cc in root_el.findall("carrier_config"):
            attrs = cc.attrib
            mcc = attrs.get("mcc")
            mnc = attrs.get("mnc")
            gid1 = attrs.get("gid1")
            if mcc is not None and not re.fullmatch(r"\d{3}", mcc):
                self.err("carrierconfig", self.rel(path), f"Invalid mcc={mcc!r}")
            if mnc is not None and not re.fullmatch(r"\d{2,3}", mnc):
                self.err("carrierconfig", self.rel(path), f"Invalid mnc={mnc!r} (must be 2-3 digits, no commas)")
            if gid1 is not None and gid1.upper().startswith("0X"):
                self.err("carrierconfig", self.rel(path), f"Unsupported 0X prefix in gid1={gid1!r}")

            block_key = tuple(sorted(attrs.items()))
            if block_key in seen_blocks:
                self.warn("carrierconfig", self.rel(path), f"Duplicate carrier_config block {dict(attrs)}")
            seen_blocks.add(block_key)

            for child in cc:
                if child.tag not in valid_tags:
                    self.err("carrierconfig", self.rel(path), f"Invalid carrier_config element <{child.tag}> in {dict(attrs)}")
                if child.tag in ("boolean", "int", "string"):
                    if "name" not in child.attrib or "value" not in child.attrib:
                        self.err(
                            "carrierconfig",
                            self.rel(path),
                            f"Missing name/value on <{child.tag} {child.attrib}> in {dict(attrs)}",
                        )
                if (
                    child.tag == "int"
                    and child.attrib.get("name", "").startswith("carrier_default_wfc_ims")
                    and child.attrib.get("value") not in ("0", "1", "2")
                ):
                    self.err(
                        "carrierconfig",
                        self.rel(path),
                        f"Invalid AOSP WFC mode {child.attrib.get('value')!r} in {dict(attrs)}",
                    )

    def stage02_ota_firmware(self) -> None:
        ext_py = self.root / "extract-files.py"
        if ext_py.exists():
            txt = self.read_text(ext_py)
            if re.search(r"add_firmware_proprietary_file\s*=\s*True\b", txt):
                self.err(
                    "ota",
                    self.rel(ext_py),
                    "add_firmware_proprietary_file=True arms brickable firmware OTA extraction; must be False",
                )
            elif not re.search(r"add_firmware_proprietary_file\s*=\s*False\b", txt):
                self.err(
                    "ota",
                    self.rel(ext_py),
                    "extract-files.py must explicitly set add_firmware_proprietary_file=False",
                )

        fw_txt = self.root / "proprietary-firmware.txt"
        if fw_txt.exists():
            for lineno, raw in enumerate(self.read_text(fw_txt).splitlines(), 1):
                line = raw.strip()
                if not line or line.startswith("#"):
                    continue
                img_token = line.split("|", 1)[0].split(";", 1)[0].strip()
                stem = img_token[:-4] if img_token.endswith(".img") else img_token
                if stem in FORBIDDEN_FIRMWARE_IMAGES:
                    self.err(
                        "ota",
                        f"{self.rel(fw_txt)}:{lineno}",
                        f"Forbidden brickable firmware image {img_token!r} in proprietary-firmware.txt",
                    )

        bc = self.root / "BoardConfig.mk"
        if bc.exists():
            bc_joined = join_mk_continuations(self.read_text(bc))
            has_prebuilt_dtbo = bool(
                re.search(r"^\s*BOARD_PREBUILT_DTBOIMAGE\s*[:?]?=\s*\S+", bc_joined, re.M)
            )
            forbidden_ota = set(FORBIDDEN_OTA_PARTITIONS)
            if not has_prebuilt_dtbo:
                forbidden_ota.add("dtbo")

            for m in re.finditer(r"^\s*AB_OTA_PARTITIONS\s*\+?=\s*(.+)$", bc_joined, re.M):
                tokens = set(re.findall(r"[a-zA-Z0-9_]+", m.group(1)))
                bad = sorted(tokens & forbidden_ota)
                if bad:
                    self.err(
                        "ota",
                        self.rel(bc),
                        f"Forbidden firmware partitions in AB_OTA_PARTITIONS: {bad}",
                    )

            for flag in (
                "BOARD_DO_NOT_STRIP_VENDOR_MODULES",
                "BOARD_DO_NOT_STRIP_VENDOR_RAMDISK_MODULES",
            ):
                if not re.search(rf"^\s*{flag}\s*[:?]?=\s*true\b", bc_joined, re.M):
                    self.err("ota", self.rel(bc), f"Missing required {flag} := true (preserves .ko PKCS#7 signatures)")

        dev_mk = self.root / "device.mk"
        if dev_mk.exists():
            dev_joined = join_mk_continuations(self.read_text(dev_mk))
            for pkg in ("checkpoint_gc", "e2fsck.vendor_ramdisk", "fsck.f2fs.vendor_ramdisk"):
                if not re.search(rf"(?<![A-Za-z0-9_.-]){re.escape(pkg)}(?![A-Za-z0-9_.-])", dev_joined):
                    self.err("ota", self.rel(dev_mk), f"Missing required OTA/ramdisk package {pkg!r}")

        fstab_candidates: list[Path] = []
        for fstab_dir in (self.root / "init", self.root / "rootdir/etc"):
            if fstab_dir.is_dir():
                fstab_candidates.extend(sorted(p for p in fstab_dir.glob("fstab.*") if p.is_file()))
        for fpath in fstab_candidates:
            for lineno, raw in enumerate(self.read_text(fpath).splitlines(), 1):
                line = raw.strip()
                if not line or line.startswith("#"):
                    continue
                cols = line.split()
                if len(cols) != 5:
                    self.err("fstab", f"{self.rel(fpath)}:{lineno}", f"Expected 5 columns, got {len(cols)}")
                    continue
                src_name = Path(cols[0]).name
                mnt_name = Path(cols[1]).name
                fs_mgr_flags = {f.split("=", 1)[0] for f in cols[4].split(",")}
                if (src_name in FACTORY_PARTITIONS or mnt_name in FACTORY_PARTITIONS) and (
                    "formattable" in fs_mgr_flags
                ):
                    self.err(
                        "ota",
                        f"{self.rel(fpath)}:{lineno}",
                        f"Factory partition {cols[1]!r} ({cols[0]}) must NOT set 'formattable'",
                    )

    def stage03_board_device(self) -> None:
        bc = self.root / "BoardConfig.mk"
        dev_mk = self.root / "device.mk"
        prod_mk = self.get_product_makefile()

        if bc.exists():
            bc_clean = strip_mk_comments(self.read_text(bc))
            bc_joined = join_mk_continuations(self.read_text(bc))

            m_cpu = re.search(r"^\s*TARGET_CPU_VARIANT\s*[:?]?=\s*(\S+)", bc_clean, re.M)
            if not m_cpu or m_cpu.group(1) != "generic":
                found = m_cpu.group(1) if m_cpu else "<unset>"
                self.err(
                    "board",
                    self.rel(bc),
                    f"TARGET_CPU_VARIANT must be 'generic' on MT6897 (found {found!r}; do not use cortex-a55)",
                )

            for board_var in ("BOOT_SECURITY_PATCH", "VENDOR_SECURITY_PATCH", "ENABLE_VENDOR_RIL_SERVICE"):
                if not re.search(rf"^\s*{board_var}\s*[:?]?=", bc_clean, re.M):
                    self.err("board", self.rel(bc), f"{board_var} must be defined in BoardConfig.mk")

            if re.search(r"^\s*BOARD_SEPOLICY_DIRS\b", bc_clean, re.M):
                self.err("board", self.rel(bc), "Deprecated BOARD_SEPOLICY_DIRS found; use BOARD_VENDOR_SEPOLICY_DIRS")
            if not re.search(r"^\s*BOARD_VENDOR_SEPOLICY_DIRS\b", bc_clean, re.M):
                self.err("board", self.rel(bc), "Missing BOARD_VENDOR_SEPOLICY_DIRS in BoardConfig.mk")

            if re.search(r"^\s*PRODUCT_FS_COMPRESSION\b", bc_clean, re.M):
                self.err("board", self.rel(bc), "Misplaced PRODUCT_FS_COMPRESSION in BoardConfig.mk; remove it")

            for dead_wifi in DEAD_HIDL_WIFI_FLAGS:
                if re.search(rf"^\s*{dead_wifi}\b", bc_clean, re.M):
                    self.err("board", self.rel(bc), f"Dead HIDL Wi-Fi flag {dead_wifi} must be removed")

            _ = bc_joined

        if dev_mk.exists():
            dev_clean = strip_mk_comments(self.read_text(dev_mk))
            for misplaced in (
                "BOOT_SECURITY_PATCH",
                "INIT_BOOT_SECURITY_PATCH",
                "VENDOR_SECURITY_PATCH",
                "ENABLE_VENDOR_RIL_SERVICE",
            ):
                if re.search(rf"^\s*{misplaced}\s*[:?]?=", dev_clean, re.M):
                    self.err("board", self.rel(dev_mk), f"{misplaced} belongs in BoardConfig.mk, not device.mk")
            if re.search(r"^\s*PRODUCT_FS_COMPRESSION\b", dev_clean, re.M):
                self.err("board", self.rel(dev_mk), "Dead PRODUCT_FS_COMPRESSION must be removed")

        for mk_path in sorted(self.root.glob("*.mk")):
            for lineno, raw in enumerate(self.read_text(mk_path).splitlines(), 1):
                line = raw.strip()
                if not line or line.startswith("#"):
                    continue
                m_bb = re.match(r"^(BUILD_BROKEN_[A-Z0-9_]+)\s*[:?]?=", line)
                if m_bb:
                    msg = f"Forbidden {m_bb.group(1)} workaround flag"
                    if self.official or self.strict:
                        self.err("board", f"{self.rel(mk_path)}:{lineno}", msg)
                    else:
                        self.warn("board", f"{self.rel(mk_path)}:{lineno}", msg)
                if re.match(r"^TARGET_DISABLE_EPPE\s*[:?]?=\s*true\b", line):
                    msg = "Forbidden TARGET_DISABLE_EPPE := true workaround flag"
                    if self.official or self.strict:
                        self.err("board", f"{self.rel(mk_path)}:{lineno}", msg)
                    else:
                        self.warn("board", f"{self.rel(mk_path)}:{lineno}", msg)

        ap_mk = self.root / "AndroidProducts.mk"
        if ap_mk.exists():
            ap_joined = join_mk_continuations(self.read_text(ap_mk))
            for m in re.finditer(r"\$\(LOCAL_DIR\)/([A-Za-z0-9_./-]+\.mk)", ap_joined):
                target = self.root / m.group(1)
                if not target.exists():
                    self.err("board", self.rel(ap_mk), f"PRODUCT_MAKEFILES references missing {m.group(1)!r}")

        if prod_mk is not None:
            lines = self.read_text(prod_mk).splitlines()
            if self.profile == "axion-2.9":
                maint_line: int | None = None
                maint_val: str | None = None
                common_line: int | None = None
                for idx, raw in enumerate(lines, 1):
                    s = raw.strip()
                    if not s or s.startswith("#"):
                        continue
                    m_m = re.match(r"^AXION_MAINTAINER\s*[:?]?=\s*(.+)$", s)
                    if m_m and maint_line is None:
                        maint_line = idx
                        maint_val = m_m.group(1).strip()
                    if "common_full_phone.mk" in s and "inherit-product" in s and common_line is None:
                        common_line = idx
                if maint_line is None:
                    self.err("board", self.rel(prod_mk), "AXION_MAINTAINER must be set on axion-2.9")
                else:
                    if common_line is not None and maint_line > common_line:
                        self.err(
                            "board",
                            f"{self.rel(prod_mk)}:{maint_line}",
                            f"AXION_MAINTAINER (line {maint_line}) must be set BEFORE common_full_phone.mk (line {common_line})",
                        )
                    if self.official and maint_val is not None:
                        if not re.fullmatch(r"[A-Za-z0-9_.-]+", maint_val) or "Maintained_by_" in maint_val or "@" in maint_val:
                            self.err(
                                "board",
                                f"{self.rel(prod_mk)}:{maint_line}",
                                f"AXION_MAINTAINER={maint_val!r} must be a clean official handle (e.g. 'saiquer')",
                            )

            if self.profile in GMS_ORDER_PROFILES:
                gms_line: int | None = None
                dev_inherit_line: int | None = None
                for idx, raw in enumerate(lines, 1):
                    s = raw.strip()
                    if not s or s.startswith("#"):
                        continue
                    if re.match(r"^WITH_GMS\s*[:?]?=\s*true\b", s) and gms_line is None:
                        gms_line = idx
                    if "inherit-product" in s and re.search(r"(?:\$\(LOCAL_PATH\)|\$\(DEVICE_PATH\)|device/xiaomi/degas)/device\.mk", s):
                        if dev_inherit_line is None:
                            dev_inherit_line = idx
                if gms_line is None:
                    self.err("board", self.rel(prod_mk), f"WITH_GMS := true must be set on {self.profile}")
                elif dev_inherit_line is not None and gms_line > dev_inherit_line:
                    self.err(
                        "board",
                        f"{self.rel(prod_mk)}:{gms_line}",
                        f"WITH_GMS := true (line {gms_line}) must be set BEFORE inherit-product device.mk (line {dev_inherit_line})",
                    )

    def stage04_binary_private(self) -> None:
        for path in self.iter_files("*"):
            rel = self.rel(path)
            if rel == "configs/thermal-nolimits.conf" or path.name == "thermal-nolimits.conf":
                self.err(
                    "binary",
                    rel,
                    "Checked-in encrypted thermal-nolimits.conf binary is forbidden; generate via extract-files.py",
                )
            try:
                with path.open("rb") as fh:
                    magic = fh.read(4)
            except OSError:
                continue
            if magic == b"\x7fELF":
                self.err("binary", rel, "Checked-in ELF binary is forbidden inside device tree")

        degas_full = self.root / "axion/degas-full.xml"
        if degas_full.exists():
            self.err("private_leak", self.rel(degas_full), "Private manifest axion/degas-full.xml must be removed")

        text_exts = {".xml", ".dependencies", ".md", ".mk", ".sh", ".json", ".txt", ".py"}
        for path in self.iter_files("*"):
            if self.is_self_tool(path):
                continue
            if path.suffix not in text_exts and not path.name.startswith("README"):
                continue
            txt = self.read_text(path)
            rel = self.rel(path)
            for needle, desc in PRIVATE_LEAK_PATTERNS:
                if needle in txt:
                    self.err("private_leak", rel, f"Private URL/manifest leak ({desc}): {needle!r}")

            if self.official:
                for pat, desc in OFFICIAL_FORBIDDEN_PATTERNS:
                    m = re.search(pat, txt, re.I | re.M)
                    if m:
                        self.err("official", rel, f"Official policy violation ({desc}): {m.group(0).strip()!r}")

        for dep in sorted(self.root.glob("*.dependencies")):
            data = self.json_cache.get(dep.resolve())
            if data is None:
                continue
            if not isinstance(data, list):
                self.err("deps", self.rel(dep), "Dependencies file must be a JSON array")
                continue
            for idx, entry in enumerate(data):
                if not isinstance(entry, dict):
                    self.err("deps", self.rel(dep), f"Entry {idx} must be a JSON object")
                    continue
                for req_key in ("repository", "target_path"):
                    if not entry.get(req_key):
                        self.err("deps", self.rel(dep), f"Entry {idx} missing required {req_key!r}")
                remote = entry.get("remote", "")
                if dep.name == "lineage.dependencies" and remote in ("mt6897-degas", "saintysai"):
                    msg = (
                        f"Entry {idx} ({entry.get('repository')}) uses unsupported roomservice remote {remote!r}; "
                        "LineageOS/AxionOS roomservice.py ignores custom non-aosp remotes"
                    )
                    if self.official or self.strict:
                        self.err("deps", self.rel(dep), msg)
                    else:
                        self.warn("deps", self.rel(dep), msg)

        manifest_candidates: list[Path] = []
        if (self.root / "degas.xml").exists():
            manifest_candidates.append(self.root / "degas.xml")
        for sub in ("axion", "evox", "pixelos", "halcyon"):
            sub_dir = self.root / sub
            if sub_dir.is_dir():
                manifest_candidates.extend(sorted(sub_dir.glob("*.xml")))
        for mpath in manifest_candidates:
            root_el = self.xml_cache.get(mpath.resolve())
            if root_el is None:
                continue
            if root_el.tag != "manifest":
                self.err("manifest", self.rel(mpath), f"Expected <manifest> root tag, got <{root_el.tag}>")
                continue
            for proj in root_el.findall("project"):
                if not proj.attrib.get("path") or not proj.attrib.get("name"):
                    self.err("manifest", self.rel(mpath), f"Malformed <project> missing path/name: {proj.attrib}")

    def stage05_selinux(self) -> None:
        se_dir = self.root / "sepolicy"
        if not se_dir.exists():
            return

        for rel_forbidden, reason in (
            ("sepolicy/private/keystore.te", "neverallow violation (keystore access to adb/shell_data_file)"),
            ("sepolicy/private/audioserver.te", "neverallow violation (audioserver access to unlabeled:file)"),
            ("sepolicy/vendor/seapp_contexts", "seapp_contexts must live under sepolicy/private/, never sepolicy/vendor/"),
        ):
            if (self.root / rel_forbidden).exists():
                self.err("selinux", rel_forbidden, f"Forbidden SELinux file present: {reason}")

        macro_semi_re = re.compile(r"^\s*[a-z][a-z0-9_]*\([^)]*\)\s*;")
        sysfs_write_re = re.compile(
            r"^\s*allow\b.*\bsysfs:file\b.*(?:\bwrite\b|\bappend\b|\brw_file_perms\b|\bw_file_perms\b|\bcreate_file_perms\b)"
        )
        forbidden_te_rules = (
            (re.compile(r"\bexecmem\b"), "Forbidden 'execmem' permission (neverallow / W^X violation)"),
            (re.compile(r"\badb_data_file\b"), "Forbidden 'adb_data_file' rule (neverallow violation)"),
            (re.compile(r"\bshell_data_file\b"), "Forbidden 'shell_data_file' rule (neverallow violation)"),
            (re.compile(r"\bunlabeled:file\b"), "Forbidden 'unlabeled:file' rule (label the path instead)"),
            (re.compile(r"\bsys_boot\b"), "Forbidden 'sys_boot' capability"),
            (sysfs_write_re, "Forbidden generic 'sysfs:file' write rule (label specific sysfs node via genfscon)"),
        )
        for path in sorted(se_dir.rglob("*.te")):
            if ".git" in path.parts:
                continue
            for lineno, raw in enumerate(self.read_text(path).splitlines(), 1):
                line = raw.split("#", 1)[0].strip()
                if not line:
                    continue
                if macro_semi_re.match(line):
                    self.err("selinux", f"{self.rel(path)}:{lineno}", "Stray trailing semicolon on SELinux macro")
                for rx, msg in forbidden_te_rules:
                    if rx.search(line):
                        self.err("selinux", f"{self.rel(path)}:{lineno}", msg)

        for seapp in sorted(se_dir.rglob("seapp_contexts")):
            for lineno, raw in enumerate(self.read_text(seapp).splitlines(), 1):
                line = raw.split("#", 1)[0].strip()
                if not line:
                    continue
                if re.search(r"\blevelFrom=all\b", line):
                    self.err(
                        "selinux",
                        f"{self.rel(seapp)}:{lineno}",
                        "Forbidden 'levelFrom=all' in seapp_contexts (use dedicated domain / levelFrom=none)",
                    )

        seen_genfs: dict[tuple[str, str], str] = {}
        for genfs in sorted(se_dir.rglob("genfs_contexts")):
            for lineno, raw in enumerate(self.read_text(genfs).splitlines(), 1):
                line = raw.split("#", 1)[0].strip()
                if not line:
                    continue
                parts = line.split()
                if parts[0] != "genfscon" or len(parts) not in (4, 5):
                    self.err("selinux", f"{self.rel(genfs)}:{lineno}", f"Malformed genfscon line: {line!r}")
                    continue
                key = (parts[1], parts[2])
                loc = f"{self.rel(genfs)}:{lineno}"
                if key in seen_genfs:
                    self.err(
                        "selinux",
                        loc,
                        f"Duplicate genfscon {key[0]} {key[1]} (already defined at {seen_genfs[key]})",
                    )
                else:
                    seen_genfs[key] = loc

        for fc in sorted(se_dir.rglob("file_contexts")):
            for lineno, raw in enumerate(self.read_text(fc).splitlines(), 1):
                line = raw.split("#", 1)[0].strip()
                if not line:
                    continue
                pattern = line.split()[0]
                if "/bin/" in pattern and re.search(r"(?<!\\)\.(?!\*|\+|\?)", pattern):
                    self.warn(
                        "selinux",
                        f"{self.rel(fc)}:{lineno}",
                        f"Unescaped dot in binary file_contexts regex: {pattern}",
                    )

    def _parse_aidl_max_version(self, ver_text: str) -> int | None:
        text = ver_text.strip()
        if not text:
            return None
        if "-" in text:
            parts = text.split("-", 1)
            if parts[1].strip().isdigit():
                return int(parts[1].strip())
        if text.isdigit():
            return int(text)
        return None

    def _check_vintf_duplicate_hals(self) -> None:
        vintf_files: list[Path] = []
        manifest_path = self.root / "manifest.xml"
        if manifest_path.exists():
            vintf_files.append(manifest_path)
        vintf_dir = self.root / "configs/vintf"
        if vintf_dir.is_dir():
            vintf_files.extend(sorted(vintf_dir.glob("*.xml")))

        seen_manifest_hals: dict[tuple[str, str], str] = {}
        for vpath in vintf_files:
            el = self.xml_cache.get(vpath.resolve())
            if el is None:
                continue
            rel = self.rel(vpath)
            seen_local: set[tuple[str, str]] = set()
            for hal in el.findall("hal"):
                hname = (hal.findtext("name") or "").strip()
                fmt = hal.attrib.get("format", "").strip()
                if not hname:
                    continue
                key = (hname, fmt)
                if key in seen_local:
                    self.err(
                        "vintf",
                        rel,
                        f"Duplicate <hal> declaration {hname!r} (format={fmt!r})",
                    )
                    continue
                seen_local.add(key)
                if el.tag == "manifest":
                    if key in seen_manifest_hals:
                        self.err(
                            "vintf",
                            rel,
                            f"Duplicate <hal> declaration {hname!r} (format={fmt!r}) already declared in {seen_manifest_hals[key]}",
                        )
                    else:
                        seen_manifest_hals[key] = rel

    def stage06_vintf_aidl(self) -> None:
        manifest_path = self.root / "manifest.xml"
        if not manifest_path.exists():
            self.err("vintf", "manifest.xml", "Missing device VINTF manifest.xml")
        else:
            m_el = self.xml_cache.get(manifest_path.resolve())
            if m_el is not None:
                if m_el.tag != "manifest":
                    self.err("vintf", "manifest.xml", f"Expected <manifest>, got <{m_el.tag}>")
                if m_el.attrib.get("target-level") != "8":
                    self.err(
                        "vintf",
                        "manifest.xml",
                        f"manifest.xml target-level must be '8' for degas stock FCM-8 vendor HALs (got {m_el.attrib.get('target-level')!r})",
                    )
                for hal in m_el.findall("hal"):
                    fmt = hal.attrib.get("format", "")
                    hname = (hal.findtext("name") or "").strip()
                    ver_el = hal.find("version")
                    if fmt == "aidl":
                        if ver_el is None or not (ver_el.text or "").strip():
                            self.err(
                                "vintf",
                                "manifest.xml",
                                f"Implicit-version AIDL HAL {hname!r} is missing explicit <version>",
                            )
                        else:
                            max_ver = self._parse_aidl_max_version(ver_el.text or "")
                            if hname == "vendor.mediatek.hardware.pq_aidl" and (max_ver is None or max_ver < 7):
                                self.err(
                                    "vintf",
                                    "manifest.xml",
                                    f"vendor.mediatek.hardware.pq_aidl version must be >= 7 (got {ver_el.text!r})",
                                )
                            if hname == "android.hardware.soundtrigger3" and max_ver != 1:
                                self.err(
                                    "vintf",
                                    "manifest.xml",
                                    f"android.hardware.soundtrigger3 version must be == 1 (got {ver_el.text!r})",
                                )

        audio_bp = self.root / "audio/Android.bp"
        if audio_bp.exists():
            abp_txt = self.read_text(audio_bp)
            if "android.hardware.soundtrigger3-V3-ndk" in abp_txt:
                self.err("vintf", self.rel(audio_bp), "soundtrigger3 must use V1-ndk, not V3-ndk")
        ext_py = self.root / "extract-files.py"
        if ext_py.exists():
            if "android.hardware.soundtrigger3-V3-ndk" in self.read_text(ext_py):
                self.err("vintf", self.rel(ext_py), "extract-files.py must not rewrite soundtrigger3 to V3-ndk")

        fcm_candidates = [
            self.root / "framework_compatibility_matrix.xml",
            self.root / "configs/vintf/degas_framework_compatibility_matrix.xml",
            self.root / "configs/vintf/framework_compatibility_matrix.xml",
        ]
        fcm_found = [p for p in fcm_candidates if p.exists()]
        if not fcm_found:
            self.err(
                "vintf",
                "framework_compatibility_matrix.xml",
                "Missing framework compatibility matrix XML (framework_compatibility_matrix.xml or configs/vintf/degas_framework_compatibility_matrix.xml)",
            )
        for fcm in fcm_found:
            el = self.xml_cache.get(fcm.resolve())
            if el is not None:
                if el.tag != "compatibility-matrix" or el.attrib.get("type") != "framework":
                    self.err("vintf", self.rel(fcm), "Framework compatibility matrix must be <compatibility-matrix type=\"framework\">")
                for hal in el.findall("hal"):
                    if hal.attrib.get("format") == "aidl":
                        hname = (hal.findtext("name") or "").strip()
                        ver_el = hal.find("version")
                        if ver_el is None or not (ver_el.text or "").strip():
                            self.err("vintf", self.rel(fcm), f"AIDL HAL {hname!r} missing <version>")

        dm_candidates = [
            self.root / "compatibility_matrix.xml",
            self.root / "configs/vintf/compatibility_matrix.xml",
        ]
        dm_found = [p for p in dm_candidates if p.exists()]
        if not dm_found:
            self.err("vintf", "compatibility_matrix.xml", "Missing device compatibility_matrix.xml")
        for dm in dm_found:
            el = self.xml_cache.get(dm.resolve())
            if el is not None and (el.tag != "compatibility-matrix" or el.attrib.get("type") != "device"):
                self.err("vintf", self.rel(dm), "Device matrix must be <compatibility-matrix type=\"device\">")

        tf_path = self.root / "configs/vintf/touchfeature.xml"
        if not tf_path.exists():
            self.err("vintf", "configs/vintf/touchfeature.xml", "Missing ODM touchfeature VINTF fragment")
        else:
            tf_el = self.xml_cache.get(tf_path.resolve())
            if tf_el is not None:
                if tf_el.tag != "manifest":
                    self.err("vintf", self.rel(tf_path), f"Expected <manifest>, got <{tf_el.tag}>")
                has_tf = False
                for hal in tf_el.findall("hal"):
                    hname = (hal.findtext("name") or "").strip()
                    if hname == "vendor.xiaomi.hw.touchfeature":
                        has_tf = True
                    if hal.attrib.get("format") == "aidl":
                        ver_el = hal.find("version")
                        if ver_el is None or not (ver_el.text or "").strip():
                            self.err("vintf", self.rel(tf_path), f"AIDL HAL {hname!r} missing explicit <version>")
                if not has_tf:
                    self.err("vintf", self.rel(tf_path), "touchfeature.xml must declare vendor.xiaomi.hw.touchfeature")

        bc = self.root / "BoardConfig.mk"
        if bc.exists():
            bc_clean = strip_mk_comments(self.read_text(bc))
            bc_joined = join_mk_continuations(self.read_text(bc))
            if re.search(r"^\s*DEVICE_FRAMEWORK_COMPATIBILITY_MATRIX_FILE\s*:=", bc_clean, re.M):
                self.err(
                    "vintf",
                    self.rel(bc),
                    "Use DEVICE_FRAMEWORK_COMPATIBILITY_MATRIX_FILE += (not :=) to avoid clobbering ROM FCMs",
                )
            elif not re.search(r"^\s*DEVICE_FRAMEWORK_COMPATIBILITY_MATRIX_FILE\s*\+=", bc_clean, re.M):
                self.err("vintf", self.rel(bc), "Missing DEVICE_FRAMEWORK_COMPATIBILITY_MATRIX_FILE += declaration")

            if not re.search(r"^\s*DEVICE_MATRIX_FILE\s*[:+?]?=", bc_clean, re.M):
                self.err("vintf", self.rel(bc), "Missing DEVICE_MATRIX_FILE declaration")

            odm_matches = re.findall(r"^\s*ODM_MANIFEST_FILES\s*[:+?]?=\s*(.+)$", bc_joined, re.M)
            if not any("touchfeature.xml" in val for val in odm_matches):
                self.err("vintf", self.rel(bc), "ODM_MANIFEST_FILES must include touchfeature.xml")

        df_bp = self.root / "interfaces/displayfeature_aidl/Android.bp"
        if df_bp.exists():
            df_clean, _ = strip_c_comments(self.read_text(df_bp), preserve_strings=True)
            if not re.search(r"\bfrozen\s*:\s*true\b", df_clean):
                self.err("vintf", self.rel(df_bp), "VINTF-stable displayfeature_aidl interface must set frozen: true")

        self._check_vintf_duplicate_hals()

    def stage07_xiaomiparts(self) -> None:
        parts_dir = self.root / "parts"
        if not parts_dir.exists():
            return

        parts_bp = parts_dir / "Android.bp"
        if parts_bp.exists():
            bp_clean, _ = strip_c_comments(self.read_text(parts_bp), preserve_strings=True)
            if '"org.lineageos.settings.resources"' in bp_clean:
                self.err("parts", self.rel(parts_bp), "Remove unused static_lib 'org.lineageos.settings.resources'")

        manifest = parts_dir / "AndroidManifest.xml"
        privapp_candidates = (
            parts_dir / "permissions/privapp-permissions-com.xiaomi.settings.xml",
            self.root / "configs/permissions/privapp-permissions-com.xiaomi.settings.xml",
        )
        privapp = next((p for p in privapp_candidates if p.exists()), privapp_candidates[0])
        ns = "{http://schemas.android.com/apk/res/android}"

        if manifest.exists():
            m_el = self.xml_cache.get(manifest.resolve())
            if m_el is not None:
                declared_perms = {
                    el.attrib.get(f"{ns}name", "")
                    for el in m_el.findall("uses-permission")
                    if el.attrib.get(f"{ns}name")
                }

                if "android.permission.WRITE_SETTINGS" in declared_perms:
                    self.err("parts", self.rel(manifest), "Remove unused android.permission.WRITE_SETTINGS")

                needed_priv = sorted(declared_perms & PRIVILEGED_ANDROID_PERMISSIONS)
                if not privapp.exists():
                    self.err(
                        "parts",
                        "configs/permissions/privapp-permissions-com.xiaomi.settings.xml",
                        "Missing privapp-permissions allowlist for XiaomiParts",
                    )
                else:
                    p_el = self.xml_cache.get(privapp.resolve())
                    if p_el is not None:
                        allowed_perms: set[str] = set()
                        for block in p_el.findall("privapp-permissions"):
                            if block.attrib.get("package") == "com.xiaomi.settings":
                                for pel in block.findall("permission"):
                                    pname = pel.attrib.get("name")
                                    if pname:
                                        allowed_perms.add(pname)
                        for perm in needed_priv:
                            if perm not in allowed_perms:
                                self.err(
                                    "parts",
                                    self.rel(privapp),
                                    f"Privileged permission {perm} declared in parts/AndroidManifest.xml is missing from privapp allowlist (SystemServer bootloop)",
                                )

                pkg = m_el.attrib.get("package", "")
                for recv in m_el.findall(".//receiver"):
                    rname = recv.attrib.get(f"{ns}name", "")
                    if rname.endswith("BootCompletedReceiver"):
                        exported = recv.attrib.get(f"{ns}exported")
                        if exported != "false":
                            self.err(
                                "parts",
                                self.rel(manifest),
                                f"BootCompletedReceiver must set android:exported=\"false\" (got {exported!r})",
                            )

                for tag in ("activity", "service", "receiver"):
                    for el in m_el.findall(f".//{tag}"):
                        cname = el.attrib.get(f"{ns}name", "")
                        if not cname:
                            continue
                        fq = (pkg + cname) if cname.startswith(".") else cname
                        rel_stem = fq.replace(".", "/")
                        kt_path = parts_dir / "src" / (rel_stem + ".kt")
                        java_path = parts_dir / "src" / (rel_stem + ".java")
                        if not kt_path.exists() and not java_path.exists():
                            self.err(
                                "parts",
                                self.rel(manifest),
                                f"Manifest {tag} {cname} missing source {self.rel(kt_path)} (or .java)",
                            )

        res_dir = parts_dir / "res"
        defined: dict[str, set[str]] = {
            "string": set(),
            "plurals": set(),
            "array": set(),
            "drawable": set(),
            "layout": set(),
            "xml": set(),
            "id": set(),
        }
        if res_dir.is_dir():
            for path in sorted(res_dir.rglob("*")):
                if not path.is_file():
                    continue
                rel_parts = path.relative_to(res_dir).parts
                if not rel_parts:
                    continue
                bucket = rel_parts[0].split("-", 1)[0]
                if bucket in ("drawable", "layout", "xml"):
                    defined[bucket].add(path.stem)
                if path.suffix == ".xml":
                    el_root = self.xml_cache.get(path.resolve())
                    if el_root is None:
                        continue
                    for el in el_root.iter():
                        if el.tag == "string" and "name" in el.attrib:
                            defined["string"].add(el.attrib["name"])
                        elif el.tag == "plurals" and "name" in el.attrib:
                            defined["plurals"].add(el.attrib["name"])
                        elif el.tag in ("string-array", "integer-array", "array") and "name" in el.attrib:
                            defined["array"].add(el.attrib["name"])
                        for k, v in el.attrib.items():
                            if k.endswith("}id") and v.startswith("@+id/"):
                                defined["id"].add(v[5:])

            for path in sorted(parts_dir.rglob("*.xml")):
                txt = self.read_text(path)
                for kind, name in re.findall(r"@(string|plurals|array|drawable|layout|xml)/([a-zA-Z0-9_]+)", txt):
                    if name not in defined[kind]:
                        self.err("parts", self.rel(path), f"Unresolved @{kind}/{name}")

        for ext in ("*.kt", "*.java"):
            for path in sorted(parts_dir.rglob(ext)):
                txt = self.read_text(path)
                no_comments, _ = strip_c_comments(txt, preserve_strings=True)
                no_strings, quote_errs = strip_c_comments(txt, preserve_strings=False)

                if "config_searchAllEntrypointsEnabledDefault" in no_comments or "search_all_entrypoints_enabled" in no_comments:
                    self.err(
                        "parts",
                        self.rel(path),
                        "Remove Circle to Search hidden-R / search_all_entrypoints_enabled hack from XiaomiParts",
                    )

                if res_dir.is_dir():
                    for kind, name in re.findall(
                        r"(?<!android\.)(?<!internal\.)\bR\.(string|plurals|array|drawable|layout|xml|id)\.([a-zA-Z0-9_]+)",
                        no_comments,
                    ):
                        if kind == "id" and name == "content_frame":
                            continue
                        if name not in defined[kind]:
                            self.err("parts", self.rel(path), f"Unresolved R.{kind}.{name}")

                if path.suffix == ".kt":
                    self._check_kotlin_source(path, parts_dir, no_strings, quote_errs)
                else:
                    self._check_balanced_delimiters(path, no_strings, "parts")

                if re.search(r"modeReset\s*\([^)]*MODE_TOUCH_GAME_MODE", no_comments):
                    self.err("parts", self.rel(path), "Direct modeReset on MODE_TOUCH_GAME_MODE wipes all touch modes")

    def _check_kotlin_source(
        self,
        path: Path,
        parts_dir: Path,
        no_strings: str,
        quote_errs: list[str],
    ) -> None:
        rel = self.rel(path)
        for qe in quote_errs:
            self.err("parts", rel, qe)

        self._check_balanced_delimiters(path, no_strings, "parts")

        pkg_decls: list[str] = []
        depth = 0
        for raw_line in no_strings.splitlines():
            stripped = raw_line.strip()
            if depth == 0 and stripped:
                m_pkg = re.match(r"^package(?:\s+(.*))?$", stripped)
                if m_pkg:
                    pkg_decls.append((m_pkg.group(1) or "").strip())
            depth += raw_line.count("{") - raw_line.count("}")
            if depth < 0:
                depth = 0

        if not pkg_decls:
            self.err("parts", rel, "Missing package declaration in Kotlin source")
            return
        if len(pkg_decls) > 1:
            self.err("parts", rel, "Multiple package declarations in Kotlin source")
            return

        pkg_expr = pkg_decls[0].rstrip(";").strip()
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*", pkg_expr):
            self.err("parts", rel, f"Invalid Kotlin package declaration {pkg_expr!r}")
            return

        src_dir = (parts_dir / "src").resolve()
        try:
            rel_parent = path.resolve().parent.relative_to(src_dir).parts
        except ValueError:
            rel_parent = ()
        if rel_parent:
            expected_pkg = ".".join(rel_parent)
            if pkg_expr != expected_pkg:
                self.err(
                    "parts",
                    rel,
                    f"Kotlin package {pkg_expr!r} does not match directory path {expected_pkg!r}",
                )

    def stage08_thermal_powerhal(self) -> None:
        tpath = self.root / "configs/thermal_info_config.json"
        if tpath.exists():
            data = self.json_cache.get(tpath.resolve())
            if isinstance(data, dict):
                cdevs: dict[str, dict[str, Any]] = {}
                for cdev in data.get("CoolingDevices", []):
                    name = cdev.get("Name", "")
                    ctype = cdev.get("Type", "")
                    if ctype not in COOLING_TYPES:
                        self.err("thermal", self.rel(tpath), f"Invalid CoolingType {ctype!r} on {name}")
                    if name == "lcd-backlight" and ctype != "DISPLAY":
                        self.err("thermal", self.rel(tpath), f"lcd-backlight CoolingDevice must be Type='DISPLAY' (got {ctype!r})")
                    if name == "flashlight_cooler" and ctype != "FLASHLIGHT":
                        self.err("thermal", self.rel(tpath), f"flashlight_cooler CoolingDevice must be Type='FLASHLIGHT' (got {ctype!r})")
                    cdevs[name] = cdev

                if "lcd-backlight" not in cdevs:
                    self.err("thermal", self.rel(tpath), "Missing lcd-backlight DISPLAY CoolingDevice")
                if "flashlight_cooler" not in cdevs:
                    self.err("thermal", self.rel(tpath), "Missing flashlight_cooler FLASHLIGHT CoolingDevice")

                visible_cb = 0
                zone_to_sensors: dict[str, list[str]] = {}
                cb_zones: dict[str, str] = {}
                seen_sensors: set[str] = set()
                sensors = data.get("Sensors", [])
                for sensor in sensors:
                    sname = sensor.get("Name", "")
                    if not sname:
                        self.err("thermal", self.rel(tpath), "Sensor entry missing Name")
                    elif sname in seen_sensors:
                        self.err("thermal", self.rel(tpath), f"Duplicate Sensor name {sname!r}")
                    else:
                        seen_sensors.add(sname)
                    zname = sensor.get("ZoneName", sname)
                    zone_to_sensors.setdefault(zname, []).append(sname)

                for sensor in sensors:
                    name = sensor.get("Name", "")
                    stype = sensor.get("Type", "")
                    if stype not in TEMPERATURE_TYPES:
                        self.err("thermal", self.rel(tpath), f"Invalid TemperatureType {stype!r} on {name}")

                    hidden = bool(sensor.get("Hidden", False))
                    send_cb = bool(sensor.get("SendCallback", False))
                    zone_name = sensor.get("ZoneName", name)

                    if hidden and send_cb:
                        self.err("thermal", self.rel(tpath), f"Sensor {name} has both Hidden and SendCallback")
                    if send_cb:
                        if zone_name != name:
                            self.err(
                                "thermal",
                                self.rel(tpath),
                                f"Aliased sensor {name!r} (ZoneName={zone_name!r}) must not set SendCallback=true (MTK Thermal HAL SIGABRT)",
                            )
                        if zone_name in cb_zones and cb_zones[zone_name] != name:
                            self.err(
                                "thermal",
                                self.rel(tpath),
                                f"Duplicate ZoneName {zone_name!r} with SendCallback=true ({cb_zones[zone_name]!r} and {name!r})",
                            )
                        else:
                            cb_zones[zone_name] = name
                    if not hidden and send_cb:
                        visible_cb += 1

                    thresholds = sensor.get("HotThreshold", [])
                    if len(thresholds) != 7:
                        self.err("thermal", self.rel(tpath), f"Sensor {name} HotThreshold must have 7 entries")
                    else:
                        numeric = [(i, float(v)) for i, v in enumerate(thresholds) if v != "NaN"]
                        for (_, a), (_, b) in zip(numeric, numeric[1:]):
                            if b < a:
                                self.err("thermal", self.rel(tpath), f"Sensor {name} HotThreshold not non-decreasing")
                                break
                        if send_cb:
                            seen_hot: set[float] = set()
                            for _, t_val in numeric:
                                if t_val in seen_hot:
                                    self.err(
                                        "thermal",
                                        self.rel(tpath),
                                        f"SendCallback sensor {name!r} has duplicate HotThreshold value {t_val}",
                                    )
                                    break
                                seen_hot.add(t_val)

                        hyst = sensor.get("HotHysteresis")
                        if hyst is not None:
                            if len(hyst) != 7:
                                self.err("thermal", self.rel(tpath), f"Sensor {name} HotHysteresis must have 7 entries")
                            else:
                                prev_val: float | None = None
                                for t_raw, h_raw in zip(thresholds, hyst):
                                    if t_raw == "NaN":
                                        continue
                                    t_val = float(t_raw)
                                    h_val = float(h_raw)
                                    if h_val < 0:
                                        self.err("thermal", self.rel(tpath), f"Sensor {name} has negative hysteresis")
                                    if prev_val is not None and (t_val - h_val) < prev_val:
                                        self.err(
                                            "thermal",
                                            self.rel(tpath),
                                            f"Sensor {name} hysteresis {h_val} overlaps previous threshold {prev_val} at {t_val}",
                                        )
                                    prev_val = t_val

                    cold_thresholds = sensor.get("ColdThreshold")
                    if send_cb and isinstance(cold_thresholds, list):
                        seen_cold: set[float] = set()
                        for v in cold_thresholds:
                            if v == "NaN":
                                continue
                            c_val = float(v)
                            if c_val in seen_cold:
                                self.err(
                                    "thermal",
                                    self.rel(tpath),
                                    f"SendCallback sensor {name!r} has duplicate ColdThreshold value {c_val}",
                                )
                                break
                            seen_cold.add(c_val)

                    for bind in sensor.get("BindedCdevInfo", []):
                        req = bind.get("CdevRequest", "")
                        if req not in cdevs:
                            self.err("thermal", self.rel(tpath), f"Sensor {name} binds unknown cdev {req!r}")
                        limits = bind.get("LimitInfo", [])
                        if len(limits) != 7:
                            self.err("thermal", self.rel(tpath), f"Sensor {name} LimitInfo for {req} must have 7 entries")

                if visible_cb == 0:
                    self.warn("thermal", self.rel(tpath), "No visible sensor enables SendCallback")

        td_conf = self.root / "configs/thermald-devices.conf"
        if td_conf.exists():
            for lineno, raw in enumerate(self.read_text(td_conf).splitlines(), 1):
                line = raw.strip()
                if not line or line.startswith("#"):
                    continue
                for dead_node in ("tzdriver_current_mode", "thermal_hbm_disabled"):
                    if dead_node in line:
                        self.err(
                            "thermal",
                            f"{self.rel(td_conf)}:{lineno}",
                            f"Dead nonexistent thermald node {dead_node!r} must be removed",
                        )

        ppath = self.root / "configs/powerhint.json"
        if ppath.exists():
            data = self.json_cache.get(ppath.resolve())
            if isinstance(data, dict):
                nodes: dict[str, dict[str, Any]] = {}
                for node in data.get("Nodes", []):
                    name = node.get("Name", "")
                    if name in nodes:
                        self.err("powerhint", self.rel(ppath), f"Duplicate Node {name}")
                    nodes[name] = node
                    vals = node.get("Values", [])
                    if not vals:
                        self.err("powerhint", self.rel(ppath), f"Node {name} has empty Values")
                        continue
                    if len(set(vals)) != len(vals):
                        self.err("powerhint", self.rel(ppath), f"Node {name} has duplicate Values")

                    if node.get("HoldFd"):
                        if node.get("ResetOnInit"):
                            self.err("powerhint", self.rel(ppath), f"HoldFd node {name} must not set ResetOnInit")
                        for v in vals:
                            if len(str(v)) == 4:
                                self.err(
                                    "powerhint",
                                    self.rel(ppath),
                                    f"HoldFd node {name} value {v!r} is 4 bytes (triggers kernel pm_qos binary s32 parse)",
                                )

                    def_idx = node.get("DefaultIndex")
                    if name.endswith("MinFreq") or name in ("MemFreq", "UclampTAMin", "UclampFgMin"):
                        try:
                            nums = [int(v) for v in vals]
                        except ValueError:
                            self.err("powerhint", self.rel(ppath), f"Node {name} Values must be integers")
                        else:
                            if nums != sorted(nums, reverse=True):
                                self.err(
                                    "powerhint",
                                    self.rel(ppath),
                                    f"Node {name} Values must be strictly descending (highest boost at index 0)",
                                )
                            if def_idx == 0 and len(nums) > 1:
                                self.err(
                                    "powerhint",
                                    self.rel(ppath),
                                    f"Node {name} must not set DefaultIndex=0 (inverts libperfmgr priority)",
                                )
                    elif name.endswith("MaxFreq"):
                        try:
                            nums = [int(v) for v in vals]
                        except ValueError:
                            self.err("powerhint", self.rel(ppath), f"Node {name} Values must be integers")
                        else:
                            if def_idx != 0:
                                self.err("powerhint", self.rel(ppath), f"MaxFreq node {name} must have DefaultIndex=0")
                            if nums != sorted(nums, reverse=True):
                                self.err("powerhint", self.rel(ppath), f"MaxFreq node {name} Values must be strictly descending")
                    elif name == "GpuPwrLevel":
                        try:
                            nums = [int(v) for v in vals]
                        except ValueError:
                            self.err("powerhint", self.rel(ppath), "GpuPwrLevel Values must be integers")
                        else:
                            if nums != sorted(nums):
                                self.err(
                                    "powerhint",
                                    self.rel(ppath),
                                    "GpuPwrLevel Values must be strictly ascending OPP indices (OPP 0 highest first)",
                                )
                            if def_idx == 0 and len(nums) > 1:
                                self.err("powerhint", self.rel(ppath), "GpuPwrLevel must not set DefaultIndex=0")
                    elif name == "GpuDvfsTimerMargin":
                        try:
                            margins = [decode_ged_timer_margin(int(v)) for v in vals]
                        except ValueError:
                            self.err("powerhint", self.rel(ppath), "GpuDvfsTimerMargin Values must be integers")
                        else:
                            if margins != sorted(margins, reverse=True) or len(set(margins)) != len(margins):
                                self.err(
                                    "powerhint",
                                    self.rel(ppath),
                                    "GpuDvfsTimerMargin Values must be strictly descending by effective ged margin (e.g. ['18743356', '50', '798'])",
                                )
                            if def_idx == 0 and len(vals) > 1:
                                self.err("powerhint", self.rel(ppath), "GpuDvfsTimerMargin must not set DefaultIndex=0")
                    elif name == "GpuDvfsLoadingStep":
                        if def_idx == 0 and len(vals) > 1:
                            self.err("powerhint", self.rel(ppath), "GpuDvfsLoadingStep must not set DefaultIndex=0")
                        if "4" in vals and vals[-1] != "4":
                            self.err(
                                "powerhint",
                                self.rel(ppath),
                                "GpuDvfsLoadingStep idle default '4' must be the last element (e.g. ['15', '771', '4'])",
                            )
                        if "15" in vals and "771" in vals and vals.index("15") > vals.index("771"):
                            self.err(
                                "powerhint",
                                self.rel(ppath),
                                "GpuDvfsLoadingStep boost '15' must precede '771' (e.g. ['15', '771', '4'])",
                            )
                    elif name == "PMQoSCpuDmaLatency" or node.get("Path") == "/dev/cpu_dma_latency":
                        bad_hex = [
                            v for v in vals
                            if not isinstance(v, str) or not re.fullmatch(r"[0-9a-fA-F]+", v)
                        ]
                        if bad_hex:
                            self.err(
                                "powerhint",
                                self.rel(ppath),
                                f"Node {name} Values must be valid base-16 strings (invalid: {bad_hex!r})",
                            )
                        else:
                            hex_vals = [int(v, 16) for v in vals]
                            if hex_vals != sorted(hex_vals) or len(set(hex_vals)) != len(hex_vals):
                                self.err(
                                    "powerhint",
                                    self.rel(ppath),
                                    f"Node {name} hex Values must be strictly ascending (lowest latency first)",
                                )
                            if def_idx == 0 and len(hex_vals) > 1:
                                self.err(
                                    "powerhint",
                                    self.rel(ppath),
                                    f"Node {name} must not set DefaultIndex=0",
                                )
                    elif len(vals) > 1 and all(
                        isinstance(v, str) and re.fullmatch(r"-?\d+", v) for v in vals
                    ):
                        nums = [int(v) for v in vals]
                        if nums != sorted(nums) and nums != sorted(nums, reverse=True):
                            self.err(
                                "powerhint",
                                self.rel(ppath),
                                f"Node {name} numeric Values must be monotonic",
                            )

                used_nodes: set[str] = set()
                defined_hints: set[str] = set()
                seen_actions: set[tuple[str, str]] = set()
                actions = data.get("Actions", [])
                for act in actions:
                    hint = act.get("PowerHint", "")
                    defined_hints.add(hint)
                    if hint not in POWERHINT_ALLOWLIST:
                        self.err("powerhint", self.rel(ppath), f"Unknown PowerHint {hint!r}")
                    if "Node" in act:
                        nname = act["Node"]
                        if nname not in nodes:
                            self.err("powerhint", self.rel(ppath), f"Action {hint} references unknown Node {nname!r}")
                        else:
                            used_nodes.add(nname)
                            if act.get("Value") not in nodes[nname].get("Values", []):
                                self.err(
                                    "powerhint",
                                    self.rel(ppath),
                                    f"Action {hint}/{nname} value {act.get('Value')!r} not in Node Values",
                                )
                        key = (hint, nname)
                        if key in seen_actions:
                            self.err("powerhint", self.rel(ppath), f"Duplicate action ({hint}, {nname})")
                        seen_actions.add(key)

                for act in actions:
                    if act.get("Type") in ("DoHint", "EndHint", "MaskHint"):
                        target = act.get("Value", "")
                        if target not in defined_hints:
                            self.err("powerhint", self.rel(ppath), f"{act['Type']} references undefined hint {target!r}")

                exp_actions = {
                    act["Node"]: act.get("Value", "")
                    for act in actions
                    if act.get("PowerHint") == "EXPENSIVE_RENDERING" and "Node" in act
                }
                if exp_actions:
                    if int(exp_actions.get("CPULittleClusterMinFreq", "0") or 0) < 2000000:
                        self.err("powerhint", self.rel(ppath), "EXPENSIVE_RENDERING CPULittleClusterMinFreq < 2000000 causes 144 Hz blur jank")
                    if int(exp_actions.get("CPUMidClusterMinFreq", "0") or 0) < 2850000:
                        self.err("powerhint", self.rel(ppath), "EXPENSIVE_RENDERING CPUMidClusterMinFreq < 2850000 causes 144 Hz blur jank")
                    if exp_actions.get("UclampTAMin") != "100":
                        self.err("powerhint", self.rel(ppath), "EXPENSIVE_RENDERING UclampTAMin must stay 100")
                    if int(exp_actions.get("GpuPwrLevel", "99") or 99) > 38:
                        self.err("powerhint", self.rel(ppath), "EXPENSIVE_RENDERING GpuPwrLevel > 38 drops GPU floor below 780 MHz")

                for nname in nodes:
                    if nname not in used_nodes:
                        self.warn("powerhint", self.rel(ppath), f"Unused Node {nname}")

        ueventd_candidates = [
            self.root / "init/ueventd.mt6897.rc",
            self.root / "rootdir/etc/ueventd.mt6897.rc",
        ]
        ueventd_found = [p for p in ueventd_candidates if p.exists()]
        if ueventd_found:
            has_dma = any(
                re.search(r"^\s*/dev/cpu_dma_latency\s+0[0-7]{3}\s+\S+\s+\S+", self.read_text(p), re.M)
                for p in ueventd_found
            )
            if not has_dma:
                self.err(
                    "powerhint",
                    self.rel(ueventd_found[0]),
                    "Missing /dev/cpu_dma_latency rule in ueventd.mt6897.rc (PMQoSCpuDmaLatency fails with EACCES)",
                )

    def stage09_display_overlays_lmkd(self) -> None:
        self.load_props()

        seen_global: dict[str, tuple[str, int, str]] = {}
        for fname, pmap in self.props_by_file.items():
            for key, (lineno, val) in pmap.items():
                if key in seen_global and seen_global[key][2] != val:
                    prev_f, prev_l, prev_v = seen_global[key]
                    self.err(
                        "props",
                        f"{fname}:{lineno}",
                        f"Conflicting value for {key!r}: {val!r} vs {prev_v!r} at {prev_f}:{prev_l}",
                    )
                seen_global[key] = (fname, lineno, val)

        for fname, lineno, _ in self.find_prop("debug.sf.set_idle_timer_ms"):
            self.err(
                "display",
                f"{fname}:{lineno}",
                "Dead debug.sf.set_idle_timer_ms typo; use ro.surface_flinger.set_idle_timer_ms",
            )
        if self.props_by_file and not self.find_prop("ro.surface_flinger.set_idle_timer_ms"):
            self.err("display", "vendor.prop", "Missing ro.surface_flinger.set_idle_timer_ms")

        re_hits = self.find_prop("debug.renderengine.backend")
        if self.props_by_file and not re_hits:
            self.err("display", "vendor.prop", "Missing debug.renderengine.backend=skiavk")
        for fname, lineno, val in re_hits:
            if val != "skiavk":
                self.err(
                    "display",
                    f"{fname}:{lineno}",
                    f"debug.renderengine.backend={val!r} must be 'skiavk' (skiavkthreaded drops frames on Mali-G615)",
                )

        for fname, lineno, val in self.find_prop("persist.vendor.EnableP3ColorSpace"):
            if val == "1":
                self.err(
                    "display",
                    f"{fname}:{lineno}",
                    "persist.vendor.EnableP3ColorSpace=1 forces CLIENT composition on MTK HWC",
                )

        for fname, lineno, val in self.find_prop("ro.surface_flinger.use_content_detection_for_refresh_rate"):
            if val.lower() == "true":
                self.err(
                    "display",
                    f"{fname}:{lineno}",
                    "ro.surface_flinger.use_content_detection_for_refresh_rate=true drops peak 144 Hz refresh rate",
                )

        dead_sf_dur_re = re.compile(r"^debug\.sf\..*\.duration\.(?:90|120|144)$")
        for fname, pmap in self.props_by_file.items():
            for key, (lineno, _val) in pmap.items():
                if dead_sf_dur_re.match(key):
                    self.err(
                        "display",
                        f"{fname}:{lineno}",
                        f"Dead non-AOSP SurfaceFlinger duration key {key!r} must be removed",
                    )

        if self.props_by_file:
            psi_hits = self.find_prop("ro.lmk.psi_complete_stall_ms")
            if not psi_hits:
                self.err("lmkd", "vendor.prop", "Missing ro.lmk.psi_complete_stall_ms=150")
            else:
                for fname, lineno, val in psi_hits:
                    if val != "150":
                        self.err(
                            "lmkd",
                            f"{fname}:{lineno}",
                            f"ro.lmk.psi_complete_stall_ms={val!r} must be '150' (700 ms causes UI stalls without MIUI mi_reclaim)",
                        )

            swap_hits = self.find_prop("ro.lmk.swap_util_max")
            if not swap_hits:
                self.err("lmkd", "vendor.prop", "Missing ro.lmk.swap_util_max=90")
            else:
                for fname, lineno, val in swap_hits:
                    if val != "90":
                        self.err(
                            "lmkd",
                            f"{fname}:{lineno}",
                            f"ro.lmk.swap_util_max={val!r} must be '90'",
                        )

        disp_cfg = self.root / "configs/displayconfig/display_id_4627039422300187648.xml"
        if not disp_cfg.exists():
            self.err("display", "configs/displayconfig/display_id_4627039422300187648.xml", "Missing HBM display config XML")
        else:
            dc = self.xml_cache.get(disp_cfg.resolve())
            if dc is not None:
                hbm = dc.find("highBrightnessMode")
                if hbm is None or hbm.attrib.get("enabled") != "true":
                    self.err("display", self.rel(disp_cfg), "highBrightnessMode must be enabled=\"true\"")
                else:
                    tp = hbm.findtext("transitionPoint")
                    if tp is None or float(tp) >= 0.60:
                        self.err("display", self.rel(disp_cfg), f"transitionPoint={tp!r} caps manual brightness; expected < 0.60")
                points = [
                    (float(p.findtext("value", "0")), float(p.findtext("nits", "0")))
                    for p in dc.findall("./screenBrightnessMap/point")
                ]
                if not points or points[-1][0] < 1.0 or points[-1][1] < 4000.0:
                    self.err("display", self.rel(disp_cfg), "screenBrightnessMap must reach value=1.0 (>=4000 nits HBM)")

        prop_files = self.root / "proprietary-files.txt"
        if prop_files.exists():
            for lineno, raw in enumerate(self.read_text(prop_files).splitlines(), 1):
                line = raw.strip()
                if not line or line.startswith("#"):
                    continue
                if "display_id_4627039422300187648.xml" in line:
                    self.err(
                        "display",
                        f"proprietary-files.txt:{lineno}",
                        "Do not extract stock display_id_4627039422300187648.xml; device tree ships HBM-unlocked config",
                    )

        fw_cfg = self.root / "overlay/DegasFrameworksOverlay/res/values/config.xml"
        fw_el = self.xml_cache.get(fw_cfg.resolve())
        if fw_el is not None:
            lcd_bl = fw_el.find('.//integer-array[@name="config_autoBrightnessLcdBacklightValues"]')
            if lcd_bl is not None:
                self.err(
                    "display",
                    self.rel(fw_cfg),
                    f"Remove obsolete/mismatched {len(lcd_bl)}-item config_autoBrightnessLcdBacklightValues array",
                )
            levels = fw_el.find('.//integer-array[@name="config_autoBrightnessLevels"]')
            nits = fw_el.find('.//array[@name="config_autoBrightnessDisplayValuesNits"]')
            if levels is not None and nits is not None:
                if len(nits) != len(levels) + 1:
                    self.err(
                        "display",
                        self.rel(fw_cfg),
                        f"config_autoBrightnessDisplayValuesNits ({len(nits)}) must be len(levels)+1 ({len(levels) + 1})",
                    )
                vals = [float(x.text) for x in nits if x.text]
                if vals != sorted(vals):
                    self.err("display", self.rel(fw_cfg), "config_autoBrightnessDisplayValuesNits is not non-decreasing")

            for key in ("config_brightness_ramp_rate_fast", "config_brightness_ramp_rate_slow"):
                el = fw_el.find(f'.//integer[@name="{key}"]')
                if el is not None and el.text and int(el.text.strip()) > 255:
                    self.err("display", self.rel(fw_cfg), f"{key}={el.text.strip()} exceeds AOSP 0..255 range")

            gamma = fw_el.find('.//fraction[@name="config_autoBrightnessAdjustmentMaxGamma"]')
            if gamma is not None and gamma.text and gamma.text.strip() in ("100%", "100.0%"):
                self.err("display", self.rel(fw_cfg), "config_autoBrightnessAdjustmentMaxGamma=100% disables adaptive brightness")

        pp_xml = self.root / "overlay/DegasFrameworksOverlay/res/xml/power_profile.xml"
        if pp_xml.exists():
            raw_pp = self.read_text(pp_xml)
            dot_typo_found = False
            if re.search(r"</item>\.\s*<", raw_pp):
                self.err("display", self.rel(pp_xml), "Stray '. ' text typo between <item> elements in power_profile.xml")
                dot_typo_found = True
            pp_el = self.xml_cache.get(pp_xml.resolve())
            if pp_el is not None:
                if not dot_typo_found:
                    for el in pp_el.iter():
                        if el.tail and "." in el.tail.strip():
                            self.err("display", self.rel(pp_xml), f"Stray text {el.tail.strip()!r} in power_profile.xml")
                            break
                has_c2 = pp_el.find('.//item[@name="cpu.cluster_power.cluster2"]') is not None
                if not has_c2:
                    self.err("display", self.rel(pp_xml), "power_profile.xml missing cpu.cluster_power.cluster2")

    def stage10_media_audio_connectivity(self) -> None:
        orphan_rc = self.root / "audio/android.hardware.audio.service.mediatek.rc"
        if orphan_rc.exists():
            self.err("audio", self.rel(orphan_rc), "Orphan android.hardware.audio.service.mediatek.rc must be removed")

        audio_bp = self.root / "audio/Android.bp"
        if audio_bp.exists():
            abp_clean, _ = strip_c_comments(self.read_text(audio_bp), preserve_strings=True)
            if not re.search(r'\bname\s*:\s*"android\.hardware\.audio\.service\.degas"', abp_clean):
                self.err(
                    "audio",
                    self.rel(audio_bp),
                    "Audio service binary must be named 'android.hardware.audio.service.degas' (with overrides)",
                )
            elif not re.search(r'\boverrides\s*:\s*\[[^\]]*"android\.hardware\.audio\.service\.mediatek"', abp_clean, re.S):
                self.err(
                    "audio",
                    self.rel(audio_bp),
                    "android.hardware.audio.service.degas must set overrides: [\"android.hardware.audio.service.mediatek\"]",
                )

        dev_mk = self.root / "device.mk"
        if dev_mk.exists():
            dev_joined = join_mk_continuations(self.read_text(dev_mk))
            if re.search(r"\bandroid\.hardware\.audio\.service\.mediatek\b", dev_joined):
                self.err("audio", self.rel(dev_mk), "Use android.hardware.audio.service.degas instead of android.hardware.audio.service.mediatek")

        media_dir = self.root / "configs/media"
        mc_entry = media_dir / "media_codecs_c2.xml"
        mc_paths: list[Path] = []
        visited_mc: set[Path] = set()

        def _collect_media_xmls(p: Path) -> None:
            rp = p.resolve()
            if rp in visited_mc or not p.exists():
                return
            visited_mc.add(rp)
            mc_paths.append(p)
            el = self.xml_cache.get(rp)
            if el is None:
                return
            for inc in el.findall(".//Include"):
                href = inc.attrib.get("href", "").strip()
                if href:
                    inc_path = p.parent / href
                    if inc_path.exists():
                        _collect_media_xmls(inc_path)

        if mc_entry.exists():
            _collect_media_xmls(mc_entry)
        for extra_name in ("media_codecs_c2_with_dolby_vision.xml", "media_codecs_dolby_vision.xml"):
            extra_p = media_dir / extra_name
            if extra_p.exists():
                _collect_media_xmls(extra_p)

        if mc_paths:
            for section_tag in ("Decoders", "Encoders"):
                seen_aliases: dict[str, tuple[str, str]] = {}
                for mc_path in mc_paths:
                    mc_el = self.xml_cache.get(mc_path.resolve())
                    if mc_el is None:
                        continue
                    sec = mc_el.find(section_tag)
                    if sec is None:
                        continue
                    for codec in sec.findall("MediaCodec"):
                        cname = codec.attrib.get("name", "")
                        ctype = codec.attrib.get("type", "")
                        if cname.startswith("c2.android.") and ctype.startswith("audio/"):
                            self.err(
                                "media",
                                self.rel(mc_path),
                                f"Duplicate SW audio codec {cname!r} ({ctype}) collides with swcodec APEX; remove it",
                            )
                        for alias in codec.findall("Alias"):
                            aname = alias.attrib.get("name", "")
                            if not aname:
                                continue
                            if aname in seen_aliases:
                                prev_codec, prev_file = seen_aliases[aname]
                                self.err(
                                    "media",
                                    self.rel(mc_path),
                                    f"Duplicate codec Alias {aname!r} on {cname!r} (already on {prev_codec!r} in {prev_file})",
                                )
                            elif cname.startswith("c2.dolby.") and aname.startswith("OMX.MTK.VIDEO.DECODER.HEVC"):
                                self.err(
                                    "media",
                                    self.rel(mc_path),
                                    f"Dolby Vision codec {cname!r} must not alias {aname!r}",
                                )
                            else:
                                seen_aliases[aname] = (cname, self.rel(mc_path))
                        is_secure_decoder = section_tag == "Decoders" and cname.endswith(".secure")
                        if cname.startswith("c2.mtk.") and ctype.startswith("video/") and not is_secure_decoder:
                            swap_feat = None
                            for feat in codec.findall("Feature"):
                                if feat.attrib.get("name") == "can-swap-width-height":
                                    swap_feat = feat
                                    break
                            if swap_feat is None:
                                self.err(
                                    "media",
                                    self.rel(mc_path),
                                    f"HW video codec {cname!r} missing <Feature name=\"can-swap-width-height\" value=\"1\" />",
                                )
                            elif swap_feat.attrib.get("value") != "1" and swap_feat.attrib.get("required") != "true":
                                self.err(
                                    "media",
                                    self.rel(mc_path),
                                    f"HW video codec {cname!r} has no-op bare can-swap-width-height (must set value=\"1\")",
                                )

        wpa_conf = self.root / "configs/wifi/wpa_supplicant.conf"
        if not wpa_conf.exists():
            self.err("connectivity", "configs/wifi/wpa_supplicant.conf", "Missing in-tree configs/wifi/wpa_supplicant.conf")
        else:
            for lineno, raw in enumerate(self.read_text(wpa_conf).splitlines(), 1):
                line = raw.split("#", 1)[0].strip()
                if re.fullmatch(r"beacon_prot\s*=\s*1", line):
                    self.err(
                        "connectivity",
                        f"{self.rel(wpa_conf)}:{lineno}",
                        "Invalid global beacon_prot=1 breaks MTK gen4m Wi-Fi bring-up",
                    )

        nfc_conf = self.root / "configs/nfc/libnfc-nxp.conf"
        if not nfc_conf.exists():
            self.err("connectivity", "configs/nfc/libnfc-nxp.conf", "Missing configs/nfc/libnfc-nxp.conf")
        else:
            routes: list[tuple[int, str]] = []
            for lineno, raw in enumerate(self.read_text(nfc_conf).splitlines(), 1):
                line = raw.split("#", 1)[0].strip()
                m = re.match(r"^DEFAULT_ROUTE\s*=\s*(\S+)", line)
                if m:
                    routes.append((lineno, m.group(1)))
            if not routes:
                self.err("connectivity", self.rel(nfc_conf), "Missing DEFAULT_ROUTE=0x00 in libnfc-nxp.conf")
            else:
                for lineno, rval in routes:
                    if rval.lower() != "0x00":
                        self.err(
                            "connectivity",
                            f"{self.rel(nfc_conf)}:{lineno}",
                            f"DEFAULT_ROUTE={rval!r} must be 0x00 (DH/HCE routing for Google Wallet)",
                        )

        self.load_props()
        if self.props_by_file:
            gps_hits = self.find_prop("ro.vendor.mtk_log_hide_gps")
            if not gps_hits:
                self.err("connectivity", "vendor.prop", "Missing ro.vendor.mtk_log_hide_gps=1")
            else:
                for fname, lineno, val in gps_hits:
                    if val != "1":
                        self.err("connectivity", f"{fname}:{lineno}", f"ro.vendor.mtk_log_hide_gps={val!r} must be '1'")

        logtag_mk = self.root / "vendor_logtag.mk"
        if not logtag_mk.exists():
            self.err("connectivity", "vendor_logtag.mk", "Missing in-tree deduplicated vendor_logtag.mk")
        else:
            seen_tags: dict[str, int] = {}
            for lineno, raw in enumerate(self.read_text(logtag_mk).splitlines(), 1):
                line = raw.split("#", 1)[0].strip()
                for m in re.finditer(r"\b(persist\.log\.tag\.[A-Za-z0-9_@.-]+)\s*=", line):
                    tag = m.group(1)
                    if tag in seen_tags:
                        self.err(
                            "connectivity",
                            f"{self.rel(logtag_mk)}:{lineno}",
                            f"Duplicate logtag {tag!r} (first seen at line {seen_tags[tag]})",
                        )
                    else:
                        seen_tags[tag] = lineno

    def _collect_sepolicy_vndr_branches(self) -> list[tuple[str, str]]:
        found: list[tuple[str, str]] = []
        for dep in sorted(self.root.glob("*.dependencies")):
            data = self.json_cache.get(dep.resolve())
            if not isinstance(data, list):
                continue
            for entry in data:
                if not isinstance(entry, dict):
                    continue
                if entry.get("target_path") == "device/mediatek/sepolicy_vndr" or "sepolicy_vndr" in str(
                    entry.get("repository", "")
                ):
                    found.append((self.rel(dep), str(entry.get("branch", ""))))

        manifests = [self.root / "degas.xml"]
        for sub in ("axion", "evox", "pixelos", "halcyon"):
            sub_dir = self.root / sub
            if sub_dir.is_dir():
                manifests.extend(sorted(sub_dir.glob("*.xml")))
        for mpath in manifests:
            el = self.xml_cache.get(mpath.resolve())
            if el is None:
                continue
            for proj in el.findall("project"):
                if proj.attrib.get("path") == "device/mediatek/sepolicy_vndr" or "sepolicy_vndr" in proj.attrib.get("name", ""):
                    rev = proj.attrib.get("upstream") or proj.attrib.get("revision", "")
                    found.append((self.rel(mpath), rev))
        return found

    def stage11_generation_wall(self) -> None:
        prod_mk = self.get_product_makefile()
        prod_clean = strip_mk_comments(self.read_text(prod_mk)) if prod_mk else ""
        ext_py = self.root / "extract-files.py"
        ext_txt = self.read_text(ext_py) if ext_py.exists() else ""
        dev_mk = self.root / "device.mk"
        dev_txt = strip_mk_comments(self.read_text(dev_mk)) if dev_mk.exists() else ""
        prop_txt = self.read_text(self.root / "proprietary-files.txt") if (self.root / "proprietary-files.txt").exists() else ""

        se_branches = self._collect_sepolicy_vndr_branches()

        if self.profile in A16_PROFILES:
            if (self.root / "compat/libbase-v34").exists():
                self.err("genwall", "compat/libbase-v34", f"A16 profile {self.profile} must not ship compat/libbase-v34")
            for rel_src, txt in (("extract-files.py", ext_txt), ("device.mk", dev_txt), ("proprietary-files.txt", prop_txt)):
                if "libbase-v34" in txt:
                    self.err("genwall", rel_src, f"A16 profile {self.profile} must not reference libbase-v34")
                for c2_tok in ("libcodec2_hidl@1.2-v34", "libcodec2_vndk-v34", "libcodec2_soft_common-v34"):
                    if c2_tok in txt:
                        self.err("genwall", rel_src, f"A16 profile {self.profile} must not use A17 Codec2 -v34 split ({c2_tok})")
                if "AudioTrackCompat" in txt or "libsink_compat" in txt:
                    self.err("genwall", rel_src, f"A16 profile {self.profile} must not reference A17 AudioTrackCompat/libsink_compat")

            if (self.root / "compat/audiotrack").exists():
                self.err("genwall", "compat/audiotrack", f"A16 profile {self.profile} must not ship compat/audiotrack (AudioTrackCompat)")

            for loc, rev in se_branches:
                if rev in ("lineage-24.0", "cnb"):
                    self.err("genwall", loc, f"A16 profile {self.profile} must not sync A17 sepolicy_vndr ({rev!r})")
            if self.profile == "lineage-23.2":
                has_sync_cfg = (self.root / "lineage.dependencies").exists() or (self.root / "degas.xml").exists()
                if (se_branches or has_sync_cfg) and not any(rev == "lineage-23.2" for _, rev in se_branches):
                    self.err("genwall", "lineage.dependencies", "lineage-23.2 must wire sepolicy_vndr to branch 'lineage-23.2'")

            if self.profile == "axion-2.9":
                for fstab_rel in ("init/fstab.enableswap", "rootdir/etc/fstab.enableswap", "init/fstab.mt6897"):
                    fp = self.root / fstab_rel
                    if fp.exists() and "zram_backingdev_size=1G" in self.read_text(fp):
                        self.err(
                            "genwall",
                            fstab_rel,
                            "axion-2.9 must not set zram_backingdev_size=1G (conflicts with Axion RAM Plus)",
                        )
                if (self.root / "configs/axion/Android.bp").exists():
                    self.err(
                        "genwall",
                        "configs/axion/Android.bp",
                        "axion-2.9 must not ship configs/axion/Android.bp (Ninja duplicate-output collision with axion_common)",
                    )
                init_bp = self.root / "init/Android.bp"
                if init_bp.exists() and "ax_init_degas.rc" in self.read_text(init_bp):
                    self.err(
                        "genwall",
                        "init/Android.bp",
                        "axion-2.9 must not define ax_init_degas.rc in init/Android.bp (collides with axion_common)",
                    )
                if prod_mk is not None:
                    m_face = re.search(r"^\s*TARGET_PROVIDES_FACE_UNLOCK_HAL\s*[:?]?=\s*(\S+)", prod_clean, re.M)
                    if not m_face or m_face.group(1) != "false":
                        self.err(
                            "genwall",
                            self.rel(prod_mk),
                            "axion-2.9 must set TARGET_PROVIDES_FACE_UNLOCK_HAL := false (uses Axion FaceUnlock)",
                        )

            if self.profile == "lineage-23.2":
                for ax_dir in ("axion", "configs/axion"):
                    if (self.root / ax_dir).exists():
                        self.err("genwall", ax_dir, "lineage-23.2 must not contain AxionOS directory")
                if (self.root / "init/ax_init_degas.rc").exists():
                    self.err("genwall", "init/ax_init_degas.rc", "lineage-23.2 must not contain ax_init_degas.rc")
                for mk_path in sorted(self.root.glob("*.mk")):
                    mk_clean = strip_mk_comments(self.read_text(mk_path))
                    if re.search(r"\bAXION_[A-Z0-9_]+\b", mk_clean):
                        self.err("genwall", self.rel(mk_path), "AXION_* flag leaked into pure lineage-23.2 tree")
                    if re.search(r"\bTARGET_SHIPS_AXION_KERNEL_MODULES\b", mk_clean):
                        self.err("genwall", self.rel(mk_path), "TARGET_SHIPS_AXION_KERNEL_MODULES leaked into lineage-23.2")

        else:
            if prod_mk is not None:
                if re.search(r"\bBuildFingerprint\s*=", prod_clean):
                    self.err(
                        "genwall",
                        self.rel(prod_mk),
                        f"A17 profile {self.profile} must omit stale A16 BuildFingerprint= (let AOSP generate A17 fingerprint)",
                    )
                expected_face = EXPECTED_FACE_HAL[self.profile]
                m_face = re.search(r"^\s*TARGET_PROVIDES_FACE_UNLOCK_HAL\s*[:?]?=\s*(\S+)", prod_clean, re.M)
                if not m_face or m_face.group(1) != expected_face:
                    actual = m_face.group(1) if m_face else "<unset>"
                    self.err(
                        "genwall",
                        self.rel(prod_mk),
                        f"{self.profile} must explicitly set TARGET_PROVIDES_FACE_UNLOCK_HAL := {expected_face} (got {actual!r})",
                    )

            at_cpp = self.root / "compat/audiotrack/AudioTrackCompat.cpp"
            if not at_cpp.exists():
                self.err(
                    "genwall",
                    "compat/audiotrack/AudioTrackCompat.cpp",
                    f"A17 profile {self.profile} requires compat/audiotrack/AudioTrackCompat.cpp",
                )

            for loc, rev in se_branches:
                if rev == "lineage-23.2":
                    self.err("genwall", loc, f"A17 profile {self.profile} must not sync A16 sepolicy_vndr ('lineage-23.2')")
            if self.profile == "lineage-24.0":
                has_sync_cfg = (self.root / "lineage.dependencies").exists() or (self.root / "degas.xml").exists()
                if (se_branches or has_sync_cfg) and not any(rev == "lineage-24.0" for _, rev in se_branches):
                    self.err("genwall", "lineage.dependencies", "lineage-24.0 must wire sepolicy_vndr to branch 'lineage-24.0'")

            for ax_dir in ("axion", "configs/axion"):
                if (self.root / ax_dir).exists():
                    self.err("genwall", ax_dir, f"{self.profile} must not contain AxionOS directory {ax_dir!r}")
            for mk_path in sorted(self.root.glob("*.mk")):
                mk_clean = strip_mk_comments(self.read_text(mk_path))
                if re.search(r"\bAXION_[A-Z0-9_]+\b", mk_clean):
                    self.err("genwall", self.rel(mk_path), f"AXION_* flag leaked into {self.profile}")

    def stage12_patches_init_hygiene(self) -> None:
        patches_dir = self.root / "patches"
        patch_readme = patches_dir / "README.md"
        disk_patches: set[str] = set()
        if patches_dir.is_dir():
            for p in sorted(patches_dir.rglob("*.patch")):
                rel_p = p.relative_to(patches_dir).as_posix()
                disk_patches.add(rel_p)
                ptxt = self.read_text(p)
                if "--- " not in ptxt or "+++ " not in ptxt:
                    self.err("patches", self.rel(p), "Patch file missing unified diff headers ('--- ' / '+++ ')")

        if disk_patches and not patch_readme.exists():
            self.err("patches", "patches/README.md", "Missing patches/README.md documenting active patches")
        elif patch_readme.exists():
            rm_txt = self.read_text(patch_readme)
            for rel_p in sorted(disk_patches):
                if rel_p not in rm_txt and Path(rel_p).name not in rm_txt:
                    self.err(
                        "patches",
                        self.rel(patch_readme),
                        f"Undocumented patch on disk: patches/{rel_p} is not listed in patches/README.md",
                    )
            for m in re.finditer(r"(?<![A-Za-z0-9_./-])([A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)+\.patch)\b", rm_txt):
                ref = m.group(1)
                if ref.startswith("patches/"):
                    ref_sub = ref[len("patches/") :]
                else:
                    ref_sub = ref
                if not (patches_dir / ref_sub).exists() and not (self.root / ref).exists():
                    self.err(
                        "patches",
                        self.rel(patch_readme),
                        f"Orphan deleted patch referenced in patches/README.md: {ref!r}",
                    )

        script_candidates = [
            self.root / "patches/apply-patches.sh",
            self.root / "axion/apply-patches.sh",
            self.root / "evox/apply-patches.sh",
            self.root / "tools/apply-patches.py",
        ]
        for script in script_candidates:
            if not script.exists():
                continue
            stxt = "\n".join(
                line for line in self.read_text(script).splitlines() if not line.lstrip().startswith("#")
            )
            referenced: set[str] = set()
            for m in re.finditer(r'"(?:required|optional)\|[^|]+\|([^"]+\.patch)"', stxt):
                rel_p = m.group(1)
                referenced.add(rel_p)
                if not (patches_dir / rel_p).exists():
                    self.err("patches", self.rel(script), f"Referenced patch missing: patches/{rel_p}")
            for m in re.finditer(r'"\$DT/([^"]+\.patch)"', stxt):
                rel_root = m.group(1)
                if rel_root.startswith("patches/"):
                    referenced.add(rel_root[len("patches/") :])
                if not (self.root / rel_root).exists():
                    self.err("patches", self.rel(script), f"Referenced patch missing: {rel_root}")
            for m in re.finditer(r'apply_one\s+\S+\s+"?([^"\s]+\.patch)"?', stxt):
                raw_ref = m.group(1)
                if raw_ref.startswith("$DT/"):
                    continue
                if raw_ref.startswith("patches/"):
                    referenced.add(raw_ref[len("patches/") :])
                    exists = (self.root / raw_ref).exists()
                else:
                    referenced.add(raw_ref)
                    exists = (patches_dir / raw_ref).exists() or (self.root / raw_ref).exists()
                if not exists:
                    self.err("patches", self.rel(script), f"Referenced patch missing: {raw_ref}")

            if referenced and disk_patches:
                for rel_p in sorted(disk_patches - referenced):
                    self.err(
                        "patches",
                        self.rel(script),
                        f"Unapplied orphan patch patches/{rel_p} is not registered in {self.rel(script)}",
                    )

        rc_files: list[Path] = []
        for sub in ("init", "rootdir", "audio", "health"):
            sub_dir = self.root / sub
            if sub_dir.is_dir():
                for p in sorted(sub_dir.rglob("*.rc")):
                    if not p.name.startswith("ueventd."):
                        rc_files.append(p)

        forbidden_init_paths = (
            ("/proc/sys/kernel/sched_migration_cost_ns", "dead GKI 6.1 sysctl /proc/sys/kernel/sched_migration_cost_ns"),
            ("/dev/cpuset/foreground/boost/cpus", "nonexistent cpuset /dev/cpuset/foreground/boost/cpus"),
            ("/dev/mtk_almk", "nonexistent device node /dev/mtk_almk"),
            ("thermal_hbm_disabled", "nonexistent sysfs node thermal_hbm_disabled"),
        )

        hwc_override_ok = False
        sconfig_values: list[tuple[str, int, str]] = []

        for path in rc_files:
            lines = self.read_text(path).splitlines()
            in_hwc_service = False
            hwc_has_override = False
            hwc_has_profiles = False

            for lineno, raw in enumerate(lines, 1):
                line = raw.strip()
                if not line or line.startswith("#"):
                    continue

                if raw[:1] not in (" ", "\t"):
                    if in_hwc_service and hwc_has_override and hwc_has_profiles:
                        hwc_override_ok = True
                    in_hwc_service = bool(re.match(r"^service\s+vendor\.hwcomposer-3-2\b", line))
                    hwc_has_override = False
                    hwc_has_profiles = False
                elif in_hwc_service:
                    if line == "override":
                        hwc_has_override = True
                    if re.match(r"^task_profiles\s+ProcessCapacityHigh\s+HighPerformance\b", line):
                        hwc_has_profiles = True
                    elif line.startswith("task_profiles") and "ServiceCapacityLow" in line:
                        self.err(
                            "init",
                            f"{self.rel(path)}:{lineno}",
                            "vendor.hwcomposer-3-2 must use 'task_profiles ProcessCapacityHigh HighPerformance', not ServiceCapacityLow",
                        )

                parts = line.split()
                cmd = parts[0]

                if cmd == "chmod" and len(parts) >= 3:
                    mode = parts[1]
                    if mode == "+r" or not re.fullmatch(r"0[0-7]{3}", mode):
                        self.err("init", f"{self.rel(path)}:{lineno}", f"Invalid chmod mode {mode!r} (must be 4-digit octal)")
                    elif mode == "0777":
                        self.err("init", f"{self.rel(path)}:{lineno}", f"World-writable chmod 0777 on {parts[2]}")
                elif cmd == "mkdir" and len(parts) >= 3:
                    mode = parts[2]
                    if not re.fullmatch(r"0[0-7]{3}", mode):
                        self.err("init", f"{self.rel(path)}:{lineno}", f"Non-4-digit octal mkdir mode {mode!r}")
                    elif mode == "0777":
                        self.err("init", f"{self.rel(path)}:{lineno}", f"World-writable mkdir 0777 on {parts[1]}")
                elif cmd == "socket" and len(parts) >= 4:
                    mode = parts[3]
                    if not re.fullmatch(r"0[0-7]{3}", mode):
                        self.err("init", f"{self.rel(path)}:{lineno}", f"Non-4-digit octal socket mode {mode!r}")
                    elif mode == "0777":
                        self.err("init", f"{self.rel(path)}:{lineno}", f"World-writable socket 0777 on {parts[1]}")
                elif re.search(r"\b0777\b", line):
                    self.err("init", f"{self.rel(path)}:{lineno}", "World-writable 0777 permission forbidden")

                for needle, desc in forbidden_init_paths:
                    if needle in line:
                        self.err("init", f"{self.rel(path)}:{lineno}", f"Forbidden {desc}")

                m_sc = re.match(r"^write\s+/sys/class/thermal/thermal_message/sconfig\s+(\S+)", line)
                if m_sc:
                    sconfig_values.append((self.rel(path), lineno, m_sc.group(1)))

            if in_hwc_service and hwc_has_override and hwc_has_profiles:
                hwc_override_ok = True

        init_or_rootdir_exists = (self.root / "init").is_dir() or (self.root / "rootdir").is_dir()
        if init_or_rootdir_exists:
            if not hwc_override_ok:
                self.err(
                    "init",
                    "init/",
                    "Missing 'service vendor.hwcomposer-3-2' override with 'task_profiles ProcessCapacityHigh HighPerformance'",
                )
            if not sconfig_values:
                self.err(
                    "init",
                    "init/",
                    "Missing 'write /sys/class/thermal/thermal_message/sconfig 6' default thermal baseline",
                )
            else:
                for rel_rc, lineno, val in sconfig_values:
                    if val != "6":
                        self.err(
                            "init",
                            f"{rel_rc}:{lineno}",
                            f"Thermal sconfig defaults to {val!r}; must default to '6' (thermal-nolimits.conf)",
                        )

        parts_xml = self.root / "parts/res/xml/xiaomi_settings.xml"
        px = self.xml_cache.get(parts_xml.resolve())
        if px is not None:
            ns = "{http://schemas.android.com/apk/res/android}"
            for lp in px.iter("ListPreference"):
                if lp.attrib.get(f"{ns}key") == "thermal_profile":
                    dv = lp.attrib.get(f"{ns}defaultValue", "")
                    if dv != "6":
                        self.err(
                            "init",
                            self.rel(parts_xml),
                            f"XiaomiParts thermal_profile defaultValue={dv!r} overrides init sconfig=6; must be '6'",
                        )

    def run_all(self) -> None:
        stages = (
            ("stage01_syntax", self.stage01_syntax),
            ("stage02_ota_firmware", self.stage02_ota_firmware),
            ("stage03_board_device", self.stage03_board_device),
            ("stage04_binary_private", self.stage04_binary_private),
            ("stage05_selinux", self.stage05_selinux),
            ("stage06_vintf_aidl", self.stage06_vintf_aidl),
            ("stage07_xiaomiparts", self.stage07_xiaomiparts),
            ("stage08_thermal_powerhal", self.stage08_thermal_powerhal),
            ("stage09_display_overlays_lmkd", self.stage09_display_overlays_lmkd),
            ("stage10_media_audio_connectivity", self.stage10_media_audio_connectivity),
            ("stage11_generation_wall", self.stage11_generation_wall),
            ("stage12_patches_init_hygiene", self.stage12_patches_init_hygiene),
        )
        for stage_name, fn in stages:
            self._current_stage = stage_name
            fn()


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="12-stage profile-aware offline validator for device/xiaomi/degas (MT6897)."
    )
    parser.add_argument(
        "--root",
        type=Path,
        default=Path("."),
        help="Path to device/xiaomi/degas tree root (default: '.')",
    )
    parser.add_argument(
        "--profile",
        choices=("auto", *PROFILES),
        default="auto",
        help="Target ROM profile (default: auto-detect)",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Fail with non-zero exit code on warnings",
    )
    parser.add_argument(
        "--official",
        action="store_true",
        help="Enforce official-maintainer gates (zero private URLs, zero BUILD_BROKEN_*, zero TARGET_DISABLE_EPPE, AXION_MAINTAINER ordering/handle)",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="Emit machine-readable JSON summary",
    )
    parser.add_argument(
        "--github-annotations",
        action="store_true",
        help="Emit GitHub Actions ::error / ::warning workflow annotations",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    validator = TreeValidator(
        args.root,
        profile=args.profile,
        strict=args.strict,
        official=args.official,
    )
    validator.run_all()

    failed = bool(validator.errors) or (args.strict and bool(validator.warnings))

    if args.as_json:
        print(
            json.dumps(
                {
                    "ok": not failed,
                    "profile": validator.profile,
                    "strict": args.strict,
                    "official": args.official,
                    "summary": {
                        "errors": len(validator.errors),
                        "warnings": len(validator.warnings),
                        "stages_run": len(STAGE_NAMES),
                    },
                    "stages": validator.stage_stats,
                    "errors": validator.errors,
                    "warnings": validator.warnings,
                },
                indent=2,
            )
        )
    else:
        for item in validator.errors:
            if args.github_annotations:
                file_part, _, line_part = item["path"].partition(":")
                loc = f"file={file_part},line={line_part}" if line_part.isdigit() else f"file={file_part}"
                print(f"::error {loc},title={item['stage']}/{item['check']}::{item['message']}")
            else:
                print(f"ERROR [{item['stage']}:{item['check']}] {item['path']}: {item['message']}")
        for item in validator.warnings:
            if args.github_annotations:
                file_part, _, line_part = item["path"].partition(":")
                loc = f"file={file_part},line={line_part}" if line_part.isdigit() else f"file={file_part}"
                print(f"::warning {loc},title={item['stage']}/{item['check']}::{item['message']}")
            else:
                print(f"WARN  [{item['stage']}:{item['check']}] {item['path']}: {item['message']}")
        status = "FAILED" if failed else "PASSED"
        print(
            f"\nValidation {status} (profile={validator.profile}, strict={args.strict}, official={args.official}): "
            f"{len(validator.errors)} error(s), {len(validator.warnings)} warning(s)"
        )

    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
