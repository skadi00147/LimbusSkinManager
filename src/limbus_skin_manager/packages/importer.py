"""Safe skin package importer supporting Spec v2 packs and legacy v1 packages."""

from __future__ import annotations

import json
import re
import shutil
import tempfile
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .. import __version__
from ..core.manifest import is_version_below
from .classifier import PackageClassification, classify_directory, classify_zip, is_safe_archive_member

_PID_TOKEN_RE = re.compile(r"(?:^|[_-])(\d{5})(?:[_-]|$)")

_IGNORED_DIR_NAMES = {
    "installer",
    "__pycache__",
    ".venv",
    "venv",
    ".state",
    ".git",
    ".pytest_cache",
    "build",
    "bepinex",
    "modular_lua",
    "custom_motions",
    "motion_appearances",
    "custom_buffs",
    "custom_limbus_data",
    "custom_chapters",
    "custom_stories",
    "custom_assistant",
    "custom_panics",
    "custom_sepira",
}

_IGNORED_FILE_NAMES = {
    "install_skin.cmd",
    "restore_vanilla.cmd",
    "install_voice_only.cmd",
    "restore_voice_only.cmd",
    "pyproject.toml",
    "agent_install.md",
    "config.local.json",
    "config.example.json",
}

_IGNORED_SUFFIXES = {".cmd", ".bat", ".pyc", ".dll"}


class PackageImportError(RuntimeError):
    """Raised when a package fails classification or safe extraction."""

    def __init__(self, classification: PackageClassification) -> None:
        self.classification = classification
        super().__init__(f"{classification.title}: {classification.detail}")


@dataclass(frozen=True)
class ImportSummary:
    """Result returned after importing a zip or directory into workspace mods/."""

    classification: PackageClassification
    imported_mods: tuple[str, ...]
    imported_sync_mods: tuple[str, ...] = ()
    imported_wavs: int = 0
    warnings: tuple[str, ...] = field(default_factory=tuple)


def _should_skip_rel_path(rel_parts: tuple[str, ...]) -> bool:
    if not rel_parts:
        return True
    lower_parts = [p.lower() for p in rel_parts]
    if any(p in _IGNORED_DIR_NAMES for p in lower_parts[:-1]):
        return True
    fname = lower_parts[-1]
    if fname in _IGNORED_FILE_NAMES:
        return True
    if Path(fname).suffix.lower() in _IGNORED_SUFFIXES:
        return True
    return False


def _extract_zip_filtered(zip_path: Path, staging_dir: Path) -> None:
    """Extract only safe, non-script entries from a validated zip file."""
    with zipfile.ZipFile(zip_path, "r") as zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            if not is_safe_archive_member(info.filename):
                raise ValueError(f"Unsafe zip member rejected: {info.filename}")
            norm = info.filename.replace("\\", "/").lstrip("./")
            parts = tuple(p for p in norm.split("/") if p)
            if _should_skip_rel_path(parts):
                continue
            dest = (staging_dir / Path(*parts)).resolve()
            if not str(dest).startswith(str(staging_dir.resolve())):
                raise ValueError(f"Escaped target path rejected: {info.filename}")
            dest.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info, "r") as src_fp, dest.open("wb") as dst_fp:
                shutil.copyfileobj(src_fp, dst_fp)


def _copy_clean_dir(src_dir: Path, dst_dir: Path) -> None:
    """Copy a directory while stripping legacy scripts and build artifacts."""
    if dst_dir.exists():
        shutil.rmtree(dst_dir)
    dst_dir.mkdir(parents=True, exist_ok=True)
    for item in sorted(src_dir.rglob("*")):
        if item.is_dir():
            continue
        rel = item.relative_to(src_dir)
        if _should_skip_rel_path(rel.parts):
            continue
        target = dst_dir / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(item, target)


def _atomic_replace_dir(src_dir: Path, dst_dir: Path, staging_parent: Path, temp_tag: str) -> None:
    tmp_stage = staging_parent / f".__importing_{temp_tag}"
    try:
        _copy_clean_dir(src_dir, tmp_stage)
        if dst_dir.exists():
            shutil.rmtree(dst_dir)
        tmp_stage.replace(dst_dir)
    finally:
        if tmp_stage.exists():
            shutil.rmtree(tmp_stage, ignore_errors=True)


def _is_optional_sync(manifest: dict[str, Any], mod_dir: Path) -> bool:
    if "optional_sync" in manifest:
        return bool(manifest["optional_sync"])
    sync_role = str(manifest.get("sync_role") or "").strip().lower()
    if sync_role in {"partner_sync", "partner_mirror_only"}:
        return True
    has_own_assets = any(
        (mod_dir / sub).exists() and any((mod_dir / sub).iterdir())
        for sub in ("illust", "sd_frames", "spine", "locale_patches", "custom_limbus_locale")
    )
    has_text_rules = bool(manifest.get("skill_names") or manifest.get("skill_flavors"))
    return not has_own_assets and not has_text_rules and bool(manifest.get("partner_mods"))


