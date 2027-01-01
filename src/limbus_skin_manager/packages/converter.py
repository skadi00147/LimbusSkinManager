"""Lossless converter from legacy v1 skin packages (with scripts & *_sync shells) to Spec v2 pure-asset packs."""

from __future__ import annotations

import json
import re
import shutil
import tempfile
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..core.manifest import is_version_below
from .classifier import PackageCategory, PackageClassification, classify_package
from .importer import _extract_zip_filtered, _is_optional_sync, _should_skip_rel_path

_PID_TOKEN_RE = re.compile(r"(?:^|[_-])(\d{5})(?:[_-]|$)")

# Files/folders inside locale_patches that belong to shared optional Buff/Keyword tables
_SHARED_LOCALE_TOKENS = (
    "buflist",
    "bufflist",
    "keywordlist",
    "unitkeyword",
    "characterlist",
    "_buffs",
)

# Private-server passthrough / high-risk global keys moved into manifest["private_server"]
_PRIVATE_SERVER_KEYS = (
    "lethe_bundle_name",
    "vanilla_appearance_id",
    "vanilla_normal_cg_key",
    "appearance_overrides",
    "u1_sprites_dir",
    "unit_keyword_overrides",
    "character_name_override",
    "voice_dlg_overrides",
    "extra_effect_bundles",
    "builtin_effect_patches",
    "unit_keywords",
    "custom_bundle_name",
    "custom_u3_spine",
    "u3_gacksung_prefab",
    "story_cg_overrides",
)

_LOCALE_LANG_PREFIXES = {"en", "cn", "kr", "jp", "zh-cn", "llc_zh-cn"}


def _strip_locale_lang_prefix(rel_path: Path) -> Path:
    """Strip single leading language folder (e.g. EN/personalityList/x.json -> personalityList/x.json)."""
    parts = rel_path.parts
    if len(parts) >= 3 and parts[0].lower() in _LOCALE_LANG_PREFIXES:
        return Path(*parts[1:])
    return rel_path


def _normalize_v2_shared_bundle_patch(raw_spec: dict[str, Any]) -> dict[str, Any]:
    """Convert v1 extra_effect_bundle_specs item into Spec v2 fx.shared_bundle_patches schema."""
    query = str(raw_spec.get("source_bundle_query") or raw_spec.get("bundle_query") or "").strip()
    raw_scopes = raw_spec.get("scope_prefabs")
    if raw_scopes is None:
        raw_scopes = raw_spec.get("keep_container_prefabs")
    scopes = [str(s).strip() for s in (raw_scopes or []) if str(s).strip()]
    out: dict[str, Any] = {
        "source_bundle_query": query,
        "scope_prefabs": scopes,
    }
    sp = list(raw_spec.get("custom_sprites") or raw_spec.get("fx_custom_sprites") or [])
    mt = list(raw_spec.get("custom_materials") or raw_spec.get("fx_custom_materials") or [])
    no = list(raw_spec.get("node_overrides") or raw_spec.get("fx_node_overrides") or [])
    if sp:
        out["custom_sprites"] = sp
    if mt:
        out["custom_materials"] = mt
    if no:
        out["node_overrides"] = no
    return out


class PackageConversionError(RuntimeError):
    """Raised when a package cannot be converted to Spec v2."""

    def __init__(self, reason: str, classification: PackageClassification | None = None) -> None:
        self.classification = classification
        super().__init__(reason)


@dataclass(frozen=True)
class ConversionReport:
    """Summary of a v1 -> Spec v2 package conversion."""

    pack_id: str
    pack_name: str
    output_path: Path
    as_zip: bool
    converted_skins: tuple[str, ...]
    merged_sync_hosts: dict[str, list[int]] = field(default_factory=dict)
    voice_counts_by_skin: dict[str, int] = field(default_factory=dict)
    exclusive_locale_files: int = 0
    shared_locale_files: int = 0
    warnings: tuple[str, ...] = field(default_factory=tuple)


