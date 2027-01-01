"""Application service layer coordinating core engine, package governance, and runtime tools."""

from __future__ import annotations

import re
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, TypedDict

from .. import __version__
from ..core.environment import (
    LangDetector,
    check_python_deps,
    detect_unity_version,
    find_all_personality_bundles,
    is_core_personality_role,
    is_valid_game_root,
    load_config,
    parse_unity6_catalog_bin,
    save_game_root_override,
)
from ..core.external_sd import attach_external_sd_bundles, clear_external_sd_caches
from ..core.ledger import StateLedger
from ..core.manifest import discover_mods
from ..core.models import (
    ApplyResult,
    DiagnosticSnapshot,
    ExecutionPlan,
    IntegrityStatus,
    ModManifest,
    ProgressCallback,
    ProjectConfig,
    RevertResult,
)
from ..core.planner import ResourceTargetPlanner
from ..packages import (
    ConversionReport,
    ImportSummary,
    PackageClassification,
    classify_package,
    convert_package_to_v2,
    import_package,
)
from ..runtime import (
    UpdateApplyResult,
    UpdateCheckResult,
    UpdateReleaseInfo,
    apply_incremental_update,
    check_for_updates,
    export_diagnostic_zip,
    is_game_running,
    sanitize_text,
)
from ..runtime.updater import load_update_settings


class ManagerStatusView(TypedDict):
    app_version: str
    workspace_root: str
    game_root: str
    game_root_ok: bool
    unity_version: str
    lang_status: dict[str, Any]
    catalog_path: str
    catalog_ok: bool
    unity_cache_root: str
    cache_ok: bool
    cached_bundles: int
    total_bundles: int
    game_running: bool
    integrity: dict[str, Any]
    core_mods: list[dict[str, Any]]
    sync_mods: list[dict[str, Any]]
    python_deps: dict[str, str]
    has_pending_wal: bool


