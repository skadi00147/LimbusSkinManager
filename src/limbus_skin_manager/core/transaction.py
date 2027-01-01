from __future__ import annotations

import hashlib
import json
import shutil
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from .. import __version__
from .baseline_guard import CleanBaselineGuard
from .environment import LangDetector, find_bundle_by_query, is_game_running_fallback
from .ledger import DirtyBaselineError, StateLedger, atomic_write_text, sha256_file
from .models import (
    ApplyResult,
    BaselineVerdict,
    BundleBuildResult,
    BundleTargetKey,
    ExecutionPlan,
    ProgressCallback,
    ProgressEvent,
    ProjectConfig,
    RevertResult,
    TargetBundlePlan,
)
from .patchers.bundle_patcher import build_bundle_to_staging
from .patchers.lang_patcher import preflight_validate_lang_json, stage_lang_patches
from .patchers.voice_patcher import repack_bank_pair, verify_repacked_bank_pair


def _hash_path_dict(mapping: dict[str, Path]) -> list[list[str]]:
    out: list[list[str]] = []
    for k in sorted(mapping.keys()):
        p = mapping[k]
        out.append([k, sha256_file(p) if p.is_file() else "MISSING"])
    return out


def _collect_fx_referenced_file_hashes(
    spec_obj: Any,
    fx_dir: Path | None,
    out: dict[str, str],
) -> None:
    """Recursively hash any image/asset files referenced inside FX spec dicts."""
    if isinstance(spec_obj, dict):
        local_fx_dir = Path(spec_obj["_fx_dir"]) if spec_obj.get("_fx_dir") else fx_dir
        for k, v in spec_obj.items():
            if k in ("file", "image", "sprite_file", "texture_file", "png") and isinstance(v, str) and v.strip():
                cand = Path(v)
                if not cand.is_absolute() and local_fx_dir is not None:
                    cand = local_fx_dir / cand
                if cand.is_file():
                    key = str(cand.resolve())
                    if key not in out:
                        out[key] = sha256_file(cand)
            else:
                _collect_fx_referenced_file_hashes(v, local_fx_dir, out)
    elif isinstance(spec_obj, list):
        for item in spec_obj:
            _collect_fx_referenced_file_hashes(item, fx_dir, out)


def compute_bundle_plan_fingerprint(
    tbp: TargetBundlePlan,
    clean_source_path: Path,
    *,
    resolve_external_bundle: Callable[[str], Path | None] | None = None,
) -> str:
    """
    Compute a deterministic SHA-256 fingerprint covering every input that affects the built bundle bytes:
    manager version, target key, clean baseline SHA-256, all host/partner PNG/Spine/FX assets, parameters,
    and read-only external bundle dependencies (e.g. shaderv2).
    """
    clean_sha = sha256_file(clean_source_path) if clean_source_path.is_file() else "MISSING"

    gacksung_files: dict[str, str] = {}
    if tbp.gacksung_static_override and tbp.gacksung_static_mod_dir is not None:
        _collect_fx_referenced_file_hashes(tbp.gacksung_static_override, tbp.gacksung_static_mod_dir, gacksung_files)

    fx_file_hashes: dict[str, str] = {}
    ext_queries: set[str] = set()
    for group in (
        tbp.fx_shadow_specs,
        tbp.fx_custom_sprites,
        tbp.fx_custom_materials,
        tbp.fx_local_materials,
        tbp.fx_local_textures,
        tbp.fx_clone_materials,
        tbp.fx_clone_nodes,
        tbp.fx_node_overrides,
        tbp.extra_fx_specs,
    ):
        _collect_fx_referenced_file_hashes(group, None, fx_file_hashes)
    for specs in tbp.shared_fx_patches.values():
        _collect_fx_referenced_file_hashes(specs, None, fx_file_hashes)

    for mat in tbp.fx_custom_materials:
        q = str(mat.get("source_bundle_query") or "shaderv2").strip().lower()
        if q:
            ext_queries.add(q)
    for cmat in tbp.fx_clone_materials:
        q = str(cmat.get("source_bundle_query") or "").strip().lower()
        if q:
            ext_queries.add(q)
    for specs in tbp.shared_fx_patches.values():
        for sp in specs:
            for ms in (sp.get("custom_materials") or sp.get("fx_custom_materials") or []):
                if isinstance(ms, dict):
                    q = str(ms.get("source_bundle_query") or "shaderv2").strip().lower()
                    if q:
                        ext_queries.add(q)

    ext_dep_hashes: dict[str, str] = {}
    if resolve_external_bundle is not None:
        for q in sorted(ext_queries):
            ep = resolve_external_bundle(q)
            ext_dep_hashes[q] = sha256_file(ep) if (ep is not None and ep.is_file()) else "MISSING"

    partner_payload = []
    for ppid in sorted(tbp.partner_sd_specs.keys()):
        ps = tbp.partner_sd_specs[ppid]
        partner_payload.append(
            {
                "partner_pid": ppid,
                "source_mod": ps.source_mod,
                "high_quality_rgba": bool(ps.high_quality_rgba),
                "frame_params": ps.frame_params,
                "custom_frames": _hash_path_dict(ps.custom_frames),
            }
        )

    payload = {
        "schema": "bundle_fp_v1",
        "app_version": __version__,
        "target_key": tbp.target_key.storage_key,
        "bundle_filename": tbp.bundle_record.bundle_filename,
        "clean_sha256": clean_sha,
        "source_mods": sorted(tbp.source_mods),
        "high_quality_rgba": bool(tbp.high_quality_rgba),
        "custom_illusts": _hash_path_dict(tbp.custom_illusts),
        "illust_params": tbp.illust_params,
        "gacksung_static_override": tbp.gacksung_static_override,
        "gacksung_files": sorted(gacksung_files.items()),
        "custom_frames": _hash_path_dict(tbp.custom_frames),
        "frame_params": tbp.frame_params,
        "custom_spine_tex": _hash_path_dict(tbp.custom_spine_tex),
        "custom_spine_atlas": _hash_path_dict(tbp.custom_spine_atlas),
        "custom_spine_json": _hash_path_dict(tbp.custom_spine_json),
        "spine_targets": tbp.spine_targets,
        "fx_shadow_specs": tbp.fx_shadow_specs,
        "fx_custom_sprites": tbp.fx_custom_sprites,
        "fx_custom_materials": tbp.fx_custom_materials,
        "fx_local_materials": tbp.fx_local_materials,
        "fx_local_textures": tbp.fx_local_textures,
        "fx_clone_materials": tbp.fx_clone_materials,
        "fx_clone_nodes": tbp.fx_clone_nodes,
        "fx_node_overrides": tbp.fx_node_overrides,
        "fx_clip_color_overrides": tbp.fx_clip_color_overrides,
        "extra_fx_specs": tbp.extra_fx_specs,
        "shared_fx_patches": tbp.shared_fx_patches,
        "fx_file_hashes": sorted(fx_file_hashes.items()),
        "ext_dep_hashes": sorted(ext_dep_hashes.items()),
        "partner_sd_specs": partner_payload,
    }
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def compute_voice_plan_fingerprint(
    bank_stem: str,
    clean_meta_path: Path,
    clean_assets_path: Path,
    wav_mapping: dict[str, Path],
) -> str:
    """Compute a deterministic SHA-256 fingerprint for a planned FMOD voice bank repack."""
    payload = {
        "schema": "voice_fp_v1",
        "app_version": __version__,
        "bank_stem": bank_stem,
        "clean_meta_sha256": sha256_file(clean_meta_path) if clean_meta_path.is_file() else "MISSING",
        "clean_assets_sha256": sha256_file(clean_assets_path) if clean_assets_path.is_file() else "MISSING",
        "wavs": _hash_path_dict({k.lower(): v for k, v in wav_mapping.items()}),
    }
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