def _infer_illust_tier(illust_dir: Path | None, spine_targets: dict[str, Any]) -> str:
    if illust_dir is None or not illust_dir.is_dir():
        return "none"
    pngs = [p.stem.lower() for p in illust_dir.glob("*.png")]
    if not pngs:
        return "none"
    has_u3 = any("gacksung" in s or "awaken" in s for s in pngs)
    has_graphic_spine = any(str(v).lower() == "graphic" for v in (spine_targets or {}).values())
    if has_u3 or has_graphic_spine:
        return "u1_and_u3"
    return "u1_only"


def _is_shared_locale_rel(rel_path: Path) -> bool:
    low = rel_path.as_posix().lower()
    return any(tok in low for tok in _SHARED_LOCALE_TOKENS)


def _copy_if_files(src: Path, dst: Path) -> int:
    if not src.is_dir():
        return 0
    copied = 0
    for item in sorted(src.rglob("*")):
        if not item.is_file():
            continue
        rel = item.relative_to(src)
        if _should_skip_rel_path(rel.parts):
            continue
        target = dst / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(item, target)
        copied += 1
    return copied


def _sanitize_slug(raw: str, fallback: str) -> str:
    cleaned = re.sub(r'[<>:"/\\|?*\s]+', "_", raw.strip()).strip("_")
    return cleaned or fallback


