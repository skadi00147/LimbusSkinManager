"""Classify skin archives and folders (Spec v2 + legacy v1 + private-server guards)."""

from __future__ import annotations

import json
import re
import zipfile
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path, PurePosixPath
from typing import Any, Callable

_HASH_CACHE_RE = re.compile(r"(?:^|/)[0-9a-f]{32}/[0-9a-f]{32}/__data$", re.IGNORECASE)
_BUNDLE_PID_RE = re.compile(r"(?:^|/)p\d{5}.*\.bundle$", re.IGNORECASE)
_FX_BUNDLE_RE = re.compile(r"(?:^|/)fx_[^/]*\.bundle$", re.IGNORECASE)

_LETHE_ONLY_DIRS = (
    "modular_lua/",
    "custom_motions/",
    "motion_appearances/",
    "custom_buffs/",
    "custom_limbus_data/",
    "custom_chapters/",
    "custom_stories/",
    "custom_assistant/",
    "custom_panics/",
    "custom_sepira/",
    "bepinex/",
)

_ADVANCED_FX_KEYS = (
    "fx_custom_sprites",
    "fx_custom_materials",
    "fx_local_materials",
    "fx_local_textures",
    "fx_clone_materials",
    "fx_clone_nodes",
    "fx_node_overrides",
    "fx_clip_color_overrides",
    "extra_effect_bundle_specs",
)

_UNSUPPORTED_FX_KEYS = (
    "extra_effect_bundles",
)

_OFFICIAL_ASSET_DIRS = (
    "illust",
    "sd_frames",
    "spine",
    "locale_patches",
    "custom_limbus_locale",
    "fx_sprites",
    "voice",
    "custom_sounds",
    "optional_voice",
    "assets",
    "locale",
)

_LEGACY_SCRIPT_MARKERS = (
    "install_skin.cmd",
    "restore_vanilla.cmd",
    "install_voice_only.cmd",
    "restore_voice_only.cmd",
)


class PackageCategory(str, Enum):
    """Detected structure category for a skin package (.zip or folder)."""

    OFFICIAL_V2_PACK = "official_v2_pack"
    STANDARD_OFFICIAL = "standard_official"
    LEGACY_OFFICIAL_WITH_SCRIPTS = "legacy_official_with_scripts"
    VOICE_ONLY = "voice_only"
    LETHE_PRIVATE_SERVER = "lethe_private_server"
    RAW_CACHE_REPLACE = "raw_cache_replace"
    LOCALE_OR_FX_ONLY = "locale_or_fx_only"
    ANDROID_MOBILE = "android_mobile"
    LOOSE_LEGACY_NO_MANIFEST = "loose_legacy_no_manifest"
    UNSAFE_ARCHIVE = "unsafe_archive"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class PackageClassification:
    """Result of inspecting a candidate skin archive or folder."""

    category: PackageCategory
    can_import: bool
    title: str
    detail: str
    mod_json_paths: tuple[str, ...] = ()
    pids: tuple[int, ...] = ()
    warnings: tuple[str, ...] = ()
    has_advanced_fx: bool = False
    has_unsupported_fx: bool = False
    is_legacy_with_scripts: bool = False
    is_v2_pack: bool = False
    wav_count: int = 0
    raw_flags: dict[str, Any] = field(default_factory=dict)


def is_safe_archive_member(name: str) -> bool:
    """Reject Zip Slip traversal, drive letters, and absolute paths."""
    if not name or "\x00" in name:
        return False
    norm = name.replace("\\", "/")
    if norm.startswith("/") or (len(norm) >= 2 and norm[1] == ":"):
        return False
    parts = PurePosixPath(norm).parts
    if any(part == ".." for part in parts):
        return False
    return True


def _has_official_assets_under(mod_rel_prefix: str, rel_files: list[str]) -> bool:
    prefix = f"{mod_rel_prefix}/" if mod_rel_prefix else ""
    for rf in rel_files:
        if prefix and not rf.startswith(prefix):
            continue
        sub = rf[len(prefix) :]
        top = sub.split("/", 1)[0].lower()
        if top in _OFFICIAL_ASSET_DIRS:
            return True
    return False


def _v2_manifest_has_advanced_fx(data: dict[str, Any]) -> bool:
    fx = data.get("fx")
    if isinstance(fx, dict):
        if any(
            fx.get(k)
            for k in (
                "custom_sprites",
                "custom_materials",
                "local_materials",
                "local_textures",
                "clone_materials",
                "clone_nodes",
                "node_overrides",
                "clip_color_overrides",
                "shared_bundle_patches",
            )
        ):
            return True
    return any(bool(data.get(k)) for k in _ADVANCED_FX_KEYS)