def _extract_v2_pid(data: dict[str, Any]) -> int:
    target = data.get("target")
    if isinstance(target, dict) and target.get("personality_id") is not None:
        return int(target["personality_id"])
    return int(data["target_personality_id"])


def _import_v2_tree(
    src_root: Path,
    workspace_root: Path,
    classification: PackageClassification,
    source_label: str,
) -> ImportSummary:
    mods_dst_root = workspace_root / "mods"
    mods_dst_root.mkdir(parents=True, exist_ok=True)

    imported_mods: list[str] = []
    imported_wavs = 0
    extra_warnings: list[str] = list(classification.warnings)

    pack_jsons = sorted(src_root.rglob("pack.json"), key=lambda p: len(p.parts))
    handled_manifests: set[Path] = set()

    # 1. Multi-skin / pack.json layout: preserve clean mods/<pack_id>/{pack.json, preview.png, skins/<skin_id>/...}
    for pj in pack_jsons:
        pack_root = pj.parent
        skins_dir = pack_root / "skins"
        if not skins_dir.is_dir():
            continue
        try:
            pack_meta = json.loads(pj.read_text(encoding="utf-8-sig"))
        except Exception:
            pack_meta = {}
        pack_id = str(pack_meta.get("pack_id") or pack_root.name or source_label).strip()
        if pack_id.lower() in {".", "", "pack", "mods", "skin"}:
            pack_id = source_label
        pack_id = re.sub(r'[<>:"/\\|?*]+', "_", pack_id)

        dst_pack_dir = mods_dst_root / pack_id
        _atomic_replace_dir(pack_root, dst_pack_dir, mods_dst_root, pack_id)

        # Verify each skin inside the imported pack
        dst_skins_dir = dst_pack_dir / "skins"
        if dst_skins_dir.is_dir():
            for skin_dir in sorted(dst_skins_dir.iterdir()):
                if not skin_dir.is_dir():
                    continue
                mf = skin_dir / "manifest.json"
                if not mf.is_file():
                    continue
                try:
                    mdata = json.loads(mf.read_text(encoding="utf-8-sig"))
                    target_kind = str(((mdata.get("target") or {}).get("kind")) or "personality").lower()
                    if target_kind != "personality":
                        shutil.rmtree(skin_dir, ignore_errors=True)
                        continue
                    _extract_v2_pid(mdata)
                except Exception:
                    continue
                imported_mods.append(f"{pack_id}/skins/{skin_dir.name}")
                imported_wavs += sum(1 for _ in skin_dir.rglob("*.wav"))
                compat_d = mdata.get("compat") if isinstance(mdata.get("compat"), dict) else {}
                req_ver = str(
                    compat_d.get("min_manager_version")
                    or pack_meta.get("min_manager_version")
                    or mdata.get("min_manager_version")
                    or ""
                ).strip()
                if req_ver and is_version_below(__version__, req_ver):
                    extra_warnings.append(
                        f"皮肤 {skin_dir.name} 要求 LimbusSkinManager v{req_ver} 及以上版本（当前为 v{__version__}），请先升级管理器后再应用。"
                    )

        for mj in pack_root.rglob("manifest.json"):
            handled_manifests.add(mj.resolve())

    # 2. Standalone single-skin v2 directories (manifest.json without pack.json)
    for mj in sorted(src_root.rglob("manifest.json"), key=lambda p: len(p.parts)):
        if mj.resolve() in handled_manifests:
            continue
        rel_parts = mj.relative_to(src_root).parts
        if _should_skip_rel_path(rel_parts) or mj.parent.name.startswith("_template"):
            continue
        try:
            mdata = json.loads(mj.read_text(encoding="utf-8-sig"))
            target_kind = str(((mdata.get("target") or {}).get("kind")) or "personality").lower()
            if target_kind != "personality":
                continue
            pid = _extract_v2_pid(mdata)
        except Exception:
            continue

        skin_src_dir = mj.parent
        meta = mdata.get("meta") if isinstance(mdata.get("meta"), dict) else {}
        skin_id = str(meta.get("skin_id") or mdata.get("mod_id") or skin_src_dir.name).strip()
        if skin_id.lower() in {".", "", "skin", "mod", "mods"}:
            skin_id = f"{pid}_{source_label}"
        skin_id = re.sub(r'[<>:"/\\|?*]+', "_", skin_id)

        dst_skin_dir = mods_dst_root / skin_id
        _atomic_replace_dir(skin_src_dir, dst_skin_dir, mods_dst_root, skin_id)
        imported_mods.append(skin_id)
        imported_wavs += sum(1 for _ in dst_skin_dir.rglob("*.wav"))
        compat_d = mdata.get("compat") if isinstance(mdata.get("compat"), dict) else {}
        req_ver = str(compat_d.get("min_manager_version") or mdata.get("min_manager_version") or "").strip()
        if req_ver and is_version_below(__version__, req_ver):
            extra_warnings.append(
                f"皮肤 {skin_id} 要求 LimbusSkinManager v{req_ver} 及以上版本（当前为 v{__version__}），请先升级管理器后再应用。"
            )

    return ImportSummary(
        classification=classification,
        imported_mods=tuple(imported_mods),
        imported_sync_mods=(),
        imported_wavs=imported_wavs,
        warnings=tuple(extra_warnings),
    )