class ApplyTransaction:
    """
    Two-phase atomic transaction manager with Write-Ahead Log (WAL):
      Phase 1 (Prepare): Validate clean baselines via CleanBaselineGuard and capture .clean backups.
      Phase 2 (Staging): Build & verify ALL bundles, Lang JSONs, and Voice Banks in staging (0 writes to game).
      Phase 3 (Commit):  Record WAL (.state/tx_pending.json) and atomically replace live targets.
                         On ANY exception, immediately roll back every touched file from .clean backups.
    """

    def __init__(
        self,
        cfg: ProjectConfig,
        ledger: StateLedger,
        progress_cb: ProgressCallback | None = None,
    ) -> None:
        self.cfg = cfg
        self.ledger = ledger
        self.progress_cb = progress_cb

    def _emit(self, phase: str, message: str, current: int = 0, total: int = 0, level: str = "info") -> None:
        if self.progress_cb is not None:
            self.progress_cb(
                ProgressEvent(phase=phase, message=message, current=current, total=total, level=level)
            )

    def _collect_active_lang_clean_backups(self, lang_dir: Path) -> dict[Path, Path]:
        """Map live lang JSON paths to still-valid .clean backups (skipping backups superseded by external updates)."""
        existing_map: dict[Path, Path] = {}
        cur_ledger = self.ledger.load()
        lang_records = cur_ledger.get("lang_files", {})
        for p in lang_dir.rglob("*.json"):
            bk = self.ledger.get_clean_lang_backup_if_exists(p)
            if bk is None:
                continue
            rec = lang_records.get(str(p.resolve())) or {}
            patched_sha = rec.get("patched_sha256")
            clean_sha = rec.get("clean_sha256")
            if patched_sha:
                cur_sha = sha256_file(p)
                if cur_sha != patched_sha and cur_sha != clean_sha:
                    continue
            existing_map[p.resolve()] = bk
        return existing_map

    def has_pending_wal(self) -> bool:
        return self.ledger.wal_path.is_file()

    def recover_pending_wal(self) -> RevertResult:
        """Roll back any interrupted commit recorded in .state/tx_pending.json."""
        if not self.ledger.wal_path.is_file():
            return RevertResult(success=True)

        wal = json.loads(self.ledger.wal_path.read_text(encoding="utf-8"))
        restored_bundles: list[Path] = []
        restored_langs: list[Path] = []
        restored_voices: list[Path] = []
        warnings: list[str] = []

        for entry in reversed(wal.get("operations") or []):
            action = str(entry.get("action") or "apply")
            kind = entry.get("kind", "")
            if action == "drop_stale_record":
                continue
            target = Path(entry["target_path"])
            if action == "revert_stale":
                rb_raw = entry.get("rollback_path")
                rb_path = Path(rb_raw) if rb_raw else None
                if rb_path is not None and rb_path.is_file() and target.parent.is_dir():
                    tmp = target.with_name(f"{target.name}.wal_restore_tmp")
                    shutil.copy2(rb_path, tmp)
                    tmp.replace(target)
                continue

            fallback_dir = (
                self.ledger.bundle_backup_dir
                if kind == "bundle"
                else (self.ledger.lang_backup_dir if kind == "lang" else self.ledger.voice_backup_dir)
            )
            backup = self.ledger.resolve_backup_path(entry.get("backup_path"), fallback_dir)
            if backup is not None and backup.is_file() and target.parent.is_dir():
                tmp = target.with_name(f"{target.name}.wal_restore_tmp")
                shutil.copy2(backup, tmp)
                tmp.replace(target)
                if kind == "bundle":
                    restored_bundles.append(target)
                elif kind == "lang":
                    restored_langs.append(target)
                elif kind == "voice":
                    restored_voices.append(target)
            else:
                warnings.append(f"WAL 回滚跳过缺失备份：{target}")

        # Restore pre-transaction ledger snapshot if present
        ledger_snap = wal.get("pre_ledger")
        if isinstance(ledger_snap, dict):
            self.ledger.save(ledger_snap)

        self.ledger.wal_path.unlink(missing_ok=True)
        return RevertResult(
            success=True,
            restored_bundles=restored_bundles,
            restored_langs=restored_langs,
            restored_voices=restored_voices,
            warnings=warnings,
        )

    def execute(
        self,
        plan: ExecutionPlan,
        *,
        dry_run: bool = False,
        force_rebuild: bool = False,
    ) -> ApplyResult:
        if plan.has_blocking_errors:
            msgs = "; ".join(c.message for c in plan.conflicts if c.severity.value == "error")
            return ApplyResult(success=False, dry_run=dry_run, error_message=msgs)

        if not dry_run and is_game_running_fallback():
            return ApplyResult(
                success=False,
                dry_run=dry_run,
                error_message="检测到 LimbusCompany.exe 正在运行，请先彻底关闭游戏客户端！",
            )

        if not dry_run and self.has_pending_wal():
            self._emit("wal", "检测到上次中断的事务日志，正在自动恢复一致性...", level="warning")
            self.recover_pending_wal()

        tx_id = uuid.uuid4().hex[:10]
        staging_root = self.cfg.build_dir / f"staging_{tx_id}"
        staging_bundles_dir = staging_root / "bundles"
        staging_lang_dir = staging_root / "lang"
        staging_voice_dir = staging_root / "voice"
        staging_bundles_dir.mkdir(parents=True, exist_ok=True)

        warnings = list(plan.warnings)
        bundle_results: list[BundleBuildResult] = []
        staged_lang_files: dict[Path, Path] = {}
        lang_changes: list[dict[str, Any]] = []
        voice_stats: list[dict[str, Any]] = []
        staged_voice_ops: list[tuple[Path, Path, Path, Path, str]] = []
        bundle_fingerprints: dict[str, str] = {}
        voice_fingerprints: dict[str, str] = {}
        skipped_unchanged_bundles: list[str] = []
        skipped_unchanged_voices: list[str] = []
        skipped_voice_file_names: set[str] = set()
        reverted_stale_bundles: list[str] = []
        reverted_stale_langs: list[str] = []
        reverted_stale_voices: list[str] = []
        fresh_bundle_keys: set[str] = set()
        fresh_lang_keys: set[str] = set()
        fresh_voice_names: set[str] = set()
        commit_started = False

        try:
            # --------------------------------------------------------------
            # Phase 0: Fast Pre-flight Validation (0 writes, fails in ms)
            # --------------------------------------------------------------
            if plan.lang_plan is not None and plan.lang_plan.total_rules > 0:
                lang_env_pre = LangDetector.detect(self.cfg)
                if lang_env_pre.lang_dir is not None:
                    pre_existing_map = self._collect_active_lang_clean_backups(lang_env_pre.lang_dir)
                    lang_pre_errors = preflight_validate_lang_json(
                        lang_env_pre.lang_dir,
                        plan.lang_plan,
                        pre_existing_map,
                    )
                    if lang_pre_errors:
                        return ApplyResult(
                            success=False,
                            dry_run=dry_run,
                            warnings=warnings,
                            error_message="；".join(lang_pre_errors),
                        )

            # --------------------------------------------------------------
            # Phase 1: Baseline Guard & Clean Backup Capture (0 game writes)
            # --------------------------------------------------------------
            total_steps = len(plan.bundle_plans) + (1 if plan.lang_plan else 0) + len(plan.voice_bank_wavs)
            step_idx = 0

            initial_ledger = self.ledger.load() if not dry_run else {}
            initial_bundles = initial_ledger.get("bundles", {})
            initial_langs = initial_ledger.get("lang_files", {})
            initial_voices = initial_ledger.get("voice_files", {})

            bundle_clean_sources: dict[BundleTargetKey, Path] = {}
            ordered_bundle_plans = sorted(plan.bundle_plans.items(), key=lambda item: item[0].storage_key)
            for key, tbp in ordered_bundle_plans:
                rec = tbp.bundle_record
                if dry_run:
                    existing = self.ledger.get_clean_bundle_backup_if_exists(rec.data_path)
                    bundle_clean_sources[key] = existing if existing is not None else rec.data_path
                else:
                    bkey = str(rec.data_path.resolve())
                    prev_rec = initial_bundles.get(bkey)
                    if prev_rec is None or not prev_rec.get("patched_sha256"):
                        fresh_bundle_keys.add(bkey)
                    bundle_clean_sources[key] = self.ledger.ensure_clean_bundle_backup(
                        rec.data_path,
                        rec.bundle_filename,
                        target_kind=key.kind,
                        target_key_str=key.storage_key,
                    )

            # --------------------------------------------------------------
            # Phase 2: Build & Verify ALL targets inside staging
            # --------------------------------------------------------------
            external_bundle_cache: dict[str, Path | None] = {}

            def _resolve_external_bundle_readonly(query: str) -> Path | None:
                qkey = str(query or "").strip().lower()
                if not qkey:
                    return None
                if qkey not in external_bundle_cache:
                    rec = find_bundle_by_query(self.cfg, qkey)
                    if rec is None or not rec.is_cached:
                        external_bundle_cache[qkey] = None
                    else:
                        clean_bk = self.ledger.get_clean_bundle_backup_if_exists(rec.data_path)
                        external_bundle_cache[qkey] = clean_bk if clean_bk is not None else rec.data_path
                return external_bundle_cache[qkey]

            for key, tbp in ordered_bundle_plans:
                step_idx += 1
                clean_src = bundle_clean_sources[key]
                b_fp = (
                    ""
                    if dry_run
                    else compute_bundle_plan_fingerprint(
                        tbp,
                        clean_src,
                        resolve_external_bundle=_resolve_external_bundle_readonly,
                    )
                )
                b_live_key = str(tbp.bundle_record.data_path.resolve())
                if b_fp:
                    bundle_fingerprints[b_live_key] = b_fp

                if not dry_run and not force_rebuild and b_fp:
                    prev_rec = initial_bundles.get(b_live_key)
                    if (
                        prev_rec
                        and prev_rec.get("patched_sha256")
                        and prev_rec.get("plan_fingerprint") == b_fp
                        and tbp.bundle_record.data_path.is_file()
                        and sha256_file(tbp.bundle_record.data_path) == prev_rec["patched_sha256"]
                    ):
                        skipped_unchanged_bundles.append(key.storage_key)
                        self._emit(
                            "staging_bundle",
                            f"资源包 {key.storage_key} 无变动且校验完好，极速跳过重建",
                            step_idx,
                            total_steps,
                        )
                        continue

                self._emit(
                    "staging_bundle",
                    f"正在构建资源包 {key.storage_key}...",
                    step_idx,
                    total_steps,
                )
                safe_fname = key.storage_key.replace(":", "_").replace("/", "_")
                out_file = staging_bundles_dir / f"{safe_fname}.__data"
                res = build_bundle_to_staging(
                    tbp,
                    clean_src,
                    out_file,
                    resolve_external_bundle=_resolve_external_bundle_readonly,
                )
                if res is not None:
                    bundle_results.append(res)
                    warnings.extend(res.warnings)

            # Lang staging
            lang_clean_backups: dict[Path, Path] = {}
            if plan.lang_plan is not None and plan.lang_plan.total_rules > 0:
                step_idx += 1
                self._emit("staging_lang", "正在生成增量汉化补丁...", step_idx, total_steps)
                lang_env = LangDetector.detect(self.cfg)
                if lang_env.lang_dir is not None:
                    existing_map = self._collect_active_lang_clean_backups(lang_env.lang_dir)
                    staged_lang_files, lang_changes = stage_lang_patches(
                        lang_env.lang_dir,
                        plan.lang_plan,
                        existing_map,
                        staging_lang_dir,
                    )
                    if not dry_run:
                        for target_p in staged_lang_files:
                            lkey = str(target_p.resolve())
                            prev_l = initial_langs.get(lkey)
                            if prev_l is None or not prev_l.get("patched_sha256"):
                                fresh_lang_keys.add(lkey)
                            lang_clean_backups[target_p] = self.ledger.ensure_clean_lang_backup(target_p)

            # Voice staging & offline fmodstudio.dll verification
            if plan.voice_bank_wavs:
                fmod_dir = self.cfg.fmod_desktop_dir
                for bank_stem, mapping in sorted(plan.voice_bank_wavs.items()):
                    step_idx += 1
                    self._emit(
                        "staging_voice",
                        f"正在多核编码并校验官服语音库 {bank_stem}...",
                        step_idx,
                        total_steps,
                    )
                    live_meta = fmod_dir / f"{bank_stem}.bank"
                    live_assets = fmod_dir / f"{bank_stem}.assets.bank"
                    if dry_run:
                        src_meta, src_assets = live_meta, live_assets
                    else:
                        if (initial_voices.get(live_meta.name) or {}).get("patched_sha256") is None:
                            fresh_voice_names.add(live_meta.name)
                        if (initial_voices.get(live_assets.name) or {}).get("patched_sha256") is None:
                            fresh_voice_names.add(live_assets.name)
                        src_meta, src_assets = self.ledger.ensure_clean_voice_backup(live_meta, live_assets)

                    v_fp = (
                        ""
                        if dry_run
                        else compute_voice_plan_fingerprint(bank_stem, src_meta, src_assets, mapping)
                    )
                    if v_fp:
                        voice_fingerprints[live_meta.name] = v_fp
                        voice_fingerprints[live_assets.name] = v_fp

                    if not dry_run and not force_rebuild and v_fp:
                        prev_m = initial_voices.get(live_meta.name)
                        prev_a = initial_voices.get(live_assets.name)
                        if (
                            prev_m
                            and prev_a
                            and prev_m.get("patched_sha256")
                            and prev_a.get("patched_sha256")
                            and prev_m.get("plan_fingerprint") == v_fp
                            and prev_a.get("plan_fingerprint") == v_fp
                            and live_meta.is_file()
                            and live_assets.is_file()
                            and sha256_file(live_meta) == prev_m["patched_sha256"]
                            and sha256_file(live_assets) == prev_a["patched_sha256"]
                        ):
                            skipped_unchanged_voices.append(bank_stem)
                            skipped_voice_file_names.add(live_meta.name)
                            skipped_voice_file_names.add(live_assets.name)
                            self._emit(
                                "staging_voice",
                                f"官服语音库 {bank_stem} 无变动且校验完好，极速跳过重编",
                                step_idx,
                                total_steps,
                            )
                            continue

                    dst_meta = staging_voice_dir / live_meta.name
                    dst_assets = staging_voice_dir / live_assets.name
                    stats = repack_bank_pair(
                        src_assets,
                        src_meta,
                        dst_assets,
                        dst_meta,
                        mapping,
                        dll_dir=self.cfg.fmod_dll_dir,
                        fmod_dir=self.cfg.fmod_desktop_dir,
                    )
                    v_res = verify_repacked_bank_pair(
                        self.cfg,
                        dst_meta,
                        dst_assets,
                        stats["replaced_meta"],
                        target_snd_idx=int(stats.get("target_snd_idx", 0)),
                    )
                    stats["verify"] = v_res
                    stats.pop("replaced_meta", None)
                    for vw in stats.get("warnings") or []:
                        warnings.append(str(vw))
                    voice_stats.append(stats)
                    staged_voice_ops.append((dst_meta, live_meta, dst_assets, live_assets, bank_stem))

            if dry_run:
                # Copy staging builds to deterministic build/ outputs for inspection
                for br in bundle_results:
                    tkey = br.target_key or BundleTargetKey.for_personality(br.personality_id, br.role)
                    if tkey.kind == "personality":
                        det_dir = self.cfg.build_dir / str(br.personality_id)
                        det_dir.mkdir(parents=True, exist_ok=True)
                        det_path = det_dir / f"{br.role}.__data"
                    else:
                        det_dir = self.cfg.build_dir / "shared"
                        det_dir.mkdir(parents=True, exist_ok=True)
                        det_path = det_dir / f"{tkey.bundle_query}.__data"
                    shutil.copy2(br.staging_path, det_path)
                return ApplyResult(
                    success=True,
                    dry_run=True,
                    applied_mods=[m.dir_name for m in plan.selected_mods],
                    bundle_results=bundle_results,
                    lang_changes=lang_changes,
                    voice_stats=voice_stats,
                    warnings=warnings,
                )

            # --------------------------------------------------------------
            # Phase 3: Write WAL & Atomic Commit with Declarative Stale Revert
            # --------------------------------------------------------------
            # Second game-running check right before touching live game files (closes TOCTOU gap during long Phase 2 builds)
            if is_game_running_fallback():
                self.ledger.discard_unpatched_clean_records(
                    bundle_keys=fresh_bundle_keys,
                    lang_keys=fresh_lang_keys,
                    voice_names=fresh_voice_names,
                )
                return ApplyResult(
                    success=False,
                    dry_run=False,
                    warnings=warnings,
                    error_message="检测到在构建期间《边狱公司》已启动，已安全中止写入（未触碰任何游戏文件）。请关闭游戏后重试。",
                )

            self._emit("commit", "校验全部通过，正在原子写入游戏目录...", total_steps, total_steps)
            pre_ledger = self.ledger.load()
            wal_ops: list[dict[str, str]] = []

            for br in bundle_results:
                tkey = br.target_key or BundleTargetKey.for_personality(br.personality_id, br.role)
                bk = bundle_clean_sources[tkey]
                wal_ops.append(
                    {
                        "action": "apply",
                        "kind": "bundle",
                        "key": str(br.target_data_path.resolve()),
                        "target_key": tkey.storage_key,
                        "target_path": str(br.target_data_path),
                        "backup_path": str(bk),
                        "staging_path": str(br.staging_path),
                    }
                )
            for target_p, staged_p in staged_lang_files.items():
                bk = lang_clean_backups[target_p]
                wal_ops.append(
                    {
                        "action": "apply",
                        "kind": "lang",
                        "key": str(target_p.resolve()),
                        "target_path": str(target_p),
                        "backup_path": str(bk),
                        "staging_path": str(staged_p),
                    }
                )
            for dst_meta, live_meta, dst_assets, live_assets, _stem in staged_voice_ops:
                vfiles = pre_ledger.get("voice_files", {})
                wal_ops.append(
                    {
                        "action": "apply",
                        "kind": "voice",
                        "key": live_meta.name,
                        "target_path": str(live_meta),
                        "backup_path": str(vfiles[live_meta.name]["backup_path"]),
                        "staging_path": str(dst_meta),
                    }
                )
                wal_ops.append(
                    {
                        "action": "apply",
                        "kind": "voice",
                        "key": live_assets.name,
                        "target_path": str(live_assets),
                        "backup_path": str(vfiles[live_assets.name]["backup_path"]),
                        "staging_path": str(dst_assets),
                    }
                )

            # Declarative reconciliation: revert any previously patched Bundle / Lang / Voice
            # that is NO LONGER part of the active ExecutionPlan (e.g. unchecked or removed mods).
            planned_bundle_keys = {str(tbp.bundle_record.data_path.resolve()) for tbp in plan.bundle_plans.values()}
            planned_bundle_keys.update(str(br.target_data_path.resolve()) for br in bundle_results)
            planned_bundle_target_keys = {tkey.storage_key for tkey in plan.bundle_plans.keys()}
            planned_lang_keys = {str(p.resolve()) for p in staged_lang_files.keys()}
            planned_voice_names = {
                name
                for _, lm, _, la, _ in staged_voice_ops
                for name in (lm.name, la.name)
            } | skipped_voice_file_names

            pre_revert_dir = staging_root / "pre_revert"
            known_hashes = set(pre_ledger.get("known_patched_hashes") or [])
            stale_idx = 0

            for key, rec in list(pre_ledger.get("bundles", {}).items()):
                patched_sha = rec.get("patched_sha256")
                if not patched_sha or key in planned_bundle_keys:
                    continue
                rec_tkey = str(rec.get("target_key") or "")
                if not rec_tkey.startswith(("personality:", "shared:")):
                    rec_tkey = self.ledger._infer_target_key_from_bundle_name(rec.get("bundle_name", ""))
                # Same logical target_key switched to a new catalog directory is handled atomically by prune_stale_bundle_records
                if rec_tkey and rec_tkey in planned_bundle_target_keys:
                    continue
                target = Path(rec.get("target_path") or key)
                backup = self.ledger.resolve_backup_path(rec.get("backup_path"), self.ledger.bundle_backup_dir)
                label = str(rec.get("bundle_name") or target.name)
                if backup is not None and backup.is_file() and target.is_file() and target.parent.is_dir():
                    cur_sha = sha256_file(target)
                    should_restore = cur_sha == patched_sha or cur_sha == rec.get("clean_sha256")
                    if not should_restore:
                        tkey_str = str(rec.get("target_key") or "")
                        guard = CleanBaselineGuard(known_hashes)
                        chk = (
                            guard.inspect_shared_bundle(target, cur_sha)
                            if tkey_str.startswith("shared:")
                            else guard.check_bundle(target, cur_sha)
                        )
                        if chk.verdict != BaselineVerdict.CLEAN:
                            should_restore = True
                    if should_restore:
                        stale_idx += 1
                        pre_revert_dir.mkdir(parents=True, exist_ok=True)
                        rb_copy = pre_revert_dir / f"stale_bundle_{stale_idx}.bak"
                        shutil.copy2(target, rb_copy)
                        wal_ops.append(
                            {
                                "action": "revert_stale",
                                "kind": "bundle",
                                "key": key,
                                "label": label,
                                "target_path": str(target),
                                "backup_path": str(backup),
                                "staging_path": str(backup),
                                "rollback_path": str(rb_copy),
                            }
                        )
                        continue
                    warnings.append(f"未勾选旧皮肤目标已被官服更新为新版，保留新版并清理旧备份：{label}")
                wal_ops.append(
                    {
                        "action": "drop_stale_record",
                        "kind": "bundle",
                        "key": key,
                        "label": label,
                        "backup_path": str(backup) if backup is not None else "",
                    }
                )

            for key, rec in list(pre_ledger.get("lang_files", {}).items()):
                patched_sha = rec.get("patched_sha256")
                if not patched_sha or key in planned_lang_keys:
                    continue
                target = Path(rec.get("target_path") or key)
                backup = self.ledger.resolve_backup_path(rec.get("backup_path"), self.ledger.lang_backup_dir)
                label = target.name
                if backup is not None and backup.is_file() and target.is_file() and target.parent.is_dir():
                    cur_sha = sha256_file(target)
                    if cur_sha == patched_sha or cur_sha == rec.get("clean_sha256"):
                        stale_idx += 1
                        pre_revert_dir.mkdir(parents=True, exist_ok=True)
                        rb_copy = pre_revert_dir / f"stale_lang_{stale_idx}.bak"
                        shutil.copy2(target, rb_copy)
                        wal_ops.append(
                            {
                                "action": "revert_stale",
                                "kind": "lang",
                                "key": key,
                                "label": label,
                                "target_path": str(target),
                                "backup_path": str(backup),
                                "staging_path": str(backup),
                                "rollback_path": str(rb_copy),
                            }
                        )
                        continue
                    warnings.append(f"未勾选旧汉化文件已被外部更新，保留新版并清理旧备份：{label}")
                wal_ops.append(
                    {
                        "action": "drop_stale_record",
                        "kind": "lang",
                        "key": key,
                        "label": label,
                        "backup_path": str(backup) if backup is not None else "",
                    }
                )

            for name, rec in list(pre_ledger.get("voice_files", {}).items()):
                patched_sha = rec.get("patched_sha256")
                if not patched_sha or name in planned_voice_names:
                    continue
                live = Path(rec["live_path"])
                bk = self.ledger.resolve_backup_path(rec.get("backup_path"), self.ledger.voice_backup_dir)
                expected = rec.get("clean_sha256")
                if bk is not None and bk.is_file() and live.is_file() and live.parent.is_dir():
                    cur_sha = sha256_file(live)
                    bk_ok = (not expected) or (sha256_file(bk) == expected)
                    if bk_ok and (cur_sha == patched_sha or cur_sha == expected):
                        stale_idx += 1
                        pre_revert_dir.mkdir(parents=True, exist_ok=True)
                        rb_copy = pre_revert_dir / f"stale_voice_{stale_idx}.bak"
                        shutil.copy2(live, rb_copy)
                        wal_ops.append(
                            {
                                "action": "revert_stale",
                                "kind": "voice",
                                "key": name,
                                "label": name,
                                "target_path": str(live),
                                "backup_path": str(bk),
                                "staging_path": str(bk),
                                "rollback_path": str(rb_copy),
                            }
                        )
                        continue
                    if not bk_ok:
                        warnings.append(f"旧语音备份校验异常，跳过自动还原：{name}")
                    else:
                        warnings.append(f"未勾选旧语音库已被 Steam 更新，保留新版并清理旧备份：{name}")
                wal_ops.append(
                    {
                        "action": "drop_stale_record",
                        "kind": "voice",
                        "key": name,
                        "label": name,
                        "backup_path": str(bk) if bk is not None else "",
                    }
                )

            wal_payload = {
                "tx_id": tx_id,
                "created_at": datetime.now(timezone.utc).isoformat(),
                "pre_ledger": pre_ledger,
                "operations": wal_ops,
            }
            atomic_write_text(self.ledger.wal_path, json.dumps(wal_payload, ensure_ascii=False, indent=2))
            commit_started = True

            deferred_clean_unlinks: list[Path] = []
            try:
                for op in wal_ops:
                    action = op.get("action") or "apply"
                    kind = op["kind"]
                    if action == "apply":
                        target = Path(op["target_path"])
                        staged = Path(op["staging_path"])
                        tmp = target.with_name(f"{target.name}.mod_tmp")
                        shutil.copy2(staged, tmp)
                        tmp.replace(target)
                        new_sha = sha256_file(target)
                        if kind == "bundle":
                            self.ledger.record_patched_bundle(
                                target,
                                new_sha,
                                plan_fingerprint=bundle_fingerprints.get(str(target.resolve())),
                            )
                            if op.get("target_key"):
                                self.ledger.prune_stale_bundle_records(op["target_key"], target)
                        elif kind == "lang":
                            self.ledger.record_patched_lang(target, new_sha)
                        elif kind == "voice":
                            self.ledger.record_patched_voice(
                                op["key"],
                                new_sha,
                                plan_fingerprint=voice_fingerprints.get(op["key"]),
                            )
                    elif action == "revert_stale":
                        target = Path(op["target_path"])
                        bk = Path(op["backup_path"])
                        tmp = target.with_name(f"{target.name}.stale_restore_tmp")
                        shutil.copy2(bk, tmp)
                        tmp.replace(target)
                        deferred_clean_unlinks.append(bk)
                        cur_l = self.ledger.load()
                        bucket_name = (
                            "bundles"
                            if kind == "bundle"
                            else ("lang_files" if kind == "lang" else "voice_files")
                        )
                        cur_l.get(bucket_name, {}).pop(op["key"], None)
                        self.ledger.save(cur_l)
                        lbl = op.get("label") or target.name
                        if kind == "bundle":
                            reverted_stale_bundles.append(lbl)
                        elif kind == "lang":
                            reverted_stale_langs.append(lbl)
                        elif kind == "voice":
                            reverted_stale_voices.append(lbl)
                    elif action == "drop_stale_record":
                        bk_raw = op.get("backup_path")
                        if bk_raw:
                            deferred_clean_unlinks.append(Path(bk_raw))
                        cur_l = self.ledger.load()
                        bucket_name = (
                            "bundles"
                            if kind == "bundle"
                            else ("lang_files" if kind == "lang" else "voice_files")
                        )
                        cur_l.get(bucket_name, {}).pop(op["key"], None)
                        self.ledger.save(cur_l)

                self.ledger.save_last_profile(
                    {
                        "applied_mods": [m.dir_name for m in plan.selected_mods if not m.is_optional_sync],
                        "lang": bool(plan.lang_plan),
                        "shared_locale": plan.apply_shared_locale,
                        "combo_sync": any(
                            m.is_optional_sync or bool(m.partner_mods) or bool(m.combo_mirror_hosts)
                            for m in plan.selected_mods
                        ),
                        "voice": bool(plan.voice_bank_wavs),
                        "updated_at": datetime.now(timezone.utc).isoformat(),
                    }
                )
                self.ledger.wal_path.unlink(missing_ok=True)
                # Only unlink obsolete .clean backups AFTER the entire WAL transaction has committed cleanly
                for obsolete_bk in deferred_clean_unlinks:
                    obsolete_bk.unlink(missing_ok=True)
            except Exception as commit_exc:
                self._emit("rollback", f"提交阶段异常，正在全量回滚：{commit_exc}", level="error")
                self.recover_pending_wal()
                return ApplyResult(
                    success=False,
                    dry_run=False,
                    warnings=warnings,
                    rolled_back=True,
                    error_message=f"写入失败并已原子回滚至原版：{commit_exc}",
                )

            return ApplyResult(
                success=True,
                dry_run=False,
                applied_mods=[m.dir_name for m in plan.selected_mods],
                bundle_results=bundle_results,
                lang_changes=lang_changes,
                voice_stats=voice_stats,
                reverted_stale_bundles=reverted_stale_bundles,
                reverted_stale_langs=reverted_stale_langs,
                reverted_stale_voices=reverted_stale_voices,
                skipped_unchanged_bundles=skipped_unchanged_bundles,
                skipped_unchanged_voices=skipped_unchanged_voices,
                warnings=warnings,
            )

        except DirtyBaselineError as exc:
            if not dry_run and not commit_started:
                self.ledger.discard_unpatched_clean_records(
                    bundle_keys=fresh_bundle_keys,
                    lang_keys=fresh_lang_keys,
                    voice_names=fresh_voice_names,
                )
            self._emit("error", f"基线校验拦截：{exc}", level="error")
            return ApplyResult(success=False, dry_run=dry_run, warnings=warnings, error_message=str(exc))
        except Exception as exc:
            if not dry_run and not commit_started:
                self.ledger.discard_unpatched_clean_records(
                    bundle_keys=fresh_bundle_keys,
                    lang_keys=fresh_lang_keys,
                    voice_names=fresh_voice_names,
                )
            self._emit("error", f"事务执行失败：{exc}", level="error")
            return ApplyResult(success=False, dry_run=dry_run, warnings=warnings, error_message=str(exc))
        finally:
            shutil.rmtree(staging_root, ignore_errors=True)

    def revert_all(self, *, clear_last_profile: bool = False) -> RevertResult:
        if is_game_running_fallback():
            return RevertResult(
                success=False,
                error_message="检测到 LimbusCompany.exe 正在运行，请先彻底关闭游戏后再还原！",
            )

        if self.has_pending_wal():
            self.recover_pending_wal()

        ledger = self.ledger.load()
        known_hashes = set(ledger.get("known_patched_hashes") or [])
        restored_bundles: list[Path] = []
        restored_langs: list[Path] = []
        restored_voices: list[Path] = []
        warnings: list[str] = []

        # Pre-flight check voice backups BEFORE modifying any live files so a corrupted voice
        # backup never leaves bundles/langs already deleted without saving the updated ledger.
        for name, rec in list(ledger.get("voice_files", {}).items()):
            live = Path(rec["live_path"])
            bk = self.ledger.resolve_backup_path(rec.get("backup_path"), self.ledger.voice_backup_dir)
            expected = rec.get("clean_sha256")
            if live.is_file() and rec.get("patched_sha256"):
                cur_live = sha256_file(live)
                if cur_live != rec["patched_sha256"] and cur_live != expected:
                    continue
            if bk is not None and bk.is_file() and expected and sha256_file(bk) != expected:
                return RevertResult(
                    success=False,
                    warnings=warnings,
                    error_message=f"语音备份 SHA-256 校验损坏，已提前中止还原（未改动任何游戏文件）：{bk}",
                )

        # 1. Revert AssetBundles
        for key, rec in list(ledger.get("bundles", {}).items()):
            target = Path(rec["target_path"])
            backup = self.ledger.resolve_backup_path(rec.get("backup_path"), self.ledger.bundle_backup_dir)
            label = str(rec.get("bundle_name") or target.name)
            if backup is not None and backup.is_file() and target.parent.is_dir():
                if target.is_file() and rec.get("patched_sha256"):
                    cur_hash = sha256_file(target)
                    if cur_hash != rec["patched_sha256"] and cur_hash != rec["clean_sha256"]:
                        tkey_str = str(rec.get("target_key") or "")
                        guard = CleanBaselineGuard(known_hashes)
                        chk = (
                            guard.inspect_shared_bundle(target, cur_hash)
                            if tkey_str.startswith("shared:")
                            else guard.check_bundle(target, cur_hash)
                        )
                        if chk.verdict == BaselineVerdict.CLEAN:
                            warnings.append(f"保留较新官方文件（已被外部更新），清理旧备份：{label}")
                            backup.unlink(missing_ok=True)
                            del ledger["bundles"][key]
                            continue
                        warnings.append(
                            f"检测到 {label} 曾被外部工具二次修改为脏缓存（{'; '.join(chk.reasons)}），已强制用原版备份覆盖还原。"
                        )
                tmp = target.with_name(f"{target.name}.restore_tmp")
                shutil.copy2(backup, tmp)
                tmp.replace(target)
                restored_bundles.append(target)
            else:
                warnings.append(f"缺少 Bundle 原版备份文件，已跳过还原：{label}（{backup}）")
            if backup is not None:
                backup.unlink(missing_ok=True)
            del ledger["bundles"][key]

        # 2. Revert Lang JSONs
        for key, rec in list(ledger.get("lang_files", {}).items()):
            target = Path(rec["target_path"])
            backup = self.ledger.resolve_backup_path(rec.get("backup_path"), self.ledger.lang_backup_dir)
            if backup is not None and backup.is_file() and target.parent.is_dir():
                if target.is_file() and rec.get("patched_sha256"):
                    cur_hash = sha256_file(target)
                    if cur_hash != rec["patched_sha256"] and cur_hash != rec["clean_sha256"]:
                        warnings.append(f"保留较新汉化文件（已被外部更新），清理旧备份：{target.name}")
                        backup.unlink(missing_ok=True)
                        del ledger["lang_files"][key]
                        continue
                tmp = target.with_name(f"{target.name}.restore_tmp")
                shutil.copy2(backup, tmp)
                tmp.replace(target)
                restored_langs.append(target)
            else:
                warnings.append(f"缺少汉化原版备份文件，已跳过还原：{target.name}（{backup}）")
            if backup is not None:
                backup.unlink(missing_ok=True)
            del ledger["lang_files"][key]

        # 3. Revert Voice Banks with SHA-256 verification
        for name, rec in list(ledger.get("voice_files", {}).items()):
            live = Path(rec["live_path"])
            bk = self.ledger.resolve_backup_path(rec.get("backup_path"), self.ledger.voice_backup_dir)
            expected = rec.get("clean_sha256")
            if live.is_file() and rec.get("patched_sha256"):
                cur_live = sha256_file(live)
                if cur_live != rec["patched_sha256"] and cur_live != expected:
                    warnings.append(f"语音库 {name} 已被 Steam/其他工具更新，保留新版官方文件并清理旧备份。")
                    if bk is not None:
                        bk.unlink(missing_ok=True)
                    del ledger["voice_files"][name]
                    continue
            if bk is None or not bk.is_file():
                warnings.append(f"缺少语音备份文件：{bk}")
                del ledger["voice_files"][name]
                continue
            if expected and sha256_file(bk) != expected:
                self.ledger.save(ledger)
                return RevertResult(
                    success=False,
                    restored_bundles=restored_bundles,
                    restored_langs=restored_langs,
                    restored_voices=restored_voices,
                    warnings=warnings,
                    error_message=f"语音备份 SHA-256 校验损坏，中止还原：{bk}",
                )
            tmp = live.with_name(f"{live.name}.restore_tmp")
            shutil.copy2(bk, tmp)
            tmp.replace(live)
            restored_voices.append(live)
            bk.unlink(missing_ok=True)
            del ledger["voice_files"][name]

        if clear_last_profile:
            ledger["last_profile"] = {}
        self.ledger.save(ledger)

        # Clean up legacy voice_state.json / importer_state.json if present
        legacy_vs = self.ledger.state_dir / "voice" / "voice_state.json"
        legacy_vs.unlink(missing_ok=True)
        if clear_last_profile:
            (self.ledger.state_dir / "importer_state.json").unlink(missing_ok=True)

        return RevertResult(
            success=True,
            restored_bundles=restored_bundles,
            restored_langs=restored_langs,
            restored_voices=restored_voices,
            warnings=warnings,
        )