def _convert_tree_to_v2(
    src_root: Path,
    pack_out_dir: Path,
    classification: PackageClassification,
    source_stem: str,
    allow_experimental_fx: bool,
) -> ConversionReport:
    warnings: list[str] = list(classification.warnings)

    mod_jsons = sorted(src_root.rglob("mod.json"), key=lambda p: len(p.parts))
    core_entries: list[tuple[Path, dict[str, Any]]] = []
    sync_entries: list[tuple[Path, dict[str, Any]]] = []

    for mj in mod_jsons:
        mdir = mj.parent
        rel_parts = mj.relative_to(src_root).parts
        if _should_skip_rel_path(rel_parts) or mdir.name.startswith("_template"):
            continue
        try:
            raw = json.loads(mj.read_text(encoding="utf-8-sig"))
        except Exception:
            continue
        if not isinstance(raw, dict) or raw.get("target_personality_id") is None:
            continue

        if _is_optional_sync(raw, mdir):
            sync_entries.append((mdir, raw))
        else:
            core_entries.append((mdir, raw))

    if not core_entries:
        raise PackageConversionError("源包内未发现有效的核心皮肤 mod.json（不能仅含空壳连携配置）。", classification=classification)

    # Reverse-merge empty optional_sync shells into corresponding core skins' combo.mirror_into_hosts
    core_dir_names = {mdir.name for mdir, _ in core_entries}
    mirror_hosts_by_core: dict[str, set[int]] = {mdir.name: set() for mdir, _ in core_entries}

    for sync_dir, sync_raw in sync_entries:
        host_pid = int(sync_raw["target_personality_id"])
        partners = [Path(str(p)).name for p in (sync_raw.get("partner_mods") or []) if str(p).strip()]
        matched = [p for p in partners if p in mirror_hosts_by_core]
        if not matched:
            matched = list(core_dir_names)
        for core_name in matched:
            mirror_hosts_by_core[core_name].add(host_pid)
        warnings.append(
            f"已将空壳连携目录 {sync_dir.name} (host={host_pid}) 归并进主力皮肤 combo.mirror_into_hosts，不再保留空壳目录。"
        )

    # Prepare voice WAV routing pool from standalone top-level optional_voice/ etc.
    core_by_pid: dict[int, list[str]] = {}
    for mdir, raw in core_entries:
        core_by_pid.setdefault(int(raw["target_personality_id"]), []).append(mdir.name)

    loose_wavs_by_core: dict[str, list[Path]] = {mdir.name: [] for mdir, _ in core_entries}
    unmatched_wavs: list[Path] = []

    for wav in sorted(src_root.rglob("*.wav")):
        rel_parts = wav.relative_to(src_root).parts
        if _should_skip_rel_path(rel_parts):
            continue
        # WAVs already inside a core mod directory will be copied directly per-skin below
        if any((p / "mod.json").is_file() for p in wav.parents if p != src_root.parent):
            continue
        found_pids = {int(m.group(1)) for m in _PID_TOKEN_RE.finditer(wav.stem.lower())}
        targets: list[str] = []
        for fpid in found_pids:
            targets.extend(core_by_pid.get(fpid, []))
        if not targets and len(core_entries) == 1:
            targets = [core_entries[0][0].name]
        if targets:
            for cname in targets:
                loose_wavs_by_core[cname].append(wav)
        else:
            unmatched_wavs.append(wav)

    if unmatched_wavs:
        fallback_core = core_entries[0][0].name
        loose_wavs_by_core[fallback_core].extend(unmatched_wavs)
        warnings.append(
            f"有 {len(unmatched_wavs)} 条独立 WAV 未能从文件名匹配到 PID，已安全保留至 {fallback_core}/voice/ 以免丢失。"
        )

    if pack_out_dir.exists():
        shutil.rmtree(pack_out_dir)
    pack_out_dir.mkdir(parents=True, exist_ok=True)
    skins_root = pack_out_dir / "skins"
    skins_root.mkdir(parents=True, exist_ok=True)

    converted_skins: list[str] = []
    merged_sync_hosts: dict[str, list[int]] = {}
    voice_counts: dict[str, int] = {}
    exclusive_total = 0
    shared_total = 0
    first_preview_src: Path | None = None

    for mdir, raw in core_entries:
        pid = int(raw["target_personality_id"])
        skin_id = _sanitize_slug(mdir.name, f"{pid}_skin")
        skin_dst = skins_root / skin_id
        skin_dst.mkdir(parents=True, exist_ok=True)

        # Assets mapping
        illust_dst = skin_dst / "assets" / "illust"
        sd_dst = skin_dst / "assets" / "sd_frames"
        spine_dst = skin_dst / "assets" / "spine"
        fx_dst = skin_dst / "assets" / "fx"

        has_illust = _copy_if_files(mdir / "illust", illust_dst) > 0
        has_sd = _copy_if_files(mdir / "sd_frames", sd_dst) > 0
        has_spine = _copy_if_files(mdir / "spine", spine_dst) > 0
        has_fx = _copy_if_files(mdir / "fx_sprites", fx_dst) > 0

        # Preview image detection
        preview_rel = ""
        for cand_prev in (mdir / "preview.png", mdir / "illust" / f"{pid}_normal_profile.png"):
            if cand_prev.is_file():
                shutil.copy2(cand_prev, skin_dst / "preview.png")
                preview_rel = "preview.png"
                if first_preview_src is None:
                    first_preview_src = cand_prev
                break

        # Locale splitting into locale/exclusive vs locale/shared_optional
        excl_dst = skin_dst / "locale" / "exclusive"
        shared_dst = skin_dst / "locale" / "shared_optional"
        skin_excl_count = 0
        skin_shared_count = 0
        for loc_sub in ("locale_patches", "custom_limbus_locale"):
            loc_src = mdir / loc_sub
            if not loc_src.is_dir():
                continue
            for jf in sorted(loc_src.rglob("*.json")):
                rel_loc = jf.relative_to(loc_src)
                if loc_sub == "custom_limbus_locale":
                    rel_loc = _strip_locale_lang_prefix(rel_loc)
                if _is_shared_locale_rel(rel_loc):
                    out_jf = shared_dst / rel_loc
                    skin_shared_count += 1
                    shared_total += 1
                else:
                    out_jf = excl_dst / rel_loc
                    skin_excl_count += 1
                    exclusive_total += 1
                out_jf.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(jf, out_jf)

        # Voice collection (per-mod voice/ + routed optional_voice WAVs)
        voice_dst = skin_dst / "voice"
        v_seen: set[str] = set()
        for v_sub in ("voice", "custom_sounds/Voice", "optional_voice/custom_sounds/Voice"):
            v_src = mdir / v_sub
            if v_src.is_dir():
                for wf in sorted(v_src.rglob("*.wav")):
                    voice_dst.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(wf, voice_dst / wf.name)
                    v_seen.add(wf.name.lower())
        for wf in loose_wavs_by_core.get(mdir.name, []):
            voice_dst.mkdir(parents=True, exist_ok=True)
            shutil.copy2(wf, voice_dst / wf.name)
            v_seen.add(wf.name.lower())
        voice_counts[skin_id] = len(v_seen)

        # Private-server drawer & clean v2 sections
        private_drawer: dict[str, Any] = {}
        for pkey in _PRIVATE_SERVER_KEYS:
            if pkey in raw and raw[pkey] not in (None, "", {}, []):
                private_drawer[pkey] = raw[pkey]
        if raw.get("unit_keywords"):
            warnings.append(
                f"{skin_id}: 已将原顶层高危 unit_keywords 隔离收进 private_server 抽屉（官服默认不再触碰全局词条）。"
            )

        spine_targets = dict(raw.get("spine_targets") or {})
        illust_tier = _infer_illust_tier(illust_dst if has_illust else None, spine_targets)
        mirror_hosts = sorted(mirror_hosts_by_core.get(mdir.name, set()))
        merged_sync_hosts[skin_id] = mirror_hosts
        partners = [str(x).strip() for x in (raw.get("partner_mods") or []) if str(x).strip()]

        capabilities: list[str] = []
        if has_illust:
            capabilities.append("illust")
        if has_sd:
            capabilities.append("sd_frames")
        if has_spine:
            capabilities.append("spine")
        if skin_excl_count > 0 or raw.get("skill_names") or raw.get("skill_flavors"):
            capabilities.append("locale_exclusive")
        if skin_shared_count > 0:
            capabilities.append("locale_shared_optional")
        if v_seen:
            capabilities.append("voice_wav")
        if mirror_hosts or partners:
            capabilities.append("combo_mirror")

        raw_shared_specs = [
            _normalize_v2_shared_bundle_patch(x)
            for x in (raw.get("extra_effect_bundle_specs") or [])
            if isinstance(x, dict)
        ]
        custom_fx_sprites = list(raw.get("fx_custom_sprites") or [])
        custom_fx_materials = list(raw.get("fx_custom_materials") or [])
        local_fx_materials = list(raw.get("fx_local_materials") or [])
        local_fx_textures = list(raw.get("fx_local_textures") or [])
        clone_fx_materials = list(raw.get("fx_clone_materials") or [])
        clone_fx_nodes = list(raw.get("fx_clone_nodes") or [])
        fx_node_overrides = list(raw.get("fx_node_overrides") or [])
        fx_clip_color_overrides = list(raw.get("fx_clip_color_overrides") or [])
        if custom_fx_sprites:
            capabilities.append("fx_custom_sprites")
        if custom_fx_materials:
            capabilities.append("fx_custom_materials")
        if local_fx_materials:
            capabilities.append("fx_local_materials")
        if local_fx_textures:
            capabilities.append("fx_local_textures")
        if clone_fx_materials:
            capabilities.append("fx_clone_materials")
        if clone_fx_nodes:
            capabilities.append("fx_clone_nodes")
        if fx_node_overrides:
            capabilities.append("fx_node_overrides")
        if fx_clip_color_overrides:
            capabilities.append("fx_clip_color_overrides")
        if raw_shared_specs:
            capabilities.append("fx_shared_bundles")

        fx_section: dict[str, Any] = {
            "dir": "assets/fx" if has_fx else "",
            "shadow_specs": list(raw.get("fx_shadow_specs") or raw.get("fx_shadow_sprites") or []),
            "custom_sprites": custom_fx_sprites,
            "custom_materials": custom_fx_materials,
            "local_materials": local_fx_materials,
            "local_textures": local_fx_textures,
            "clone_materials": clone_fx_materials,
            "clone_nodes": clone_fx_nodes,
            "node_overrides": fx_node_overrides,
            "clip_color_overrides": fx_clip_color_overrides,
            "shared_bundle_patches": raw_shared_specs,
        }

        frame_params_raw = dict(raw.get("frame_params") or {})
        has_custom_pivot = any(
            isinstance(fp, dict) and (fp.get("pivot_x") is not None or fp.get("pivot_y") is not None)
            for fp in frame_params_raw.values()
        )
        compat_section: dict[str, Any] = {
            "targets": ["steam_official", "lethe"],
            "capabilities": capabilities,
        }
        min_ver = str(raw.get("min_manager_version") or "").strip()
        if fx_clip_color_overrides and (not min_ver or is_version_below(min_ver, "2.6.2")):
            min_ver = "2.6.2"
        if has_custom_pivot and (not min_ver or is_version_below(min_ver, "2.6.3")):
            min_ver = "2.6.3"
        if min_ver:
            compat_section["min_manager_version"] = min_ver

        visual_section: dict[str, Any] = {
            "illust_dir": "assets/illust" if has_illust else "",
            "sd_frames_dir": "assets/sd_frames" if has_sd else "",
            "spine_dir": "assets/spine" if has_spine else "",
            "force_rgba32_atlas": bool(raw.get("force_rgba32_atlas", False)),
            "illust_params": dict(raw.get("illust_params") or {}),
            "frame_params": frame_params_raw,
            "spine_targets": spine_targets,
        }
        raw_gs = raw.get("gacksung_static_override")
        if raw_gs:
            if isinstance(raw_gs, str):
                gs_img = raw_gs.strip()
                if gs_img.lower().startswith("illust/"):
                    gs_img = "assets/" + gs_img
                visual_section["gacksung_static_override"] = {"enabled": True, "image": gs_img}
            elif isinstance(raw_gs, dict):
                gs_copy = dict(raw_gs)
                gs_img = str(gs_copy.get("image") or "").strip()
                if gs_img.lower().startswith("illust/"):
                    gs_copy["image"] = "assets/" + gs_img
                visual_section["gacksung_static_override"] = gs_copy

        manifest_v2: dict[str, Any] = {
            "schema_version": 2,
            "meta": {
                "skin_id": skin_id,
                "mod_id": str(raw.get("mod_id") or raw.get("id") or skin_id),
                "display_name": str(raw.get("name") or skin_id),
                "character_label": f"PID {pid}",
                "version": str(raw.get("version") or "1.0.0"),
                "author": str(raw.get("author") or "skadi00147"),
                "description": str(raw.get("notes") or raw.get("description") or ""),
                "illust_tier": illust_tier,
                "preview": preview_rel,
                "enabled": bool(raw.get("enabled", True)),
                "priority": int(raw.get("priority", 100)),
            },
            "target": {
                "kind": "personality",
                "personality_id": pid,
            },
            "compat": compat_section,
            "visual": visual_section,
            "combo": {
                "partners": partners,
                "mirror_into_hosts": mirror_hosts,
            },
            "locale": {
                "exclusive_dir": "locale/exclusive" if skin_excl_count > 0 else "",
                "shared_optional_dir": "locale/shared_optional" if skin_shared_count > 0 else "",
                "skill_names": dict(raw.get("skill_names") or {}),
                "skill_flavors": dict(raw.get("skill_flavors") or {}),
            },
            "voice": {
                "dir": "voice" if v_seen else "",
                "bank_hints": [],
            },
            "fx": fx_section,
            "private_server": private_drawer,
        }
        (skin_dst / "manifest.json").write_text(
            json.dumps(manifest_v2, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        converted_skins.append(skin_id)

    # Top-level pack.json + optional preview.png
    first_raw = core_entries[0][1]
    pack_id = _sanitize_slug(source_stem if len(core_entries) > 1 else converted_skins[0], "limbus_v2_pack")
    pack_name = (
        " / ".join(str(r.get("name") or m.name) for m, r in core_entries)
        if len(core_entries) > 1
        else str(first_raw.get("name") or converted_skins[0])
    )
    pack_preview = ""
    if first_preview_src is not None and first_preview_src.is_file():
        shutil.copy2(first_preview_src, pack_out_dir / "preview.png")
        pack_preview = "preview.png"

    pack_json: dict[str, Any] = {
        "schema_version": 2,
        "pack_id": pack_id,
        "name": pack_name,
        "version": str(first_raw.get("version") or "1.0.0"),
        "author": str(first_raw.get("author") or "skadi00147"),
        "description": str(first_raw.get("notes") or f"Converted from {source_stem} to Spec v2 pure-asset pack"),
        "preview": pack_preview,
        "compat_targets": ["steam_official", "lethe"],
        "skins": converted_skins,
    }
    (pack_out_dir / "pack.json").write_text(
        json.dumps(pack_json, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    for license_name in ("LICENSE", "README.md"):
        for cand in (src_root / license_name, *src_root.glob(f"*/{license_name}")):
            if cand.is_file():
                shutil.copy2(cand, pack_out_dir / license_name)
                break

    return ConversionReport(
        pack_id=pack_id,
        pack_name=pack_name,
        output_path=pack_out_dir,
        as_zip=False,
        converted_skins=tuple(converted_skins),
        merged_sync_hosts=merged_sync_hosts,
        voice_counts_by_skin=voice_counts,
        exclusive_locale_files=exclusive_total,
        shared_locale_files=shared_total,
        warnings=tuple(warnings),
    )


def convert_package_to_v2(
    src_path: Path,
    out_path: Path,
    *,
    as_zip: bool = True,
    allow_experimental_fx: bool = True,
) -> ConversionReport:
    """Convert a legacy v1 skin .zip or directory into a clean Spec v2 pure-asset pack."""
    src = src_path.resolve()
    classification = classify_package(src)
    if classification.category == PackageCategory.OFFICIAL_V2_PACK:
        raise PackageConversionError("源包已经是 Spec v2 纯资产格式，无需转换。", classification=classification)
    if not classification.can_import or classification.category == PackageCategory.VOICE_ONLY:
        raise PackageConversionError(
            f"不支持转换该类型包 [{classification.title}]：{classification.detail}",
            classification=classification,
        )

    with tempfile.TemporaryDirectory(prefix="lsm_v2conv_") as tmp:
        tmp_root = Path(tmp)
        src_tree = tmp_root / "src_extracted"
        if src.is_dir():
            src_tree = src
        else:
            _extract_zip_filtered(src, src_tree)

        if not as_zip:
            return _convert_tree_to_v2(
                src_tree,
                out_path.resolve(),
                classification,
                src.stem,
                allow_experimental_fx=allow_experimental_fx,
            )

        staged_pack = tmp_root / "v2_pack"
        report = _convert_tree_to_v2(
            src_tree,
            staged_pack,
            classification,
            src.stem,
            allow_experimental_fx=allow_experimental_fx,
        )
        out_zip = out_path.resolve()
        out_zip.parent.mkdir(parents=True, exist_ok=True)
        tmp_zip = out_zip.with_suffix(".zip.tmp")
        top_folder = out_zip.stem
        with zipfile.ZipFile(tmp_zip, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
            for item in sorted(staged_pack.rglob("*")):
                if item.is_file():
                    rel = item.relative_to(staged_pack).as_posix()
                    zf.write(item, f"{top_folder}/{rel}")
        tmp_zip.replace(out_zip)

        return ConversionReport(
            pack_id=report.pack_id,
            pack_name=report.pack_name,
            output_path=out_zip,
            as_zip=True,
            converted_skins=report.converted_skins,
            merged_sync_hosts=report.merged_sync_hosts,
            voice_counts_by_skin=report.voice_counts_by_skin,
            exclusive_locale_files=report.exclusive_locale_files,
            shared_locale_files=report.shared_locale_files,
            warnings=report.warnings,
        )