def _import_v1_tree(
    src_root: Path,
    workspace_root: Path,
    classification: PackageClassification,
    source_label: str,
) -> ImportSummary:
    mods_dst_root = workspace_root / "mods"
    mods_dst_root.mkdir(parents=True, exist_ok=True)

    core_mods: list[str] = []
    sync_mods: list[str] = []
    core_by_pid: dict[int, list[Path]] = {}

    mod_jsons = sorted(src_root.rglob("mod.json"), key=lambda p: len(p.parts))
    for mj in mod_jsons:
        src_mod_dir = mj.parent
        rel_parts = mj.relative_to(src_root).parts
        if _should_skip_rel_path(rel_parts) or src_mod_dir.name.startswith("_template"):
            continue
        try:
            manifest = json.loads(mj.read_text(encoding="utf-8-sig"))
            pid = int(manifest["target_personality_id"])
        except Exception:
            continue

        target_name = src_mod_dir.name
        if target_name.lower() in ("mod", "mods", "skin"):
            target_name = f"{pid}_{source_label}"
        dst_mod_dir = mods_dst_root / target_name
        _atomic_replace_dir(src_mod_dir, dst_mod_dir, mods_dst_root, target_name)

        is_opt_sync = _is_optional_sync(manifest, dst_mod_dir)
        if is_opt_sync:
            sync_mods.append(target_name)
        else:
            core_mods.append(target_name)
            core_by_pid.setdefault(pid, []).append(dst_mod_dir)

    imported_wavs = 0
    for wav in sorted(src_root.rglob("*.wav")):
        rel_parts = wav.relative_to(src_root).parts
        if _should_skip_rel_path(rel_parts):
            continue
        if any((p / "mod.json").is_file() for p in wav.parents if p != src_root.parent):
            imported_wavs += 1
            continue

        found_pids = {int(m.group(1)) for m in _PID_TOKEN_RE.finditer(wav.stem.lower())}
        routed_targets: list[Path] = []
        for fpid in found_pids:
            if fpid in core_by_pid:
                routed_targets.extend(core_by_pid[fpid])
        if not routed_targets and len(core_by_pid) == 1:
            routed_targets = next(iter(core_by_pid.values()))

        if routed_targets:
            for mod_target in routed_targets:
                vdir = mod_target / "voice"
                vdir.mkdir(parents=True, exist_ok=True)
                shutil.copy2(wav, vdir / wav.name)
            imported_wavs += 1
        else:
            fallback_voice = workspace_root / "optional_voice" / "custom_sounds" / "Voice"
            fallback_voice.mkdir(parents=True, exist_ok=True)
            shutil.copy2(wav, fallback_voice / wav.name)
            imported_wavs += 1

    return ImportSummary(
        classification=classification,
        imported_mods=tuple(core_mods),
        imported_sync_mods=tuple(sync_mods),
        imported_wavs=imported_wavs,
        warnings=classification.warnings,
    )


def _import_from_tree(
    src_root: Path,
    workspace_root: Path,
    classification: PackageClassification,
    source_label: str,
) -> ImportSummary:
    if classification.is_v2_pack:
        return _import_v2_tree(src_root, workspace_root, classification, source_label)
    return _import_v1_tree(src_root, workspace_root, classification, source_label)


def import_package(source_path: Path, workspace_root: Path) -> ImportSummary:
    """Validate and safely import a .zip archive or extracted directory into workspace_root/mods/."""
    src = source_path.resolve()
    if src.is_dir():
        if src == workspace_root.resolve():
            raise ValueError("不能直接导入管理器自身所在根目录。")
        classification = classify_directory(src)
        if not classification.can_import:
            raise PackageImportError(classification)
        return _import_from_tree(src, workspace_root, classification, src.name)

    if not src.is_file():
        raise FileNotFoundError(f"找不到皮肤包文件：{src}")

    classification = classify_zip(src)
    if not classification.can_import:
        raise PackageImportError(classification)

    with tempfile.TemporaryDirectory(prefix="lsm_import_") as tmp:
        tmp_dir = Path(tmp)
        _extract_zip_filtered(src, tmp_dir)
        return _import_from_tree(tmp_dir, workspace_root, classification, src.stem)
