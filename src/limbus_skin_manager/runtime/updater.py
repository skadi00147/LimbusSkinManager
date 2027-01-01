"""Online incremental updater with GitHub + multi-mirror fallback, SHA-256 verification, and rollback."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from .. import __version__
from ..core.manifest import is_version_below

DEFAULT_GITHUB_REPO = "skadi00147/LimbusSkinManager"
DEFAULT_RUNTIME_VERSION = "2.0.0"
MAX_PATCH_ZIP_BYTES = 20 * 1024 * 1024  # 20 MiB safety ceiling for pure-Python patch zip

# Ordered mirror prefixes (domestic fast mirrors first, official GitHub last as direct fallback)
DEFAULT_MIRROR_PREFIXES: tuple[str, ...] = (
    "https://ghfast.top/",
    "https://gh-proxy.com/",
    "https://mirror.ghproxy.com/",
    "",
)

FORBIDDEN_PATCH_SUFFIXES: frozenset[str] = frozenset(
    {".exe", ".dll", ".pyd", ".so", ".dylib", ".bat", ".cmd", ".ps1", ".vbs", ".msi", ".scr", ".com"}
)


@dataclass(frozen=True)
class UpdateReleaseInfo:
    version: str
    min_runtime_version: str = DEFAULT_RUNTIME_VERSION
    requires_full_zip: bool = False
    patch_zip_name: str = ""
    patch_sha256: str = ""
    patch_size_bytes: int = 0
    patch_urls: list[str] = field(default_factory=list)
    full_zip_url: str = ""
    changelog: str = ""
    published_at: str = ""
    manifest_source_url: str = ""


@dataclass(frozen=True)
class UpdateCheckResult:
    ok: bool
    current_version: str
    has_update: bool = False
    can_incremental: bool = False
    release: UpdateReleaseInfo | None = None
    source_url: str = ""
    error_message: str = ""
    tried_urls: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class UpdateApplyResult:
    success: bool
    previous_version: str
    new_version: str = ""
    source_url: str = ""
    rollback_dir: str = ""
    error_message: str = ""
    rolled_back: bool = False


def expand_mirror_urls(raw_url: str, mirror_prefixes: tuple[str, ...] = DEFAULT_MIRROR_PREFIXES) -> list[str]:
    """Expand a raw github.com URL into an ordered list of mirror + direct fallback URLs."""
    url = str(raw_url or "").strip()
    if not url:
        return []
    if not url.startswith("https://github.com/"):
        return [url]
    out: list[str] = []
    for prefix in mirror_prefixes:
        cand = f"{prefix}{url}" if prefix else url
        if cand not in out:
            out.append(cand)
    return out


def default_manifest_urls(repo: str = DEFAULT_GITHUB_REPO) -> list[str]:
    raw = f"https://github.com/{repo}/releases/latest/download/latest.json"
    return expand_mirror_urls(raw)


def load_update_settings(workspace_root: Path) -> dict[str, Any]:
    """Read optional update settings from config.json / config.local.json without failing on bad JSON."""
    merged: dict[str, Any] = {
        "auto_check_updates": True,
        "update_repo": DEFAULT_GITHUB_REPO,
        "update_manifest_urls": [],
    }
    for fname in ("config.json", "config.local.json"):
        p = workspace_root / fname
        if not p.is_file():
            continue
        try:
            raw = json.loads(p.read_text(encoding="utf-8-sig"))
        except Exception:
            continue
        if not isinstance(raw, dict):
            continue
        if "auto_check_updates" in raw:
            merged["auto_check_updates"] = bool(raw["auto_check_updates"])
        if str(raw.get("update_repo") or "").strip():
            merged["update_repo"] = str(raw["update_repo"]).strip()
        if isinstance(raw.get("update_manifest_urls"), list):
            urls = [str(u).strip() for u in raw["update_manifest_urls"] if str(u).strip()]
            if urls:
                merged["update_manifest_urls"] = urls
    return merged


def get_local_runtime_version(workspace_root: Path) -> str:
    ver_file = workspace_root / "runtime" / "RUNTIME_VERSION"
    if ver_file.is_file():
        try:
            txt = ver_file.read_text(encoding="utf-8").strip().splitlines()
            if txt and txt[0].strip():
                return txt[0].strip()
        except OSError:
            pass
    return DEFAULT_RUNTIME_VERSION


def _http_fetch_bytes(
    url: str,
    *,
    timeout: float = 6.0,
    max_bytes: int = MAX_PATCH_ZIP_BYTES,
    progress_cb: Callable[[int, int], None] | None = None,
) -> bytes:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": f"LimbusSkinManager/{__version__}",
            "Accept": "*/*",
            "Cache-Control": "no-cache",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        cl_hdr = resp.headers.get("Content-Length")
        total = int(cl_hdr) if (cl_hdr and cl_hdr.isdigit()) else 0
        if total > max_bytes:
            raise ValueError(f"远端文件体积异常过大 ({total} bytes > {max_bytes})")
        buf = bytearray()
        downloaded = 0
        while True:
            chunk = resp.read(65536)
            if not chunk:
                break
            downloaded += len(chunk)
            if downloaded > max_bytes:
                raise ValueError(f"下载体积超出安全上限 ({max_bytes} bytes)")
            buf.extend(chunk)
            if progress_cb is not None:
                progress_cb(downloaded, total)
        return bytes(buf)


def parse_release_manifest(payload: dict[str, Any], source_url: str = "") -> UpdateReleaseInfo:
    if not isinstance(payload, dict):
        raise ValueError("更新清单格式无效：期望 JSON 对象")
    version = str(payload.get("version") or "").strip().lstrip("vV")
    if not version:
        raise ValueError("更新清单缺少 version 字段")
    raw_urls = payload.get("patch_urls")
    patch_urls: list[str] = []
    if isinstance(raw_urls, list):
        for u in raw_urls:
            s = str(u or "").strip()
            if s and s not in patch_urls:
                patch_urls.append(s)
    elif isinstance(payload.get("patch_url"), str) and payload["patch_url"].strip():
        patch_urls = expand_mirror_urls(payload["patch_url"].strip())

    # If manifest only listed a raw github.com URL, automatically prepend domestic mirrors
    if len(patch_urls) == 1 and patch_urls[0].startswith("https://github.com/"):
        patch_urls = expand_mirror_urls(patch_urls[0])

    return UpdateReleaseInfo(
        version=version,
        min_runtime_version=str(payload.get("min_runtime_version") or DEFAULT_RUNTIME_VERSION).strip(),
        requires_full_zip=bool(payload.get("requires_full_zip", False)),
        patch_zip_name=str(payload.get("patch_zip_name") or "").strip(),
        patch_sha256=str(payload.get("patch_sha256") or "").strip().lower(),
        patch_size_bytes=int(payload.get("patch_size_bytes") or 0),
        patch_urls=patch_urls,
        full_zip_url=str(payload.get("full_zip_url") or "").strip(),
        changelog=str(payload.get("changelog") or "").strip(),
        published_at=str(payload.get("published_at") or "").strip(),
        manifest_source_url=source_url,
    )


def check_for_updates(
    workspace_root: Path,
    *,
    current_version: str = __version__,
    manifest_urls: list[str] | None = None,
    timeout: float = 5.0,
    fetcher: Callable[[str, float], bytes] | None = None,
) -> UpdateCheckResult:
    """Check GitHub + mirror endpoints for a newer LimbusSkinManager release."""
    settings = load_update_settings(workspace_root)
    if manifest_urls is not None:
        urls = [u for u in manifest_urls if str(u).strip()]
    else:
        custom_urls = list(settings.get("update_manifest_urls") or [])
        repo = str(settings.get("update_repo") or DEFAULT_GITHUB_REPO)
        urls = custom_urls + [u for u in default_manifest_urls(repo) if u not in custom_urls]

    tried: list[str] = []
    last_err = ""
    release: UpdateReleaseInfo | None = None
    hit_url = ""

    for url in urls:
        tried.append(url)
        try:
            raw = fetcher(url, timeout) if fetcher is not None else _http_fetch_bytes(url, timeout=timeout, max_bytes=1024 * 1024)
            data = json.loads(raw.decode("utf-8-sig"))
            release = parse_release_manifest(data, source_url=url)
            hit_url = url
            break
        except Exception as exc:
            last_err = f"{url}: {exc}"
            continue

    if release is None:
        return UpdateCheckResult(
            ok=False,
            current_version=current_version,
            has_update=False,
            can_incremental=False,
            error_message=f"无法连接更新源（可忽略或稍后重试）：{last_err}",
            tried_urls=tried,
        )

    has_update = is_version_below(current_version, release.version)
    local_rt = get_local_runtime_version(workspace_root)
    runtime_ok = not is_version_below(local_rt, release.min_runtime_version)
    has_src_layout = (workspace_root / "src" / "limbus_skin_manager" / "__init__.py").is_file()
    can_inc = bool(
        has_update
        and not release.requires_full_zip
        and runtime_ok
        and has_src_layout
        and release.patch_urls
        and len(release.patch_sha256) == 64
    )

    return UpdateCheckResult(
        ok=True,
        current_version=current_version,
        has_update=has_update,
        can_incremental=can_inc,
        release=release,
        source_url=hit_url,
        tried_urls=tried,
    )


def _validate_patch_zip_entries(zf: zipfile.ZipFile, expected_version: str) -> list[str]:
    """Validate that a patch zip only contains safe pure-source files under src/limbus_skin_manager/."""
    valid_members: list[str] = []
    found_init = False
    for info in zf.infolist():
        name = info.filename.replace("\\", "/")
        if not name or name.endswith("/"):
            continue
        if name.startswith("/") or ":" in name.split("/", 1)[0]:
            raise ValueError(f"拒绝非法绝对路径成员：{name}")
        parts = [p for p in name.split("/") if p]
        if any(p in ("..", ".") for p in parts):
            raise ValueError(f"拒绝路径穿越成员：{name}")
        if not name.startswith("src/limbus_skin_manager/"):
            raise ValueError(f"增量补丁包包含越界文件（仅允许 src/limbus_skin_manager/）：{name}")
        suffix = Path(name).suffix.lower()
        if suffix in FORBIDDEN_PATCH_SUFFIXES:
            raise ValueError(f"增量补丁包拒绝包含二进制/可执行文件：{name}")
        if name == "src/limbus_skin_manager/__init__.py":
            found_init = True
        valid_members.append(name)

    if not found_init:
        raise ValueError("增量补丁包缺少 src/limbus_skin_manager/__init__.py")

    init_text = zf.read("src/limbus_skin_manager/__init__.py").decode("utf-8", errors="replace")
    m = re.search(r'__version__\s*=\s*["\']([^"\']+)["\']', init_text)
    if not m:
        raise ValueError("增量补丁包 __init__.py 缺少有效 __version__ 声明")
    pkg_ver = m.group(1).strip()
    if expected_version and pkg_ver != expected_version:
        raise ValueError(f"增量补丁包内部版本 ({pkg_ver}) 与清单声明版本 ({expected_version}) 不一致")
    return valid_members


def _compile_check_python_tree(pkg_dir: Path) -> None:
    """Syntax-verify every extracted .py file before swapping into live src/."""
    for py_file in sorted(pkg_dir.rglob("*.py")):
        src = py_file.read_text(encoding="utf-8")
        compile(src, str(py_file), "exec")


def _prune_old_rollbacks(rollback_root: Path, keep: int = 2) -> None:
    if not rollback_root.is_dir():
        return
    dirs = sorted((p for p in rollback_root.iterdir() if p.is_dir()), key=lambda p: p.name, reverse=True)
    for stale in dirs[keep:]:
        shutil.rmtree(stale, ignore_errors=True)


def apply_incremental_update(
    workspace_root: Path,
    release: UpdateReleaseInfo,
    *,
    current_version: str = __version__,
    timeout: float = 20.0,
    progress_cb: Callable[[str, int, int], None] | None = None,
    downloader: Callable[[str, float], bytes] | None = None,
) -> UpdateApplyResult:
    """
    Download, SHA-256 verify, syntax-check, and atomically swap src/limbus_skin_manager/ in-place.
    Strictly preserves mods/, .state/, config.local.json, and runtime/.
    """
    ws = workspace_root.resolve()
    live_pkg_dir = ws / "src" / "limbus_skin_manager"
    if not (live_pkg_dir / "__init__.py").is_file():
        return UpdateApplyResult(
            success=False,
            previous_version=current_version,
            error_message=f"当前目录不是标准源码布局（未找到 {live_pkg_dir}），请下载完整便携包更新。",
        )

    expected_sha = release.patch_sha256.strip().lower()
    if len(expected_sha) != 64:
        return UpdateApplyResult(
            success=False,
            previous_version=current_version,
            error_message="更新清单缺少合法的 64 位 SHA-256 校验值，已拒绝增量更新。",
        )
    if not release.patch_urls:
        return UpdateApplyResult(
            success=False,
            previous_version=current_version,
            error_message="更新清单未提供增量补丁下载地址。",
        )

    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    staging_root = ws / ".build" / f"update_staging_{ts}"
    staging_root.mkdir(parents=True, exist_ok=True)
    patch_zip_path = staging_root / (release.patch_zip_name or f"patch_v{release.version}.zip")

    try:
        downloaded_bytes: bytes | None = None
        hit_url = ""
        dl_errors: list[str] = []

        for idx, url in enumerate(release.patch_urls, 1):
            if progress_cb is not None:
                progress_cb(f"正在从镜像源 {idx}/{len(release.patch_urls)} 下载增量更新包...", 0, 0)
            try:
                if downloader is not None:
                    raw = downloader(url, timeout)
                else:
                    raw = _http_fetch_bytes(
                        url,
                        timeout=timeout,
                        max_bytes=MAX_PATCH_ZIP_BYTES,
                        progress_cb=(
                            (lambda cur, tot: progress_cb("正在下载增量更新包...", cur, tot))
                            if progress_cb is not None
                            else None
                        ),
                    )
                actual_sha = hashlib.sha256(raw).hexdigest().lower()
                if actual_sha != expected_sha:
                    dl_errors.append(f"{url}: SHA-256 不匹配 (got {actual_sha[:12]}, want {expected_sha[:12]})")
                    continue
                downloaded_bytes = raw
                hit_url = url
                break
            except Exception as exc:
                dl_errors.append(f"{url}: {exc}")
                continue

        if downloaded_bytes is None:
            return UpdateApplyResult(
                success=False,
                previous_version=current_version,
                error_message="所有镜像源下载或校验均失败：" + " | ".join(dl_errors[:3]),
            )

        patch_zip_path.write_bytes(downloaded_bytes)

        if progress_cb is not None:
            progress_cb("正在校验补丁包完整性与文件安全白名单...", 0, 0)

        unpacked_root = staging_root / "unpacked"
        with zipfile.ZipFile(patch_zip_path, "r") as zf:
            bad_entry = zf.testzip()
            if bad_entry is not None:
                raise RuntimeError(f"补丁压缩包已损坏：{bad_entry}")
            members = _validate_patch_zip_entries(zf, release.version)
            for member in members:
                dest = (unpacked_root / member).resolve()
                if not str(dest).startswith(str(unpacked_root.resolve())):
                    raise ValueError(f"检测到非法解压目标路径：{member}")
                dest.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(member, "r") as src_f, dest.open("wb") as dst_f:
                    shutil.copyfileobj(src_f, dst_f)

        new_pkg_dir = unpacked_root / "src" / "limbus_skin_manager"
        _compile_check_python_tree(new_pkg_dir)

        if progress_cb is not None:
            progress_cb("正在备份当前版本并原位替换源码（保留 mods 与 .state）...", 0, 0)

        rollback_root = ws / ".state" / "update_rollback"
        rollback_dir = rollback_root / f"v{current_version}_{ts}"
        rollback_dir.mkdir(parents=True, exist_ok=True)
        shutil.copytree(
            live_pkg_dir,
            rollback_dir / "limbus_skin_manager",
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
        )

        # Atomic-style swap inside src/ with automatic rollback on failure
        old_swap_dir = ws / "src" / f".limbus_skin_manager_old_{ts}"
        staged_swap_dir = ws / "src" / f".limbus_skin_manager_new_{ts}"
        if staged_swap_dir.exists():
            shutil.rmtree(staged_swap_dir, ignore_errors=True)
        shutil.copytree(new_pkg_dir, staged_swap_dir)

        moved_old = False
        try:
            live_pkg_dir.rename(old_swap_dir)
            moved_old = True
            staged_swap_dir.rename(live_pkg_dir)
        except Exception as swap_exc:
            if moved_old and not live_pkg_dir.exists() and old_swap_dir.exists():
                try:
                    old_swap_dir.rename(live_pkg_dir)
                except Exception:
                    shutil.copytree(rollback_dir / "limbus_skin_manager", live_pkg_dir, dirs_exist_ok=True)
            shutil.rmtree(staged_swap_dir, ignore_errors=True)
            return UpdateApplyResult(
                success=False,
                previous_version=current_version,
                rollback_dir=str(rollback_dir),
                rolled_back=True,
                error_message=f"原位替换源码失败并已自动回滚至 v{current_version}：{swap_exc}",
            )

        shutil.rmtree(old_swap_dir, ignore_errors=True)
        _prune_old_rollbacks(rollback_root, keep=2)

        return UpdateApplyResult(
            success=True,
            previous_version=current_version,
            new_version=release.version,
            source_url=hit_url,
            rollback_dir=str(rollback_dir),
        )
    except Exception as exc:
        return UpdateApplyResult(
            success=False,
            previous_version=current_version,
            error_message=f"增量更新失败：{exc}",
        )
    finally:
        shutil.rmtree(staging_root, ignore_errors=True)


def restart_manager_gui(workspace_root: Path) -> bool:
    """Spawn a fresh LimbusSkinManager GUI process so the updated code loads cleanly."""
    ws = workspace_root.resolve()
    portable_pyw = ws / "runtime" / "pythonw.exe"
    exe = str(portable_pyw) if portable_pyw.is_file() else sys.executable
    cmd = [exe, "-X", "utf8", "-m", "limbus_skin_manager.ui.app"]
    flags = 0
    if os.name == "nt":
        flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ws / "src") + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    subprocess.Popen(cmd, cwd=str(ws), env=env, creationflags=flags)
    return True