def _v2_manifest_has_unsupported_fx(data: dict[str, Any]) -> bool:
    has_source_shared = False
    fx = data.get("fx")
    if isinstance(fx, dict) and fx.get("shared_bundle_patches"):
        has_source_shared = True
    if data.get("extra_effect_bundle_specs"):
        has_source_shared = True
    if has_source_shared:
        return False
    priv = data.get("private_server")
    if isinstance(priv, dict) and priv.get("extra_effect_bundles"):
        return True
    return any(bool(data.get(k)) for k in _UNSUPPORTED_FX_KEYS)


def _v2_manifest_has_declared_payload(mod_rel_prefix: str, data: dict[str, Any], lower_files: list[str]) -> bool:
    if _has_official_assets_under(mod_rel_prefix, lower_files):
        return True
    if _v2_manifest_has_advanced_fx(data):
        return True
    fx = data.get("fx")
    if isinstance(fx, dict) and any(
        fx.get(k) for k in ("shadow_specs", "custom_sprites", "custom_materials", "local_materials", "local_textures", "clone_materials", "clone_nodes", "node_overrides", "clip_color_overrides", "shared_bundle_patches")
    ):
        return True
    loc = data.get("locale")
    if isinstance(loc, dict) and any(loc.get(k) for k in ("skill_names", "skill_flavors", "unit_keywords")):
        return True
    if any(data.get(k) for k in ("skill_names", "skill_flavors")):
        return True
    vis = data.get("visual")
    if isinstance(vis, dict) and any(vis.get(k) for k in ("gacksung_static_override", "illust_params", "frame_params", "spine_targets")):
        return True
    combo = data.get("combo")
    if isinstance(combo, dict) and any(combo.get(k) for k in ("mirror_into_hosts", "partners")):
        return True
    return False


