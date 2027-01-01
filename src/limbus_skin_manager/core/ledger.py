from __future__ import annotations

import hashlib
import json
import re
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .baseline_guard import CleanBaselineGuard
from .models import (
    BaselineVerdict,
    BundleRecord,
    IntegrityReport,
    IntegrityStatus,
    ProjectConfig,
    VoiceBankStatus,
)


def sha256_file(path: Path) -> str:
    """Compute hex SHA-256 digest of a file using 1 MiB streaming chunks."""
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def atomic_write_bytes(path: Path, data: bytes) -> None:
    """Atomically write bytes to target path via a sibling .tmp file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.tmp")
    tmp.write_bytes(data)
    tmp.replace(path)


def atomic_write_text(path: Path, text: str, encoding: str = "utf-8") -> None:
    """Atomically write UTF-8 text to target path via a sibling .tmp file."""
    atomic_write_bytes(path, text.encode(encoding))


class DirtyBaselineError(RuntimeError):
    """Raised when CleanBaselineGuard rejects a dirty/corrupted file from becoming a .clean backup."""


class StateLedger:
    """
    Unified transactional backup & integrity ledger under .state/ledger.json (v2).
    Consolidates AssetBundles, Lang JSONs, and FMOD Voice Banks into a single ledger,
    automatically migrating legacy v1 ledger.json and .state/voice/voice_state.json.
    """

    def __init__(self, state_dir: Path) -> None:
        self.state_dir = state_dir
        self.ledger_path = state_dir / "ledger.json"
        self.wal_path = state_dir / "tx_pending.json"
        self.lang_backup_dir = state_dir / "backups" / "lang"
        self.bundle_backup_dir = state_dir / "backups" / "bundles"
        self.voice_backup_dir = state_dir / "backups" / "voice"
        self.lang_backup_dir.mkdir(parents=True, exist_ok=True)
        self.bundle_backup_dir.mkdir(parents=True, exist_ok=True)
        self.voice_backup_dir.mkdir(parents=True, exist_ok=True)

    @classmethod
    def read_only(cls, state_dir: Path) -> "StateLedger":
        inst = cls.__new__(cls)
        inst.state_dir = state_dir
        inst.ledger_path = state_dir / "ledger.json"
        inst.wal_path = state_dir / "tx_pending.json"
        inst.lang_backup_dir = state_dir / "backups" / "lang"
        inst.bundle_backup_dir = state_dir / "backups" / "bundles"
        inst.voice_backup_dir = state_dir / "backups" / "voice"
        return inst

    def _empty_ledger(self) -> dict[str, Any]:
        return {
            "version": 2,
            "lang_files": {},
            "bundles": {},
            "voice_files": {},
            "known_patched_hashes": [],
            "last_profile": {},
        }

    def load(self) -> dict[str, Any]:
        data = self._empty_ledger()
        if self.ledger_path.is_file():
            loaded = json.loads(self.ledger_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                data.update(loaded)
        data["version"] = 2
        data.setdefault("lang_files", {})
        data.setdefault("bundles", {})
        data.setdefault("voice_files", {})
        data.setdefault("known_patched_hashes", [])
        data.setdefault("last_profile", {})

        # Legacy voice_state.json seamless read migration
        legacy_voice = self.state_dir / "voice" / "voice_state.json"
        if not data["voice_files"] and legacy_voice.is_file():
            try:
                vraw = json.loads(legacy_voice.read_text(encoding="utf-8"))
                for name, rec in (vraw.get("files") or {}).items():
                    data["voice_files"][name] = dict(rec)
            except Exception:
                pass

        # Legacy importer_state.json seamless read migration
        legacy_imp = self.state_dir / "importer_state.json"
        if not data["last_profile"] and legacy_imp.is_file():
            try:
                iraw = json.loads(legacy_imp.read_text(encoding="utf-8"))
                if isinstance(iraw, dict):
                    data["last_profile"] = iraw
            except Exception:
                pass
        return data

    def save(self, data: dict[str, Any]) -> None:
        atomic_write_text(self.ledger_path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")

    def get_last_profile(self) -> dict[str, Any]:
        return dict(self.load().get("last_profile") or {})

    def save_last_profile(self, profile: dict[str, Any]) -> None:
        ledger = self.load()
        ledger["last_profile"] = dict(profile)
        self.save(ledger)

    def _record_known_hash(self, ledger: dict[str, Any], sha: str | None) -> None:
        if not sha:
            return
        hashes: list[str] = list(ledger.get("known_patched_hashes") or [])
        if sha not in hashes:
            hashes.append(sha)
            # Keep bounded tail to avoid unbounded growth
            ledger["known_patched_hashes"] = hashes[-512:]

    # ---- Clean Baseline Lookups & Guarded Backup Capture ----

    @staticmethod
    def resolve_backup_path(stored_path: str | Path | None, fallback_dir: Path) -> Path | None:
        """
        Resolve a backup file path robustly even if the user moved or renamed
        the LimbusSkinManager folder after creating the backup.
        """
        if not stored_path:
            return None
        p = Path(stored_path)
        if p.is_file():
            return p
        if p.name:
            cand = fallback_dir / p.name
            if cand.is_file():
                return cand
        return p

    def get_clean_bundle_backup_if_exists(self, data_path: Path) -> Path | None:
        ledger = self.load()
        key = str(data_path.resolve())
        rec = ledger.get("bundles", {}).get(key)
        if not rec:
            return None
        backup_file = self.resolve_backup_path(rec.get("backup_path"), self.bundle_backup_dir)
        return backup_file if (backup_file is not None and backup_file.is_file()) else None

    def get_clean_lang_backup_if_exists(self, target_file: Path) -> Path | None:
        ledger = self.load()
        key = str(target_file.resolve())
        rec = ledger.get("lang_files", {}).get(key)
        if not rec:
            return None
        backup_file = self.resolve_backup_path(rec.get("backup_path"), self.lang_backup_dir)
        return backup_file if (backup_file is not None and backup_file.is_file()) else None

    def ensure_clean_bundle_backup(
        self,
        data_path: Path,
        bundle_name: str,
        *,
        allow_dirty_override: bool = False,
        target_kind: str = "personality",
        target_key_str: str = "",
    ) -> Path:
        ledger = self.load()
        key = str(data_path.resolve())
        current_hash = sha256_file(data_path)
        record = ledger["bundles"].get(key)

        safe_tag = f"{data_path.parent.parent.name}_{data_path.parent.name}"
        default_backup = self.bundle_backup_dir / f"{safe_tag}.__data.clean"
        resolved_existing = (
            self.resolve_backup_path(record.get("backup_path"), self.bundle_backup_dir)
            if record
            else None
        )
        backup_file = (
            resolved_existing
            if (resolved_existing is not None and resolved_existing.is_file())
            else default_backup
        )

        need_fresh = (
            record is None
            or not backup_file.is_file()
            or (
                record.get("patched_sha256")
                and current_hash != record["patched_sha256"]
                and current_hash != record["clean_sha256"]
            )
        )

        if need_fresh:
            if not allow_dirty_override:
                guard = CleanBaselineGuard(set(ledger.get("known_patched_hashes") or []))
                check = (
                    guard.inspect_shared_bundle(data_path, current_hash)
                    if target_kind == "shared_query"
                    else guard.check_bundle(data_path, current_hash)
                )
                if check.verdict != BaselineVerdict.CLEAN:
                    raise DirtyBaselineError(
                        f"拒绝将疑似脏缓存或损坏文件作为原版备份 ({bundle_name}): {'; '.join(check.reasons)}。"
                        "若曾用旧版本/其他目录的管理器安装过皮肤，请先在旧目录点击【一键还原原版】；"
                        "若旧目录已删除或使用过其他工具，请在游戏标题界面右上角点击【清除所有缓存】重下纯净资源后重试。"
                    )
            backup_file = default_backup
            shutil.copy2(data_path, backup_file)
            ledger["bundles"][key] = {
                "bundle_name": bundle_name,
                "target_key": target_key_str or bundle_name,
                "target_path": key,
                "backup_path": str(backup_file),
                "clean_sha256": current_hash,
                "patched_sha256": None,
                "updated_at": datetime.now(timezone.utc).isoformat(),
            }
            self.save(ledger)
        elif record is not None and str(backup_file) != str(record.get("backup_path") or ""):
            record["backup_path"] = str(backup_file)
            self.save(ledger)

        return backup_file

    def ensure_clean_lang_backup(self, target_file: Path) -> Path:
        ledger = self.load()
        key = str(target_file.resolve())
        current_hash = sha256_file(target_file)
        record = ledger["lang_files"].get(key)

        key_hash = hashlib.sha1(key.encode("utf-8")).hexdigest()[:8]
        default_backup = self.lang_backup_dir / f"{target_file.stem}_{key_hash}{target_file.suffix}.clean"
        resolved_existing = (
            self.resolve_backup_path(record.get("backup_path"), self.lang_backup_dir)
            if record
            else None
        )
        backup_file = (
            resolved_existing
            if (resolved_existing is not None and resolved_existing.is_file())
            else default_backup
        )

        need_fresh = (
            record is None
            or not backup_file.is_file()
            or (
                record.get("patched_sha256")
                and current_hash != record["patched_sha256"]
                and current_hash != record["clean_sha256"]
            )
        )

        if need_fresh:
            backup_file = default_backup
            shutil.copy2(target_file, backup_file)
            ledger["lang_files"][key] = {
                "target_path": key,
                "backup_path": str(backup_file),
                "clean_sha256": current_hash,
                "patched_sha256": None,
                "updated_at": datetime.now(timezone.utc).isoformat(),
            }
            self.save(ledger)
        elif record is not None and str(backup_file) != str(record.get("backup_path") or ""):
            record["backup_path"] = str(backup_file)
            self.save(ledger)

        return backup_file

    def ensure_clean_voice_backup(
        self,
        live_meta: Path,
        live_assets: Path,
        *,
        allow_dirty_override: bool = False,
    ) -> tuple[Path, Path]:
        ledger = self.load()
        vfiles = ledger["voice_files"]

        def _need_fresh(lp: Path, rec: dict[str, Any] | None, bk: Path) -> tuple[bool, str]:
            cur = sha256_file(lp)
            need = (
                rec is None
                or not bk.is_file()
                or (
                    rec.get("patched_sha256")
                    and cur != rec["patched_sha256"]
                    and cur != rec.get("clean_sha256")
                )
            )
            return need, cur

        meta_rec = vfiles.get(live_meta.name)
        meta_bk = (
            self.resolve_backup_path(meta_rec.get("backup_path"), self.voice_backup_dir)
            if meta_rec
            else None
        ) or (self.voice_backup_dir / live_meta.name)
        assets_rec = vfiles.get(live_assets.name)
        assets_bk = (
            self.resolve_backup_path(assets_rec.get("backup_path"), self.voice_backup_dir)
            if assets_rec
            else None
        ) or (self.voice_backup_dir / live_assets.name)

        need_m, sha_m = _need_fresh(live_meta, meta_rec, meta_bk)
        need_a, sha_a = _need_fresh(live_assets, assets_rec, assets_bk)

        if (need_m or need_a) and not allow_dirty_override:
            guard = CleanBaselineGuard(set(ledger.get("known_patched_hashes") or []))
            check = guard.check_voice_bank_pair(live_meta, live_assets)
            if check.verdict != BaselineVerdict.CLEAN:
                raise DirtyBaselineError(
                    f"拒绝将疑似已被第三方修改的语音库作为原版备份 ({live_assets.name}): {'; '.join(check.reasons)}。"
                    "请在原工具还原，或在 Steam 对《边狱公司》执行【验证游戏文件的完整性】恢复原版语音库后重试。"
                )

        changed = False
        if need_m:
            meta_bk = self.voice_backup_dir / live_meta.name
            shutil.copy2(live_meta, meta_bk)
            vfiles[live_meta.name] = {
                "live_path": str(live_meta.resolve()),
                "backup_path": str(meta_bk),
                "clean_sha256": sha_m,
                "clean_size": meta_bk.stat().st_size,
                "patched_sha256": None,
                "updated_at": datetime.now(timezone.utc).isoformat(),
            }
            changed = True
        elif meta_rec is not None and str(meta_bk) != str(meta_rec.get("backup_path") or ""):
            meta_rec["backup_path"] = str(meta_bk)
            changed = True
        if need_a:
            assets_bk = self.voice_backup_dir / live_assets.name
            shutil.copy2(live_assets, assets_bk)
            vfiles[live_assets.name] = {
                "live_path": str(live_assets.resolve()),
                "backup_path": str(assets_bk),
                "clean_sha256": sha_a,
                "clean_size": assets_bk.stat().st_size,
                "patched_sha256": None,
                "updated_at": datetime.now(timezone.utc).isoformat(),
            }
            changed = True
        elif assets_rec is not None and str(assets_bk) != str(assets_rec.get("backup_path") or ""):
            assets_rec["backup_path"] = str(assets_bk)
            changed = True

        if changed:
            self.save(ledger)
        return Path(vfiles[live_meta.name]["backup_path"]), Path(vfiles[live_assets.name]["backup_path"])

    def discard_unpatched_clean_records(
        self,
        *,
        bundle_keys: set[str] | None = None,
        lang_keys: set[str] | None = None,
        voice_names: set[str] | None = None,
    ) -> int:
        """
        Clean up newly captured .clean backups that were never committed (patched_sha256 is None)
        after a Phase 1 / Phase 2 failure so no orphaned/broken baselines linger in the ledger.
        """
        ledger = self.load()
        removed = 0

        for k in bundle_keys or set():
            rec = ledger["bundles"].get(k)
            if rec and not rec.get("patched_sha256"):
                bk = self.resolve_backup_path(rec.get("backup_path"), self.bundle_backup_dir)
                if bk is not None:
                    bk.unlink(missing_ok=True)
                del ledger["bundles"][k]
                removed += 1

        for k in lang_keys or set():
            rec = ledger["lang_files"].get(k)
            if rec and not rec.get("patched_sha256"):
                bk = self.resolve_backup_path(rec.get("backup_path"), self.lang_backup_dir)
                if bk is not None:
                    bk.unlink(missing_ok=True)
                del ledger["lang_files"][k]
                removed += 1

        for name in voice_names or set():
            rec = ledger["voice_files"].get(name)
            if rec and not rec.get("patched_sha256"):
                bk = self.resolve_backup_path(rec.get("backup_path"), self.voice_backup_dir)
                if bk is not None:
                    bk.unlink(missing_ok=True)
                del ledger["voice_files"][name]
                removed += 1

        if removed:
            self.save(ledger)
        return removed

    def record_patched_bundle(
        self,
        target_data_path: Path,
        patched_sha256: str,
        *,
        plan_fingerprint: str | None = None,
    ) -> None:
        ledger = self.load()
        key = str(target_data_path.resolve())
        clean_sha = None
        if key in ledger["bundles"]:
            clean_sha = ledger["bundles"][key].get("clean_sha256")
            ledger["bundles"][key]["patched_sha256"] = patched_sha256
            if plan_fingerprint is not None:
                ledger["bundles"][key]["plan_fingerprint"] = plan_fingerprint
            ledger["bundles"][key]["updated_at"] = datetime.now(timezone.utc).isoformat()
        if patched_sha256 and patched_sha256 != clean_sha:
            self._record_known_hash(ledger, patched_sha256)
        self.save(ledger)

    def record_patched_lang(self, target_file: Path, patched_sha256: str) -> None:
        ledger = self.load()
        key = str(target_file.resolve())
        clean_sha = None
        if key in ledger["lang_files"]:
            clean_sha = ledger["lang_files"][key].get("clean_sha256")
            ledger["lang_files"][key]["patched_sha256"] = patched_sha256
            ledger["lang_files"][key]["updated_at"] = datetime.now(timezone.utc).isoformat()
        if patched_sha256 and patched_sha256 != clean_sha:
            self._record_known_hash(ledger, patched_sha256)
        self.save(ledger)

    def record_patched_voice(
        self,
        file_name: str,
        patched_sha256: str,
        *,
        plan_fingerprint: str | None = None,
    ) -> None:
        ledger = self.load()
        clean_sha = None
        if file_name in ledger["voice_files"]:
            clean_sha = ledger["voice_files"][file_name].get("clean_sha256")
            ledger["voice_files"][file_name]["patched_sha256"] = patched_sha256
            if plan_fingerprint is not None:
                ledger["voice_files"][file_name]["plan_fingerprint"] = plan_fingerprint
            ledger["voice_files"][file_name]["updated_at"] = datetime.now(timezone.utc).isoformat()
        if patched_sha256 and patched_sha256 != clean_sha:
            self._record_known_hash(ledger, patched_sha256)
        self.save(ledger)

    # ---- Live Disk Integrity & Wash / Catalog-Switch Detection ----

    @staticmethod
    def _infer_target_key_from_bundle_name(bundle_name: str) -> str:
        from .environment import classify_personality_bundle_role

        parsed = classify_personality_bundle_role(bundle_name)
        if parsed is None:
            return ""
        pid, role = parsed
        return f"personality:{pid}:{role}"

    def prune_stale_bundle_records(self, active_target_key: str, active_data_path: Path) -> list[str]:
        """
        After committing a bundle for active_target_key at active_data_path,
        find older ledger records for the same target_key pointing to obsolete hash paths:
        atomically restore old paths if still modded, delete obsolete .clean backups, and prune.
        """
        if not active_target_key:
            return []
        ledger = self.load()
        bundles = ledger.get("bundles", {})
        active_resolved = str(active_data_path.resolve())
        active_rec = bundles.get(active_resolved)
        active_backup_resolved = (
            str(Path(active_rec["backup_path"]).resolve())
            if (active_rec and active_rec.get("backup_path"))
            else ""
        )

        pruned: list[str] = []
        changed = False
        for key, rec in list(bundles.items()):
            rec_target_resolved = str(Path(rec.get("target_path") or key).resolve())
            if rec_target_resolved == active_resolved:
                continue
            rec_tkey = str(rec.get("target_key") or "")
            if not rec_tkey.startswith(("personality:", "shared:")):
                rec_tkey = self._infer_target_key_from_bundle_name(rec.get("bundle_name", ""))
            if rec_tkey != active_target_key:
                continue

            old_target = Path(rec.get("target_path") or key)
            old_backup = self.resolve_backup_path(rec.get("backup_path"), self.bundle_backup_dir)
            patched_sha = rec.get("patched_sha256")
            if (
                old_target.is_file()
                and old_backup is not None
                and old_backup.is_file()
                and patched_sha
                and sha256_file(old_target) == patched_sha
            ):
                tmp = old_target.with_name(f"{old_target.name}.prune_restore_tmp")
                shutil.copy2(old_backup, tmp)
                tmp.replace(old_target)

            if old_backup is not None and str(old_backup.resolve()) != active_backup_resolved:
                old_backup.unlink(missing_ok=True)
            del bundles[key]
            pruned.append(str(rec.get("bundle_name") or old_target.name))
            changed = True

        if changed:
            self.save(ledger)
        return pruned

    def inspect_live_integrity(
        self,
        cfg: ProjectConfig | None = None,
        *,
        catalog_records: list[BundleRecord] | None = None,
    ) -> IntegrityReport:
        ledger = self.load()
        bundle_statuses: dict[str, IntegrityStatus] = {}
        lang_statuses: dict[str, IntegrityStatus] = {}
        voice_statuses: list[VoiceBankStatus] = []
        washed: list[str] = []
        ext_mod: list[str] = []
        stale_catalog: list[str] = []

        records: list[BundleRecord] | None = catalog_records
        if records is None and cfg is not None and cfg.catalog_bin_path.is_file():
            try:
                from .environment import parse_unity6_catalog_bin

                records = parse_unity6_catalog_bin(cfg.catalog_bin_path, cfg.unity_cache_root)
            except Exception:
                records = None

        by_personality: dict[tuple[int, str], BundleRecord] = {}
        if records:
            from .environment import classify_personality_bundle_role

            for r in records:
                parsed = classify_personality_bundle_role(r.bundle_filename)
                if parsed is not None:
                    by_personality[parsed] = r

        def _find_latest_catalog_record(rec: dict[str, Any]) -> BundleRecord | None:
            if not records:
                return None
            tkey = str(rec.get("target_key") or "")
            if not tkey.startswith(("personality:", "shared:")):
                tkey = self._infer_target_key_from_bundle_name(rec.get("bundle_name", ""))
            if tkey.startswith("personality:"):
                parts = tkey.split(":", 2)
                if len(parts) == 3 and parts[1].isdigit():
                    found = by_personality.get((int(parts[1]), parts[2]))
                    if found is not None:
                        return found
                    if parts[2] == "external_sd":
                        bname = str(rec.get("bundle_name") or "").strip()
                        prefix = re.sub(r"_[0-9a-f]{32}\.bundle$", "", bname, flags=re.IGNORECASE)
                        if prefix and prefix != bname:
                            from .environment import match_bundle_record_by_query

                            return match_bundle_record_by_query(records, prefix)
                    return None
            elif tkey.startswith("shared:"):
                query = tkey[len("shared:") :].strip().lower()
                if query:
                    from .environment import match_bundle_record_by_query

                    return match_bundle_record_by_query(records, query)
            return None

        any_modded_intact = False

        for _key, rec in ledger.get("bundles", {}).items():
            patched_sha = rec.get("patched_sha256")
            if not patched_sha:
                continue
            target = Path(rec["target_path"])
            label = rec.get("bundle_name") or target.name
            clean_sha = rec.get("clean_sha256")

            latest_rec = _find_latest_catalog_record(rec)
            if latest_rec is not None and latest_rec.data_path.resolve() != target.resolve():
                bundle_statuses[label] = IntegrityStatus.WASHED_BY_GAME
                stale_catalog.append(label)
                continue

            if not target.is_file():
                bundle_statuses[label] = IntegrityStatus.WASHED_BY_GAME
                washed.append(label)
                continue
            cur = sha256_file(target)
            if cur == patched_sha:
                bundle_statuses[label] = IntegrityStatus.MODDED_INTACT
                any_modded_intact = True
            elif cur == clean_sha:
                bundle_statuses[label] = IntegrityStatus.WASHED_BY_GAME
                washed.append(label)
            else:
                bundle_statuses[label] = IntegrityStatus.MODIFIED_EXTERNALLY
                ext_mod.append(label)

        for _key, rec in ledger.get("lang_files", {}).items():
            patched_sha = rec.get("patched_sha256")
            if not patched_sha:
                continue
            target = Path(rec["target_path"])
            label = f"Lang/{target.name}"
            clean_sha = rec.get("clean_sha256")
            if not target.is_file():
                lang_statuses[label] = IntegrityStatus.WASHED_BY_GAME
                washed.append(label)
                continue
            cur = sha256_file(target)
            if cur == patched_sha:
                lang_statuses[label] = IntegrityStatus.MODDED_INTACT
                any_modded_intact = True
            elif cur == clean_sha:
                lang_statuses[label] = IntegrityStatus.WASHED_BY_GAME
                washed.append(label)
            else:
                lang_statuses[label] = IntegrityStatus.MODIFIED_EXTERNALLY
                ext_mod.append(label)

        for name, rec in ledger.get("voice_files", {}).items():
            patched_sha = rec.get("patched_sha256") or ""
            clean_sha = rec.get("clean_sha256") or ""
            live = Path(rec["live_path"])
            bk = self.resolve_backup_path(rec.get("backup_path"), self.voice_backup_dir) or Path(rec["backup_path"])
            cur = sha256_file(live) if live.is_file() else "MISSING"
            if patched_sha and cur == patched_sha:
                tag = "MODDED_OK"
                any_modded_intact = True
            elif clean_sha and cur == clean_sha:
                tag = "VANILLA"
                if patched_sha:
                    washed.append(name)
            elif not patched_sha:
                tag = "VANILLA"
            else:
                tag = "CHANGED_BY_UPDATE_OR_OTHER"
                ext_mod.append(name)
            voice_statuses.append(
                VoiceBankStatus(
                    name=name,
                    status=tag,
                    backup_ok=bk.is_file(),
                    live_path=str(live),
                    live_sha256=cur,
                    clean_sha256=clean_sha,
                    patched_sha256=patched_sha,
                )
            )

        has_washed = bool(washed or stale_catalog)
        if not bundle_statuses and not lang_statuses and not any(v.patched_sha256 for v in voice_statuses):
            overall = IntegrityStatus.CLEAN
        elif has_washed and not any_modded_intact and not ext_mod:
            overall = IntegrityStatus.WASHED_BY_GAME
        elif ext_mod and not any_modded_intact and not has_washed:
            overall = IntegrityStatus.MODIFIED_EXTERNALLY
        elif has_washed or ext_mod:
            overall = IntegrityStatus.PARTIAL
        else:
            overall = IntegrityStatus.MODDED_INTACT

        return IntegrityReport(
            status=overall,
            bundle_statuses=bundle_statuses,
            lang_statuses=lang_statuses,
            voice_statuses=voice_statuses,
            washed_targets=washed,
            externally_modified_targets=ext_mod,
            stale_catalog_targets=stale_catalog,
            last_profile=dict(ledger.get("last_profile") or {}),
        )

    def active_summary(self) -> dict[str, Any]:
        report = self.inspect_live_integrity()
        patched_langs = [k for k, v in report.lang_statuses.items() if v == IntegrityStatus.MODDED_INTACT]
        patched_bundles = [k for k, v in report.bundle_statuses.items() if v == IntegrityStatus.MODDED_INTACT]
        return {
            "is_modded": report.status != IntegrityStatus.CLEAN,
            "integrity_status": report.status.value,
            "patched_lang_files": patched_langs,
            "patched_bundles": patched_bundles,
            "washed_targets": report.washed_targets,
            "externally_modified_targets": report.externally_modified_targets,
            "stale_catalog_targets": report.stale_catalog_targets,
        }
