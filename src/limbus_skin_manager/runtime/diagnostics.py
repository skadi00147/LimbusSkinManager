"""Sanitized diagnostic bundle exporter (.zip) and log redaction helpers."""

from __future__ import annotations

import json
import os
import re
import tempfile
import zipfile
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..core.models import DiagnosticSnapshot, ModManifest, ProjectConfig

_WIN_USER_RE = re.compile(r"([A-Za-z]:[\\/]+Users[\\/]+)([^\\/\s\"']+)", re.IGNORECASE)
_STEAM_USERDATA_RE = re.compile(r"(userdata[\\/]+)(\d{5,})", re.IGNORECASE)
_ARCHIVE_TEMP_SEGMENTS = (
    "rar$",
    "7zo",
    "temp1_",
    "bandizip",
    "wzse",
    "360zip",
    "bztmp",
    "haozip",
    "peazip",
)

SESSION_LOG_FILENAME = "session.log"
MAX_PERSISTENT_LOG_LINES = 800


def detect_temp_launch_risk(workspace_root: Path) -> str | None:
    """
    Detect whether the manager is being launched from a volatile temp/archive-preview directory
    (e.g. WinRAR/7-Zip/Bandizip/Windows %TEMP%). Returns a user-facing reason or None if safe.
    """
    if os.environ.get("LIMBUS_ALLOW_TEMP_WORKSPACE", "").strip() == "1":
        return None
    try:
        resolved = workspace_root.resolve()
    except Exception:
        resolved = workspace_root
    norm_low = str(resolved).replace("/", "\\").lower()

    # 1. Explicit archive-extractor temp folder patterns
    for seg in _ARCHIVE_TEMP_SEGMENTS:
        if seg in norm_low:
            return (
                f"检测到当前运行目录位于压缩软件临时预览目录（含 '{seg}'）：\n{resolved}\n\n"
                "直接在压缩包内双击运行会导致原版备份 (.state) 在关闭压缩软件后被系统自动清空，引发无法还原或脏缓存拦截！\n"
                "请先将整个压缩包【完整解压】到固定文件夹（例如 D:\\LimbusSkinManager\\）后再启动。"
            )

    # 2. System %TEMP% / %TMP% / AppData\Local\Temp
    temp_roots: list[Path] = []
    for raw_env in (os.environ.get("TEMP"), os.environ.get("TMP"), tempfile.gettempdir()):
        if raw_env:
            try:
                temp_roots.append(Path(raw_env).resolve())
            except Exception:
                pass
    for troot in temp_roots:
        try:
            resolved.relative_to(troot)
            return (
                f"检测到当前运行目录位于系统临时目录 (%TEMP%) 内：\n{resolved}\n\n"
                "系统或压缩软件随时会清理临时目录，导致原版备份 (.state) 丢失！\n"
                "请先将整个压缩包【完整解压】到固定文件夹（例如 D:\\LimbusSkinManager\\）后再启动。"
            )
        except ValueError:
            continue
    if "\\appdata\\local\\temp\\" in norm_low or norm_low.endswith("\\appdata\\local\\temp"):
        return (
            f"检测到当前运行目录位于 AppData\\Local\\Temp 临时目录：\n{resolved}\n\n"
            "请先将整个压缩包【完整解压】到固定文件夹（例如 D:\\LimbusSkinManager\\）后再启动。"
        )
    return None


def append_persistent_log(state_dir: Path, message: str, *, max_lines: int = MAX_PERSISTENT_LOG_LINES) -> None:
    """Append a single timestamped sanitized line to .state/session.log with bounded retention."""
    try:
        state_dir.mkdir(parents=True, exist_ok=True)
        log_path = state_dir / SESSION_LOG_FILENAME
        stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        clean_msg = sanitize_text(str(message)).replace("\r", " ").replace("\n", " | ")
        line = f"[{stamp}] {clean_msg}"

        existing: list[str] = []
        if log_path.is_file():
            existing = log_path.read_text(encoding="utf-8", errors="ignore").splitlines()
        existing.append(line)
        if len(existing) > max_lines:
            existing = existing[-max_lines:]
        tmp = log_path.with_name(f"{log_path.name}.tmp")
        tmp.write_text("\n".join(existing) + "\n", encoding="utf-8")
        tmp.replace(log_path)
    except Exception:
        pass


def read_persistent_log(state_dir: Path, *, max_lines: int = MAX_PERSISTENT_LOG_LINES) -> list[str]:
    """Read persisted session log lines from .state/session.log if present."""
    log_path = state_dir / SESSION_LOG_FILENAME
    if not log_path.is_file():
        return []
    try:
        lines = log_path.read_text(encoding="utf-8", errors="ignore").splitlines()
        return lines[-max_lines:] if len(lines) > max_lines else lines
    except Exception:
        return []