def _classify_v2_inventory(
    norm_files: list[str],
    lower_files: list[str],
    manifest_rels: list[str],
    pack_rels: list[str],
    read_json_fn: Callable[[str], dict[str, Any] | None],
    wav_count: int,
    has_lethe_dirs: bool,
    has_dlls: bool,
    has_raw_cache: bool = False,
) -> PackageClassification | None:
    if not manifest_rels and not pack_rels:
        return None

    valid_v2: list[tuple[str, dict[str, Any], int]] = []
    abnormality_v2: list[str] = []
    precompiled_cache_v2: list[str] = []
    errors: list[str] = []
    has_advanced_fx = False
    has_unsupported_fx = False
    warnings: list[str] = []

    for mrel in manifest_rels:
        data = read_json_fn(mrel)
        if not isinstance(data, dict):
            errors.append(f"{mrel}: JSON 解析失败")
            continue
        mod_prefix = mrel.rsplit("/", 1)[0].lower() if "/" in mrel else ""
        has_official_assets = _has_official_assets_under(mod_prefix, lower_files)
        has_payload = _v2_manifest_has_declared_payload(mod_prefix, data, lower_files)

        target = data.get("target")
        if not isinstance(target, dict):
            # Reject precompiled cache-replace bundles that happen to include a flat manifest.json
            if has_raw_cache and not has_official_assets:
                precompiled_cache_v2.append(mrel)
                continue
            # Only tolerate flat target_personality_id inside manifest.json when real official assets/payload exist
            raw_pid = data.get("target_personality_id")
            if raw_pid is not None and has_payload:
                try:
                    pid = int(raw_pid)
                    if _v2_manifest_has_advanced_fx(data):
                        has_advanced_fx = True
                    if _v2_manifest_has_unsupported_fx(data):
                        has_unsupported_fx = True
                    valid_v2.append((mrel, data, pid))
                    continue
                except (TypeError, ValueError):
                    pass
            errors.append(f"{mrel}: 缺少标准 Spec v2 target 字段或有效源资产")
            continue

        kind = str(target.get("kind") or "personality").strip().lower()
        if kind != "personality":
            abnormality_v2.append(mrel)
            continue

        raw_pid = target.get("personality_id")
        try:
            pid = int(raw_pid)
            if pid <= 0:
                raise ValueError("non-positive pid")
        except (TypeError, ValueError):
            errors.append(f"{mrel}: target.personality_id 无效")
            continue

        if has_raw_cache and not has_official_assets:
            precompiled_cache_v2.append(mrel)
            continue

        if _v2_manifest_has_advanced_fx(data):
            has_advanced_fx = True
        if _v2_manifest_has_unsupported_fx(data):
            has_unsupported_fx = True
        valid_v2.append((mrel, data, pid))

    if precompiled_cache_v2 and not valid_v2:
        return PackageClassification(
            category=PackageCategory.RAW_CACHE_REPLACE,
            can_import=False,
            title="检测到预编译缓存直替包（非 Spec v2 纯资产源包）",
            detail=(
                "压缩包虽含 manifest.json，但实际包含成品 __data / 缓存直替文件（及覆盖脚本）且缺少 Spec v2 纯资产目录。"
                "直替包极易在游戏更新或多皮叠装时损坏缓存与汉化，请导入原始 Spec v2 纯资产源包。"
            ),
            mod_json_paths=tuple(precompiled_cache_v2),
            wav_count=wav_count,
        )

    if has_unsupported_fx:
        warnings.append("检测到无源码的私服预编译特效包字段（extra_effect_bundles），官服将忽略该字段。")

    if abnormality_v2 and not valid_v2:
        return PackageClassification(
            category=PackageCategory.LETHE_PRIVATE_SERVER,
            can_import=False,
            title="检测到 Lethe 私服 / 非人格目标 Spec v2 包",
            detail=(
                "manifest.json 的 target.kind 为 abnormality / 非官服人格目标，"
                "仅限 Lethe 私服使用，无法用于 Steam 官服人格替换。"
            ),
            mod_json_paths=tuple(abnormality_v2),
            warnings=tuple(warnings),
            has_advanced_fx=has_advanced_fx,
            has_unsupported_fx=has_unsupported_fx,
            is_v2_pack=True,
            wav_count=wav_count,
        )

    if valid_v2:
        if has_lethe_dirs or has_dlls:
            warnings.append("检测到目录中附带私服插件/脚本（DLL/BepInEx/Lua），导入时将被忽略。")
        if abnormality_v2:
            warnings.append(f"已忽略 {len(abnormality_v2)} 个非人格目标（如异想体）皮肤条目。")
        pids = tuple(sorted({pid for _, _, pid in valid_v2}))
        fx_note = "，含高阶特效(FX)" if has_advanced_fx else ""
        return PackageClassification(
            category=PackageCategory.OFFICIAL_V2_PACK,
            can_import=True,
            title="标准 Steam 官服皮肤包 (Spec v2)",
            detail=f"识别到 {len(valid_v2)} 个 Spec v2 皮肤条目，含 {wav_count} 条语音{fx_note}，无冗余安装脚本。",
            mod_json_paths=tuple(m for m, _, _ in valid_v2),
            pids=pids,
            warnings=tuple(warnings),
            has_advanced_fx=has_advanced_fx,
            has_unsupported_fx=has_unsupported_fx,
            is_v2_pack=True,
            wav_count=wav_count,
        )

    if errors:
        return PackageClassification(
            category=PackageCategory.UNKNOWN,
            can_import=False,
            title="Spec v2 清单解析失败",
            detail="检测到 manifest.json / pack.json，但清单内容无效：" + "；".join(errors),
            is_v2_pack=True,
            wav_count=wav_count,
        )
    return None