class ManagerService:
    """Single facade shared by CLI and Tkinter GUI without subprocess wrapping."""

    def __init__(self, workspace_root: Path | None = None) -> None:
        self.workspace_root = workspace_root

    def get_config(self) -> ProjectConfig:
        return load_config(self.workspace_root)

    def set_game_root(self, new_game_root: Path) -> None:
        cfg = self.get_config()
        save_game_root_override(cfg.workspace_root, str(new_game_root))

    def check_wal_recovery(self) -> bool:
        cfg = self.get_config()
        ledger = StateLedger.read_only(cfg.state_dir)
        if not ledger.wal_path.is_file():
            return False
        from ..core.transaction import ApplyTransaction

        return ApplyTransaction(cfg, ledger).has_pending_wal()

    def recover_pending_wal(self, progress_cb: ProgressCallback | None = None) -> RevertResult:
        cfg = self.get_config()
        ledger = StateLedger(cfg.state_dir)
        from ..core.transaction import ApplyTransaction

        return ApplyTransaction(cfg, ledger, progress_cb=progress_cb).recover_pending_wal()

    def inspect_package(self, source_path: Path) -> PackageClassification:
        return classify_package(source_path)

    def import_package(self, source_path: Path) -> ImportSummary:
        cfg = self.get_config()
        return import_package(source_path, cfg.workspace_root)

    def convert_to_v2(
        self,
        src_path: Path,
        out_path: Path,
        *,
        as_zip: bool = True,
        allow_experimental_fx: bool = True,
    ) -> ConversionReport:
        return convert_package_to_v2(
            src_path,
            out_path,
            as_zip=as_zip,
            allow_experimental_fx=allow_experimental_fx,
        )

    def remove_mod(self, dir_name: str) -> list[str]:
        """Remove a mod directory (flat or nested v2 skin) and clean up orphaned shells."""
        cfg = self.get_config()
        removed: list[str] = []
        target = (cfg.mods_dir / dir_name).resolve()
        mods_root = cfg.mods_dir.resolve()
        if target.exists() and str(target).startswith(str(mods_root)) and target != mods_root:
            shutil.rmtree(target, ignore_errors=True)
            removed.append(dir_name)
            # If nested inside <pack_id>/skins/<skin_id> and skins/ is now empty, remove empty pack shell
            if target.parent.name == "skins" and target.parent.parent != mods_root:
                pack_dir = target.parent.parent
                remaining_skins = [p for p in target.parent.iterdir() if p.is_dir()] if target.parent.exists() else []
                if not remaining_skins and pack_dir.exists():
                    shutil.rmtree(pack_dir, ignore_errors=True)
                    removed.append(f"empty_pack:{pack_dir.name}")

        all_mods = discover_mods(cfg, include_disabled=True)
        remaining_core = {m.dir_name for m in all_mods if not m.is_optional_sync}
        remaining_core_basenames = {Path(name).name for name in remaining_core}
        for m in all_mods:
            if m.is_optional_sync and m.partner_mods:
                partners = {Path(p).name for p in m.partner_mods}
                if not (partners & remaining_core_basenames):
                    shutil.rmtree(m.mod_dir, ignore_errors=True)
                    removed.append(f"orphaned:{m.dir_name}")
        return removed

    def get_status(self, *, include_catalog: bool = True) -> ManagerStatusView:
        cfg = self.get_config()
        unity_ver = detect_unity_version(cfg)
        lang_stat = LangDetector.detect(cfg)
        ledger = StateLedger.read_only(cfg.state_dir)
        game_running = is_game_running()

        cat_path = cfg.catalog_bin_path
        catalog_ok = cat_path.is_file()
        cache_ok = cfg.unity_cache_root.is_dir()
        total_bundles = 0
        cached_bundles = 0
        bundles_by_pid: dict[int, dict[str, Any]] = {}
        records = None

        if include_catalog and catalog_ok and cache_ok:
            records = parse_unity6_catalog_bin(cat_path, cfg.unity_cache_root)
            total_bundles = len(records)
            cached_bundles = sum(1 for r in records if r.is_cached)
            bundles_by_pid = find_all_personality_bundles(cfg)

        integrity = ledger.inspect_live_integrity(cfg, catalog_records=records)

        mods = discover_mods(cfg, include_disabled=False)
        if records is not None and bundles_by_pid:
            mod_pids = {m.target_personality_id for m in mods if m.target_personality_id > 0}
            if mod_pids:
                attach_external_sd_bundles(cfg, bundles_by_pid, mod_pids, catalog_records=records)
        core_mods: list[dict[str, Any]] = []
        sync_mods: list[dict[str, Any]] = []

        for m in mods:
            pid = m.target_personality_id
            pid_bundles = bundles_by_pid.get(pid, {})
            core_bundles = {r: rec for r, rec in pid_bundles.items() if is_core_personality_role(r)}
            all_cached = bool(core_bundles) and all(rec.is_cached for rec in core_bundles.values())
            bundle_list = [
                {
                    "role": role,
                    "bundle_filename": rec.bundle_filename,
                    "is_cached": rec.is_cached,
                }
                for role, rec in pid_bundles.items()
            ]
            if m.is_optional_sync:
                sync_mods.append(
                    {
                        "dir_name": m.dir_name,
                        "pid": pid,
                        "name": m.name,
                        "partner_mods": list(m.partner_mods),
                        "cached": all_cached,
                        "bundles": bundle_list,
                    }
                )
            else:
                has_fx_warn = any("extra_effect_bundles" in w for w in m.warnings)
                core_mods.append(
                    {
                        "dir_name": m.dir_name,
                        "mod_dir": str(m.mod_dir),
                        "pid": pid,
                        "target_kind": m.target_kind,
                        "schema_version": m.schema_version,
                        "pack_id": m.pack_id,
                        "pack_name": m.pack_name,
                        "name": m.name,
                        "author": m.author,
                        "character_label": m.character_label,
                        "version": m.version,
                        "description": m.description or m.notes,
                        "illust_tier": m.illust_tier,
                        "preview_path": str(m.preview_path) if m.preview_path else "",
                        "combo_mirror_hosts": list(m.combo_mirror_hosts),
                        "has_shared_optional_locale": m.has_shared_optional_locale,
                        "cached": all_cached,
                        "bundles": bundle_list,
                        "has_lang": m.has_lang,
                        "voice_count": m.voice_count,
                        "is_u1_only": m.is_u1_only,
                        "u1_notice": m.u1_notice,
                        "has_advanced_fx": m.has_advanced_fx,
                        "has_unsupported_fx": has_fx_warn,
                        "warnings": list(m.warnings),
                    }
                )

        has_pending_wal = False
        if ledger.wal_path.is_file():
            try:
                from ..core.transaction import ApplyTransaction

                has_pending_wal = ApplyTransaction(cfg, ledger).has_pending_wal()
            except Exception:
                has_pending_wal = True

        patched_bundles = [k for k, v in integrity.bundle_statuses.items() if v == IntegrityStatus.MODDED_INTACT]
        patched_langs = [k for k, v in integrity.lang_statuses.items() if v == IntegrityStatus.MODDED_INTACT]
        modded_voices = [v.name for v in integrity.voice_statuses if v.status == "MODDED_OK"]

        return ManagerStatusView(
            app_version=__version__,
            workspace_root=str(cfg.workspace_root),
            game_root=str(cfg.game_root),
            game_root_ok=is_valid_game_root(cfg.game_root),
            unity_version=unity_ver,
            lang_status={
                "active_lang": lang_stat.active_lang,
                "lang_dir": str(lang_stat.lang_dir) if lang_stat.lang_dir else "",
                "is_detected": lang_stat.is_detected,
                "version": lang_stat.version,
                "version_source": lang_stat.version_source,
                "warnings": list(lang_stat.warnings),
            },
            catalog_path=str(cat_path),
            catalog_ok=catalog_ok,
            unity_cache_root=str(cfg.unity_cache_root),
            cache_ok=cache_ok,
            cached_bundles=cached_bundles,
            total_bundles=total_bundles,
            game_running=game_running,
            integrity={
                "status": integrity.status.value,
                "washed_targets": list(integrity.washed_targets),
                "externally_modified_targets": list(integrity.externally_modified_targets),
                "stale_catalog_targets": list(integrity.stale_catalog_targets),
                "needs_reapply": bool(
                    integrity.washed_targets
                    or integrity.externally_modified_targets
                    or integrity.stale_catalog_targets
                ),
                "patched_bundles": patched_bundles,
                "patched_lang_files": patched_langs,
                "modded_voices": modded_voices,
                "last_profile": dict(integrity.last_profile),
            },
            core_mods=core_mods,
            sync_mods=sync_mods,
            python_deps=check_python_deps(),
            has_pending_wal=has_pending_wal,
        )

    def plan_apply(
        self,
        selected_dir_names: list[str] | None,
        *,
        apply_lang: bool = True,
        apply_combo_sync: bool = True,
        apply_voice: bool = True,
        apply_shared_locale: bool = False,
        allow_shared_keywords: bool = False,
        skip_if_uncached: bool = True,
    ) -> ExecutionPlan:
        cfg = self.get_config()
        planner = ResourceTargetPlanner(cfg)
        return planner.plan(
            selected_dir_names,
            apply_lang=apply_lang,
            apply_combo_sync=apply_combo_sync,
            apply_voice=apply_voice,
            apply_shared_locale=apply_shared_locale,
            allow_shared_keywords=allow_shared_keywords,
            skip_if_uncached=skip_if_uncached,
        )

    def execute_apply(
        self,
        selected_dir_names: list[str] | None,
        *,
        apply_lang: bool = True,
        apply_combo_sync: bool = True,
        apply_voice: bool = True,
        apply_shared_locale: bool = False,
        allow_shared_keywords: bool = False,
        dry_run: bool = False,
        progress_cb: ProgressCallback | None = None,
    ) -> tuple[ExecutionPlan, ApplyResult | None]:
        cfg = self.get_config()
        if not dry_run and is_game_running():
            raise RuntimeError("检测到《边狱公司》(LimbusCompany.exe) 正在运行，请先彻底关闭游戏再执行应用。")

        plan = self.plan_apply(
            selected_dir_names,
            apply_lang=apply_lang,
            apply_combo_sync=apply_combo_sync,
            apply_voice=apply_voice,
            apply_shared_locale=apply_shared_locale,
            allow_shared_keywords=allow_shared_keywords,
        )
        if plan.has_blocking_errors:
            return plan, None

        ledger = StateLedger.read_only(cfg.state_dir) if dry_run else StateLedger(cfg.state_dir)
        from ..core.transaction import ApplyTransaction

        tx = ApplyTransaction(cfg, ledger, progress_cb=progress_cb)
        result = tx.execute(plan, dry_run=dry_run)
        if result.success and not dry_run:
            ledger.save_last_profile(
                {
                    "applied_mods": list(result.applied_mods),
                    "lang": apply_lang,
                    "combo_sync": apply_combo_sync,
                    "voice": apply_voice,
                    "shared_locale": apply_shared_locale,
                }
            )
        return plan, result

    def reapply_last_profile(
        self,
        *,
        progress_cb: ProgressCallback | None = None,
    ) -> tuple[ExecutionPlan, ApplyResult | None]:
        cfg = self.get_config()
        ledger = StateLedger.read_only(cfg.state_dir)
        profile = ledger.get_last_profile()
        applied_mods = [str(x) for x in (profile.get("applied_mods") or []) if str(x).strip()]
        if not applied_mods:
            raise ValueError("未找到上次应用的皮肤配置记录，请直接在列表勾选后点击【应用已选皮肤】。")
        return self.execute_apply(
            applied_mods,
            apply_lang=bool(profile.get("lang", True)),
            apply_combo_sync=bool(profile.get("combo_sync", True)),
            apply_voice=bool(profile.get("voice", True)),
            apply_shared_locale=bool(profile.get("shared_locale", False)),
            dry_run=False,
            progress_cb=progress_cb,
        )

    def revert_all(self, *, progress_cb: ProgressCallback | None = None) -> RevertResult:
        if is_game_running():
            raise RuntimeError("检测到《边狱公司》(LimbusCompany.exe) 正在运行，请先彻底关闭游戏再执行还原。")
        cfg = self.get_config()
        ledger = StateLedger(cfg.state_dir)
        from ..core.transaction import ApplyTransaction

        return ApplyTransaction(cfg, ledger, progress_cb=progress_cb).revert_all()

    def inspect_voice(self, selected_dir_names: list[str] | None = None) -> dict[str, Any]:
        cfg = self.get_config()
        if not cfg.fmod_desktop_dir.is_dir():
            return {"ok": False, "reason": "未找到游戏 FMOD 目录", "banks": []}
        mods = discover_mods(cfg, include_disabled=False)
        if selected_dir_names is not None:
            sel_set = set(selected_dir_names)
            mods = [m for m in mods if m.dir_name in sel_set]
        voice_dirs: list[Path] = []
        pids: set[int] = set()
        for m in mods:
            if m.is_optional_sync:
                continue
            pids.add(m.target_personality_id)
            if m.voice_dir is not None and m.voice_dir.is_dir() and m.voice_dir not in voice_dirs:
                voice_dirs.append(m.voice_dir)
            for rel in ("voice", "custom_sounds/Voice", "optional_voice/custom_sounds/Voice"):
                cand = m.mod_dir / rel
                if cand.is_dir() and cand not in voice_dirs:
                    voice_dirs.append(cand)
        from ..core.patchers.voice_patcher import inspect_voice_banks

        return inspect_voice_banks(
            cfg.fmod_desktop_dir,
            voice_dirs,
            pids=pids or None,
            dll_dir=cfg.fmod_dll_dir,
        )

    def check_updates(self, *, timeout: float = 5.0) -> UpdateCheckResult:
        cfg = self.get_config()
        return check_for_updates(cfg.workspace_root, current_version=__version__, timeout=timeout)

    def should_auto_check_updates(self) -> bool:
        cfg = self.get_config()
        return bool(load_update_settings(cfg.workspace_root).get("auto_check_updates", True))

    def apply_update(
        self,
        release: UpdateReleaseInfo,
        *,
        progress_cb: Callable[[str, int, int], None] | None = None,
    ) -> UpdateApplyResult:
        cfg = self.get_config()
        return apply_incremental_update(
            cfg.workspace_root,
            release,
            current_version=__version__,
            progress_cb=progress_cb,
        )

    def purge_personality_cache(self, personality_ids: list[int]) -> dict[str, Any]:
        """
        Safely delete only the exact 32-hex Unity cache folders for the specified personality IDs
        (main / sd / additionaltimeline) so the game cleanly re-downloads them on next launch.
        """
        if is_game_running():
            raise RuntimeError("检测到《边狱公司》(LimbusCompany.exe) 正在运行，请先彻底关闭游戏再清理缓存。")
        cfg = self.get_config()
        if not cfg.catalog_bin_path.is_file():
            raise FileNotFoundError(f"未找到 Addressables 索引文件：{cfg.catalog_bin_path}")
        if not cfg.unity_cache_root.is_dir():
            raise FileNotFoundError(f"未找到 Unity 缓存根目录：{cfg.unity_cache_root}")

        target_pids = sorted({int(p) for p in personality_ids if int(p) > 0})
        if not target_pids:
            raise ValueError("未指定有效的人格编号（5 位数字 PID）。")

        records = parse_unity6_catalog_bin(cfg.catalog_bin_path, cfg.unity_cache_root)
        bundles_by_pid = find_all_personality_bundles(cfg)
        attach_external_sd_bundles(cfg, bundles_by_pid, target_pids, catalog_records=records)
        cache_root_resolved = cfg.unity_cache_root.resolve()
        hex32_re = re.compile(r"^[0-9a-f]{32}$")

        purged_hashes: list[str] = []
        purged_bundles: list[str] = []
        not_found_pids: list[int] = []
        already_missing_bundles: list[str] = []
        seen_hashes: set[str] = set()

        for pid in target_pids:
            pid_bundles = bundles_by_pid.get(pid)
            if not pid_bundles:
                not_found_pids.append(pid)
                continue
            for _role, rec in sorted(pid_bundles.items()):
                th = str(rec.top_folder_hash or "").strip().lower()
                if not hex32_re.match(th):
                    continue
                target_dir = (cfg.unity_cache_root / th).resolve()
                # Strict safety guard: must be a direct 32-hex child directory of unity_cache_root
                if target_dir.parent != cache_root_resolved:
                    continue
                if target_dir.is_dir():
                    if th not in seen_hashes:
                        shutil.rmtree(target_dir)
                        seen_hashes.add(th)
                        purged_hashes.append(th)
                    purged_bundles.append(rec.bundle_filename)
                else:
                    already_missing_bundles.append(rec.bundle_filename)

        # Prune ledger bundle records whose target files were just purged
        cleared_ledger = 0
        if purged_hashes:
            clear_external_sd_caches()
            ledger = StateLedger(cfg.state_dir)
            ldata = ledger.load()
            bundles_map = ldata.get("bundles", {})
            for key, rec in list(bundles_map.items()):
                tpath = str(rec.get("target_path") or key).lower()
                if any(f"\\{h}\\" in tpath or f"/{h}/" in tpath for h in purged_hashes):
                    bk = ledger.resolve_backup_path(rec.get("backup_path"), ledger.bundle_backup_dir)
                    if bk is not None:
                        bk.unlink(missing_ok=True)
                    del bundles_map[key]
                    cleared_ledger += 1
            if cleared_ledger:
                ledger.save(ldata)

        return {
            "requested_pids": target_pids,
            "purged_hashes": purged_hashes,
            "purged_bundles": purged_bundles,
            "already_missing_bundles": already_missing_bundles,
            "not_found_pids": not_found_pids,
            "cleared_ledger_records": cleared_ledger,
        }

    def reset_lang_directory(self) -> dict[str, Any]:
        """
        Safely remove the active custom localization folder (e.g. Lang/LLC_zh-CN)
        so the user can reinstall a clean zero-error LLC localization pack.
        """
        if is_game_running():
            raise RuntimeError("检测到《边狱公司》(LimbusCompany.exe) 正在运行，请先彻底关闭游戏再重置汉化目录。")
        cfg = self.get_config()
        lang_stat = LangDetector.detect(cfg)
        lang_dir = lang_stat.lang_dir
        if lang_dir is None or not lang_dir.is_dir():
            # Fallback to common LLC_zh-CN path if config.json was absent
            fallback = cfg.lang_root_dir / "LLC_zh-CN"
            if fallback.is_dir():
                lang_dir = fallback
            else:
                raise FileNotFoundError(f"未检测到可重置的零协汉化目录（检查路径：{cfg.lang_root_dir}）。")

        lang_root_resolved = cfg.lang_root_dir.resolve()
        target_resolved = lang_dir.resolve()
        if target_resolved == lang_root_resolved or lang_root_resolved not in target_resolved.parents:
            raise ValueError(f"安全拦截：拒绝删除非 Lang 子目录路径 ({target_resolved})。")

        shutil.rmtree(target_resolved)

        # Clear stale lang_files records under this directory in ledger
        cleared_ledger = 0
        ledger = StateLedger(cfg.state_dir)
        ldata = ledger.load()
        lfiles = ldata.get("lang_files", {})
        target_prefix = str(target_resolved).lower()
        for key, rec in list(lfiles.items()):
            tpath = str(rec.get("target_path") or key).lower()
            if tpath.startswith(target_prefix):
                bk = ledger.resolve_backup_path(rec.get("backup_path"), ledger.lang_backup_dir)
                if bk is not None:
                    bk.unlink(missing_ok=True)
                del lfiles[key]
                cleared_ledger += 1
        if cleared_ledger:
            ledger.save(ldata)

        return {
            "removed_dir": str(target_resolved),
            "lang_name": target_resolved.name,
            "cleared_ledger_records": cleared_ledger,
        }

    def export_diagnostics(self, out_zip: Path, session_logs: list[str] | None = None) -> Path:
        cfg = self.get_config()
        status = self.get_status(include_catalog=True)
        lang_stat = LangDetector.detect(cfg)
        ledger = StateLedger.read_only(cfg.state_dir)
        integrity = ledger.inspect_live_integrity(cfg)
        manifests: list[ModManifest] = discover_mods(cfg, include_disabled=True)

        from ..core.patchers.voice_patcher import inspect_fmod_environment

        fmod_status = inspect_fmod_environment(cfg)

        snapshot = DiagnosticSnapshot(
            app_version=__version__,
            generated_at=datetime.now(timezone.utc).isoformat(),
            game_root=status["game_root"],
            game_root_ok=status["game_root_ok"],
            unity_version=status["unity_version"],
            game_running=status["game_running"],
            lang_status=lang_stat,
            integrity=integrity,
            mods=status["core_mods"] + status["sync_mods"],
            python_deps=status["python_deps"],
            catalog_stats={
                "cached_bundles": status["cached_bundles"],
                "total_bundles": status["total_bundles"],
            },
            fmod_status=fmod_status,
        )
        return export_diagnostic_zip(cfg, snapshot, manifests, session_logs or [], out_zip)

    @staticmethod
    def sanitize_log_text(text: str) -> str:
        return sanitize_text(text)