def sanitize_text(text: str) -> str:
    """Redact local Windows usernames and Steam user IDs from text."""
    if not text:
        return ""
    out = text
    try:
        home_str = str(Path.home())
        if home_str:
            out = out.replace(home_str, "<HOME>").replace(home_str.replace("\\", "/"), "<HOME>")
    except Exception:
        pass
    out = _WIN_USER_RE.sub(r"\1<USER>", out)
    out = _STEAM_USERDATA_RE.sub(r"\1<STEAM_ID>", out)
    return out


def sanitize_obj(obj: Any) -> Any:
    """Recursively sanitize paths and strings inside JSON-serializable structures."""
    if isinstance(obj, str):
        return sanitize_text(obj)
    if isinstance(obj, Path):
        return sanitize_text(str(obj))
    if isinstance(obj, dict):
        return {sanitize_text(str(k)): sanitize_obj(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [sanitize_obj(v) for v in obj]
    return obj


def _safe_read_json(path: Path) -> Any:
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception as exc:
        return {"_read_error": str(exc)}


def export_diagnostic_zip(
    cfg: ProjectConfig,
    snapshot: DiagnosticSnapshot,
    manifests: list[ModManifest],
    session_logs: list[str],
    out_zip: Path,
) -> Path:
    """Write a sanitized diagnostic archive (.zip) for troubleshooting."""
    out_zip.parent.mkdir(parents=True, exist_ok=True)
    tmp_zip = out_zip.with_suffix(".zip.tmp")

    env_payload = sanitize_obj(asdict(snapshot))
    ledger_payload = sanitize_obj(_safe_read_json(cfg.state_dir / "ledger.json") or {})
    tx_pending_payload = sanitize_obj(_safe_read_json(cfg.state_dir / "tx_pending.json"))
    manifests_payload = sanitize_obj(
        [
            {
                "dir_name": m.dir_name,
                "mod_id": m.mod_id,
                "name": m.name,
                "author": m.author,
                "version": m.version,
                "pid": m.target_personality_id,
                "target_kind": m.target_kind,
                "schema_version": m.schema_version,
                "pack_id": m.pack_id,
                "illust_tier": m.illust_tier,
                "sync_role": m.sync_role.value,
                "optional_sync": m.optional_sync,
                "partner_mods": m.partner_mods,
                "combo_mirror_hosts": m.combo_mirror_hosts,
                "has_shared_optional_locale": m.has_shared_optional_locale,
                "is_u1_only": m.is_u1_only,
                "has_illust": m.has_illust,
                "has_sd_frames": m.has_sd_frames,
                "has_spine": m.has_spine,
                "has_lang": m.has_lang,
                "voice_count": m.voice_count,
                "unknown_fields": m.unknown_fields,
                "warnings": m.warnings,
            }
            for m in manifests
        ]
    )
    persisted_lines = read_persistent_log(cfg.state_dir)
    merged_log_lines: list[str] = []
    if persisted_lines:
        merged_log_lines.extend(sanitize_text(line) for line in persisted_lines)
        # Include any in-memory session lines that aren't already mirrored in persisted_lines
        persisted_tail_joined = "\n".join(merged_log_lines[-len(session_logs) - 20 :]) if session_logs else ""
        extra_mem: list[str] = []
        for raw_line in session_logs:
            cleaned = sanitize_text(raw_line).replace("\r", " ").replace("\n", " | ")
            if cleaned and cleaned not in persisted_tail_joined:
                extra_mem.append(cleaned)
        if extra_mem:
            merged_log_lines.append("--- Current Session (In-Memory) ---")
            merged_log_lines.extend(extra_mem)
    else:
        merged_log_lines.extend(sanitize_text(line) for line in session_logs)

    redacted_log = "\n".join(merged_log_lines)
    if not redacted_log:
        redacted_log = f"[Generated at {datetime.now(timezone.utc).isoformat()}] (no session logs recorded)\n"

    with zipfile.ZipFile(tmp_zip, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        zf.writestr("env_status.json", json.dumps(env_payload, ensure_ascii=False, indent=2) + "\n")
        zf.writestr("state_ledger.json", json.dumps(ledger_payload, ensure_ascii=False, indent=2) + "\n")
        if tx_pending_payload is not None:
            zf.writestr("tx_pending.json", json.dumps(tx_pending_payload, ensure_ascii=False, indent=2) + "\n")
        zf.writestr("mods_manifests.json", json.dumps(manifests_payload, ensure_ascii=False, indent=2) + "\n")
        zf.writestr("session_log.txt", redacted_log + ("\n" if not redacted_log.endswith("\n") else ""))

    tmp_zip.replace(out_zip)
    return out_zip