def _classify_inventory(
    rel_files: list[str],
    read_json_fn: Callable[[str], dict[str, Any] | None],
) -> PackageClassification:
    norm_files = sorted({f.replace("\\", "/").lstrip("./") for f in rel_files if f and not f.endswith("/")})
    lower_files = [f.lower() for f in norm_files]

    # 1. Android / mobile builds
    has_android = any(
        lf.endswith((".apk", ".obb"))
        or lf.startswith("android/")
        or "/android/" in lf
        or "com.projectmoon.limbuscompany" in lf
        or lf.endswith("libil2cpp.so")
        or "/arm64-v8a/" in lf
        for lf in lower_files
    )
    if has_android:
        return PackageClassification(
            category=PackageCategory.ANDROID_MOBILE,
            can_import=False,
            title="检测到安卓移动端资源包",
            detail="压缩包内包含 .apk/.obb/Android 或移动端二进制文件，本管理器仅支持 PC Steam 官方客户端。",
        )

    ignored_parts = {"__pycache__", ".venv", "venv", ".state", ".git", "build"}
    wav_count = sum(1 for lf in lower_files if lf.endswith(".wav"))
    has_lethe_dirs = any(any(d in lf or lf.startswith(d) for d in _LETHE_ONLY_DIRS) for lf in lower_files)
    has_break_parts = any(lf.startswith("break_parts/") or "/break_parts/" in lf for lf in lower_files)
    has_dlls = any(lf.endswith(".dll") and "/runtime/" not in lf for lf in lower_files)
    has_skin_compat = any(lf.endswith("/skin_compat.json") or lf == "skin_compat.json" for lf in lower_files)
    has_custom_app_bundle = any("custom_appearance/" in lf and lf.endswith(".bundle") for lf in lower_files)
    has_raw_cache = any(
        lf.endswith("/__data") or lf == "__data" or _HASH_CACHE_RE.search(lf) or _BUNDLE_PID_RE.search(lf)
        for lf in lower_files
    )

    # 2. First-class Spec v2 discovery (pack.json + skins/*/manifest.json or single manifest.json)
    manifest_v2_rels: list[str] = []
    pack_v2_rels: list[str] = []
    mod_json_rels: list[str] = []

    for rf in norm_files:
        parts = rf.split("/")
        if any(p.lower() in ignored_parts or p.startswith("_template") for p in parts[:-1]):
            continue
        fname_l = parts[-1].lower()
        if fname_l == "manifest.json":
            manifest_v2_rels.append(rf)
        elif fname_l == "pack.json":
            pack_v2_rels.append(rf)
        elif fname_l == "mod.json":
            mod_json_rels.append(rf)

    v2_res = _classify_v2_inventory(
        norm_files,
        lower_files,
        manifest_v2_rels,
        pack_v2_rels,
        read_json_fn,
        wav_count,
        has_lethe_dirs,
        has_dlls,
        has_raw_cache=has_raw_cache,
    )
    if v2_res is not None:
        return v2_res

    # 3. Legacy v1 mod.json discovery
    valid_manifests: list[tuple[str, dict[str, Any]]] = []
    lethe_abno_manifests: list[tuple[str, dict[str, Any]]] = []
    invalid_manifest_errors: list[str] = []
    for mrel in mod_json_rels:
        data = read_json_fn(mrel)
        if not isinstance(data, dict):
            invalid_manifest_errors.append(f"{mrel}: JSON 解析失败")
            continue
        is_abno_or_lethe_only_schema = (
            data.get("target_abnormality_id") is not None
            or bool(data.get("enemy_ids"))
            or (data.get("target_personality_id") is None and bool(data.get("lethe_bundle_name")))
        )
        if is_abno_or_lethe_only_schema and data.get("target_personality_id") is None:
            lethe_abno_manifests.append((mrel, data))
            continue
        raw_pid = data.get("target_personality_id")
        if raw_pid is None:
            invalid_manifest_errors.append(f"{mrel}: 缺少 target_personality_id")
            continue
        try:
            int(raw_pid)
        except (TypeError, ValueError):
            invalid_manifest_errors.append(f"{mrel}: target_personality_id 无效")
            continue
        valid_manifests.append((mrel, data))

    if valid_manifests:
        usable_mods: list[tuple[str, dict[str, Any]]] = []
        lethe_only_mods: list[str] = []
        warnings: list[str] = []
        has_advanced_fx = False
        has_unsupported_fx = False

        for mrel, data in valid_manifests:
            mod_prefix = mrel.rsplit("/", 1)[0] if "/" in mrel else ""
            has_official_assets = _has_official_assets_under(mod_prefix, lower_files)
            is_opt_sync = bool(data.get("optional_sync", False)) or bool(data.get("partner_mods"))
            has_text_rules = bool(data.get("skill_names") or data.get("skill_flavors"))
            if _v2_manifest_has_advanced_fx(data):
                has_advanced_fx = True
            if _v2_manifest_has_unsupported_fx(data):
                has_unsupported_fx = True

            is_lethe_compiled_only = (
                not has_official_assets
                and not is_opt_sync
                and not has_text_rules
                and (
                    has_skin_compat
                    or has_custom_app_bundle
                    or bool(data.get("lethe_bundle_name"))
                    or bool(data.get("u1_sprites_dir"))
                )
            )
            if is_lethe_compiled_only:
                lethe_only_mods.append(mrel)
            else:
                usable_mods.append((mrel, data))

        if has_unsupported_fx:
            warnings.append("检测到无源码的私服预编译特效包字段（extra_effect_bundles），官服将忽略该字段。")

        if not usable_mods and (lethe_only_mods or has_lethe_dirs or has_dlls or has_skin_compat):
            return PackageClassification(
                category=PackageCategory.LETHE_PRIVATE_SERVER,
                can_import=False,
                title="检测到 Lethe 私服 / BepInEx 专用 Mod",
                detail=(
                    "该包包含私服编译产物（custom_appearance/*.bundle / skin_compat.json / DLL / Lua 等）"
                    "且缺少官服源码素材，无法直接用于 Steam 官服。"
                    "请部署到 Lethe 私服，或使用发行厂 stage_release 转换为官服包。"
                ),
                mod_json_paths=tuple(m for m, _ in valid_manifests),
                pids=tuple(sorted({int(d["target_personality_id"]) for _, d in valid_manifests})),
                warnings=tuple(warnings),
                has_advanced_fx=has_advanced_fx,
                has_unsupported_fx=has_unsupported_fx,
                wav_count=wav_count,
            )

        if has_lethe_dirs or has_dlls:
            warnings.append("检测到目录中附带私服插件/脚本（DLL/BepInEx/Lua），导入时将被忽略，仅提取官服可用素材。")

        has_legacy_scripts = any(
            lf.startswith("installer/")
            or "/installer/" in lf
            or lf.split("/")[-1] in _LEGACY_SCRIPT_MARKERS
            for lf in lower_files
        )
        pids = tuple(sorted({int(d["target_personality_id"]) for _, d in usable_mods}))

        if has_legacy_scripts:
            warnings.append("检测到旧版自带脚本（installer/*.cmd），导入时将自动剥离并统一由管理器执行。")
            return PackageClassification(
                category=PackageCategory.LEGACY_OFFICIAL_WITH_SCRIPTS,
                can_import=True,
                title="检测到旧版官服皮肤包（含安装脚本）",
                detail=f"识别到 {len(usable_mods)} 个官服可用 Mod 配置与 {wav_count} 条语音，将自动跳过旧版脚本与 .cmd 仅导入素材。",
                mod_json_paths=tuple(m for m, _ in usable_mods),
                pids=pids,
                warnings=tuple(warnings),
                has_advanced_fx=has_advanced_fx,
                has_unsupported_fx=has_unsupported_fx,
                is_legacy_with_scripts=True,
                wav_count=wav_count,
            )

        return PackageClassification(
            category=PackageCategory.STANDARD_OFFICIAL,
            can_import=True,
            title="标准 Steam 官服皮肤包 (v1)",
            detail=f"识别到 {len(usable_mods)} 个官服可用 Mod 配置，含 {wav_count} 条语音。",
            mod_json_paths=tuple(m for m, _ in usable_mods),
            pids=pids,
            warnings=tuple(warnings),
            has_advanced_fx=has_advanced_fx,
            has_unsupported_fx=has_unsupported_fx,
            is_legacy_with_scripts=False,
            wav_count=wav_count,
        )

    # 4. Private server bundle/plugin/abnormality package without official personality mod.json
    if lethe_abno_manifests or has_break_parts or has_lethe_dirs or has_dlls or has_skin_compat or has_custom_app_bundle:
        return PackageClassification(
            category=PackageCategory.LETHE_PRIVATE_SERVER,
            can_import=False,
            title="检测到 Lethe 私服 / 异想体 / BepInEx 专用包",
            detail=(
                "该压缩包为私服客户端或异想体 Boss 专用格式"
                "（含 target_abnormality_id / break_parts / BepInEx / DLL / skin_compat.json / custom_appearance/*.bundle 或 Lua 扩展），"
                "与 Steam 官服零注入人格替换体系不兼容。"
            ),
            mod_json_paths=tuple(m for m, _ in lethe_abno_manifests),
            wav_count=wav_count,
        )

    # 5. Raw Unity cache / direct-replace __data or .bundle package
    has_raw_cache = any(
        lf.endswith("/__data") or lf == "__data" or _HASH_CACHE_RE.search(lf) or _BUNDLE_PID_RE.search(lf)
        for lf in lower_files
    )
    if has_raw_cache:
        return PackageClassification(
            category=PackageCategory.RAW_CACHE_REPLACE,
            can_import=False,
            title="检测到缓存直替包（__data / .bundle）",
            detail=(
                "该包直接包含成品 __data 或 pXXXXX.bundle，而非可重排的源码素材（manifest.json/mod.json + 素材）。"
                "直替覆盖极易在游戏更新或叠装时损坏缓存，本管理器不接受直替包导入。"
            ),
            wav_count=wav_count,
        )

    # 6. Standalone localization / FX pack
    has_locale_or_fx = any(
        lf.startswith(("lang/", "llc_zh-cn/", "localize/", "extra_effects/"))
        or "/lang/" in lf
        or "/llc_zh-cn/" in lf
        or _FX_BUNDLE_RE.search(lf)
        for lf in lower_files
    )
    if has_locale_or_fx:
        return PackageClassification(
            category=PackageCategory.LOCALE_OR_FX_ONLY,
            can_import=False,
            title="检测到独立汉化包或独立特效包",
            detail=(
                "该包仅含 Lang/LLC 汉化文本或独立 fx_*.bundle 特效，不含单人格皮肤清单。"
                "若是零协汉化包请使用零协工具箱安装；若是特效包暂不支持单独导入。"
            ),
            wav_count=wav_count,
        )

    # 7. Loose voice-only WAV package
    has_images_or_spine = any(lf.endswith((".png", ".jpg", ".jpeg", ".atlas", ".skel")) for lf in lower_files)
    if wav_count > 0 and not has_images_or_spine:
        return PackageClassification(
            category=PackageCategory.VOICE_ONLY,
            can_import=True,
            title="纯语音扩展包（WAV）",
            detail=f"未发现皮肤清单，但检测到 {wav_count} 条 .wav 语音文件，可按文件名内 5 位人格 ID 自动分拣。",
            wav_count=wav_count,
        )

    # 8. Loose images/spine without mod.json
    if has_images_or_spine:
        extra = f"（清单错误: {'; '.join(invalid_manifest_errors)}）" if invalid_manifest_errors else ""
        return PackageClassification(
            category=PackageCategory.LOOSE_LEGACY_NO_MANIFEST,
            can_import=False,
            title="检测到缺清单的散装旧包 / 散图包",
            detail=(
                f"仅发现图片或 Spine 散图，缺少有效的 manifest.json / mod.json 配置{extra}。"
                "管理器无法判断目标人格 ID 与坐标参数，请确认是否下载错包或联系作者按规范打包。"
            ),
            wav_count=wav_count,
        )

    return PackageClassification(
        category=PackageCategory.UNKNOWN,
        can_import=False,
        title="未识别到有效皮肤包结构",
        detail="压缩包或目录内未发现 Spec v2 清单 (manifest.json)、v1 清单 (mod.json)、可用视觉素材或语音文件。",
        wav_count=wav_count,
    )


def classify_zip(zip_path: Path) -> PackageClassification:
    """Inspect a .zip archive safely without extracting files to disk."""
    with zipfile.ZipFile(zip_path, "r") as zf:
        members: list[str] = []
        for info in zf.infolist():
            if not is_safe_archive_member(info.filename):
                return PackageClassification(
                    category=PackageCategory.UNSAFE_ARCHIVE,
                    can_import=False,
                    title="压缩包存在非法路径（Zip Slip 拦截）",
                    detail=f"检测到越权或绝对路径条目：{info.filename}，已拒绝读取以保护本机文件安全。",
                )
            if not info.is_dir():
                members.append(info.filename)

        norm_map = {m.replace("\\", "/").lstrip("./"): m for m in members}

        def _read_json(rel: str) -> dict[str, Any] | None:
            orig = norm_map.get(rel)
            if not orig:
                return None
            info = zf.getinfo(orig)
            if info.file_size > 2 * 1024 * 1024:
                return None
            try:
                raw = zf.read(orig).decode("utf-8-sig")
                obj = json.loads(raw)
                return obj if isinstance(obj, dict) else None
            except Exception:
                return None

        return _classify_inventory(members, _read_json)


def classify_directory(dir_path: Path) -> PackageClassification:
    """Inspect an extracted skin directory before importing."""
    rel_files: list[str] = []
    for item in dir_path.rglob("*"):
        if item.is_file():
            rel_files.append(item.relative_to(dir_path).as_posix())

    def _read_json(rel: str) -> dict[str, Any] | None:
        target = dir_path / rel
        if not target.is_file() or target.stat().st_size > 2 * 1024 * 1024:
            return None
        try:
            obj = json.loads(target.read_text(encoding="utf-8-sig"))
            return obj if isinstance(obj, dict) else None
        except Exception:
            return None

    return _classify_inventory(rel_files, _read_json)


def classify_package(path: Path) -> PackageClassification:
    """Classify either a .zip archive or a directory."""
    if path.is_dir():
        return classify_directory(path)
    return classify_zip(path)
