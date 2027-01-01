#!/usr/bin/env python3
"""
Limbus Skin Spec v2 — 创作者半自动制包工具箱 (Creator Kit)
Copyright (c) 2026-2027 skadi00147 (https://github.com/skadi00147/LimbusSkinManager)
Licensed under PolyForm Noncommercial License 1.0.0.

零额外依赖（直接使用绿色版 LimbusSkinManager 自带的 runtime/python.exe 即可运行）：
  1. probe         — 按中文名或 5 位 PID 只读反查人格、技能 ID、立绘槽位与 SD 帧表
  2. cut-illust    — 1 张高清插画一键裁出官服立绘四件套（支持三破静态化自动写清单）
  3. export-sd-ref — 只读导出本机原版 SD 帧参考底板 + #00FF00 绿幕垫底图 + sd_layout.json
  4. align-sd      — 可选自动抠绿幕去绿边 + 按原版脚底/身高自动计算 visual.frame_params
  5. recolor-fx    — 只读扫描粒子与本地特效材质，一键生成 Spec v2 源码驱动改色配方
  6. gen-image     — 默认走火山方舟 Seedream / 兼容图像编辑 API 单帧出图（密钥仅读环境变量）
"""

from __future__ import annotations

import argparse
import base64
import colorsys
import json
import math
import os
import sys
import urllib.error
import urllib.request
import warnings
from pathlib import Path
from typing import Any

from PIL import Image, ImageOps

# Ensure local src/ is importable whether run from repo root or portable LimbusSkinManager dir
_SCRIPT_DIR = Path(__file__).resolve().parent
_CANDIDATE_ROOTS = [_SCRIPT_DIR.parent, Path.cwd()]
for _cand in _CANDIDATE_ROOTS:
    if (_cand / "src" / "limbus_skin_manager").is_dir():
        _src_str = str(_cand / "src")
        if _src_str not in sys.path:
            sys.path.insert(0, _src_str)
        break


def _ensure_lsm_path(lsm_dir: str | None) -> None:
    if lsm_dir:
        p = Path(lsm_dir).resolve()
        src = p / "src" if (p / "src" / "limbus_skin_manager").is_dir() else p
        if str(src) not in sys.path:
            sys.path.insert(0, str(src))


def _load_or_init_manifest(manifest_path: Path, pid: int, display_name: str = "", author: str = "") -> dict[str, Any]:
    if manifest_path.is_file():
        data = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
        if isinstance(data, dict):
            data.setdefault("schema_version", 2)
            data.setdefault("meta", {})
            data.setdefault("target", {"kind": "personality", "personality_id": pid})
            data.setdefault("compat", {"targets": ["steam_official"]})
            data.setdefault("visual", {})
            data.setdefault("locale", {})
            data.setdefault("fx", {})
            return data
    skin_id = f"{pid}_custom_skin"
    return {
        "schema_version": 2,
        "skin_id": skin_id,
        "enabled": True,
        "priority": 100,
        "meta": {
            "display_name": display_name or f"PID {pid} 自定义皮肤",
            "character_label": f"PID {pid}",
            "version": "1.0.0",
            "author": author or "Creator",
            "description": "使用 Limbus Skin Spec v2 Creator Kit 制作的无损官服皮肤包",
            "illust_tier": "none",
        },
        "target": {
            "kind": "personality",
            "personality_id": pid,
        },
        "compat": {
            "targets": ["steam_official"],
        },
        "visual": {
            "force_rgba32_atlas": True,
            "illust_params": {},
            "frame_params": {},
            "spine_targets": {},
        },
        "locale": {
            "skill_names": {},
        },
    }


def _save_manifest(manifest_path: Path, data: dict[str, Any]) -> None:
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


# ---------------------------------------------------------------------------
# 1. probe — 只读反查 PID / 技能 ID / 立绘与 SD 帧槽位
# ---------------------------------------------------------------------------

def cmd_probe(args: argparse.Namespace) -> int:
    _ensure_lsm_path(args.lsm_dir)
    import UnityPy
    from limbus_skin_manager.core.environment import (
        FALLBACK_UNITY_VERSION,
        find_all_personality_bundles,
        find_personality_bundles,
        load_config,
    )
    from limbus_skin_manager.core.patchers.sd_frame_builder import _collect_sd_meta_in_memory

    warnings.filterwarnings("ignore", message=".*No valid Unity version found.*")
    UnityPy.config.FALLBACK_UNITY_VERSION = FALLBACK_UNITY_VERSION

    cfg = load_config()
    lang_root = cfg.game_data_dir / "Lang"
    all_bundles = find_all_personality_bundles(cfg)
    pid = args.pid

    if pid is None:
        kw = str(args.query or "").strip()
        if not kw:
            print("请提供 --pid <5位数字> 或 --query <中文关键词>", file=sys.stderr)
            return 1
        hits = []
        if lang_root.is_dir():
            for pf in sorted(lang_root.rglob("Personalities.json"))[:1]:
                data = json.loads(pf.read_text(encoding="utf-8-sig"))
                for item in data.get("dataList", []):
                    item_pid = int(item.get("id", 0))
                    label = f"{item.get('name', '')} | {str(item.get('title', '')).replace(chr(10), ' ')}"
                    if kw.lower() in label.lower():
                        cached = item_pid in all_bundles and "main" in all_bundles[item_pid] and all_bundles[item_pid]["main"].is_cached
                        hits.append({"pid": item_pid, "label": label, "cached": cached})
        print(json.dumps({"matched_personalities": hits}, ensure_ascii=False, indent=2))
        if not hits:
            return 1
        if len(hits) > 1 and not args.first:
            print("\n提示：匹配到多个人格，请用 --pid <具体PID> 指定其中一个继续探测。")
            return 0
        pid = hits[0]["pid"]

    bundles = find_personality_bundles(cfg, pid)
    illusts = []
    sd_frames: dict[str, Any] = {}
    for role, rec in bundles.items():
        if not rec.is_cached or role not in ("main", "sd", "external_sd"):
            continue
        env = UnityPy.load(rec.data_path.read_bytes())
        obj_by_pid = {int(o.path_id): o for o in env.objects}
        for obj in env.objects:
            if obj.type.name == "Texture2D":
                tex = obj.read()
                tname = str(tex.m_Name)
                if str(pid) in tname and not tname.startswith("sactx-"):
                    illusts.append({"role": role, "name": tname, "w": int(tex.m_Width), "h": int(tex.m_Height)})
        meta = _collect_sd_meta_in_memory(env, obj_by_pid, str(pid), role)
        for k, v in meta.items():
            sd_frames.setdefault(
                k,
                {
                    "role": role,
                    "w": int(v["width"]),
                    "h": int(v["height"]),
                    "pivot_x": round(float(v["pivot_x"]), 4),
                    "pivot_y": round(float(v["pivot_y"]), 4),
                    "source_type": v["source_type"],
                },
            )

    skills = []
    if lang_root.is_dir():
        for sf in sorted(lang_root.rglob("Skills_personality-*.json")):
            try:
                d = json.loads(sf.read_text(encoding="utf-8-sig"))
            except Exception:
                continue
            for item in d.get("dataList", []):
                sid = str(item.get("id", ""))
                if sid.startswith(str(pid)):
                    lvl0 = (item.get("levelList") or [{}])[0]
                    skills.append({"id": sid, "name": lvl0.get("name", "")})
            if skills:
                break

    result = {
        "pid": pid,
        "bundles": {r: {"cached": b.is_cached, "filename": b.bundle_filename} for r, b in bundles.items()},
        "illust_and_icon_slots": illusts,
        "skills": skills,
        "sd_frame_count": len(sd_frames),
        "sd_frames": sd_frames,
    }
    if args.out:
        out_p = Path(args.out)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"[probe] 已写入 {out_p} (立绘/图标 {len(illusts)} 个, 技能 {len(skills)} 个, SD 帧 {len(sd_frames)} 个)")
    else:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


# ---------------------------------------------------------------------------
# 2. cut-illust — 1 张高清插画一键裁出官服立绘四件套（+ 可选三破静态化）
# ---------------------------------------------------------------------------

def _cover_crop(img: Image.Image, target_w: int, target_h: int, focus_x: float, focus_y: float) -> Image.Image:
    """Aspect-fill crop centered around normalized focus point (focus_x, focus_y)."""
    src = img.convert("RGBA")
    sw, sh = src.size
    target_ratio = target_w / float(target_h)
    src_ratio = sw / float(sh)

    if src_ratio > target_ratio:
        # Source is wider -> crop width
        crop_h = sh
        crop_w = max(1, int(round(sh * target_ratio)))
    else:
        # Source is taller -> crop height
        crop_w = sw
        crop_h = max(1, int(round(sw / target_ratio)))

    cx = int(round(focus_x * sw))
    cy = int(round(focus_y * sh))
    x0 = max(0, min(sw - crop_w, cx - crop_w // 2))
    y0 = max(0, min(sh - crop_h, cy - crop_h // 2))
    cropped = src.crop((x0, y0, x0 + crop_w, y0 + crop_h))
    return cropped.resize((target_w, target_h), Image.Resampling.LANCZOS)


def _generate_illust_set(
    src_img: Image.Image,
    illust_dir: Path,
    prefix: str,
    focus_x: float,
    focus_y: float,
    profile_focus_y: float,
) -> list[str]:
    specs = [
        (f"{prefix}.png", 1920, 1080, focus_x, focus_y),
        (f"{prefix}_info.png", 537, 827, focus_x, focus_y),
        (f"{prefix}_profile.png", 256, 256, focus_x, profile_focus_y),
        (f"{prefix}_profile_support_personality.png", 197, 982, focus_x, focus_y),
    ]
    written = []
    for fname, tw, th, fx, fy in specs:
        out_im = _cover_crop(src_img, tw, th, fx, fy)
        out_im.save(illust_dir / fname, format="PNG")
        written.append(fname)
    return written


def cmd_cut_illust(args: argparse.Namespace) -> int:
    src_path = Path(args.src)
    if not src_path.is_file():
        print(f"找不到源图：{src_path}", file=sys.stderr)
        return 1

    skin_dir = Path(args.out)
    illust_dir = skin_dir / "assets" / "illust"
    illust_dir.mkdir(parents=True, exist_ok=True)

    fx = max(0.0, min(1.0, float(args.focus_x)))
    fy = max(0.0, min(1.0, float(args.focus_y)))
    pfy = max(0.0, min(1.0, float(args.profile_focus_y)))

    with Image.open(src_path) as u1_img:
        u1_files = _generate_illust_set(u1_img, illust_dir, f"{args.pid}_normal", fx, fy, pfy)
        # Also write preview.png at skin root if not present
        preview_path = skin_dir / "preview.png"
        if not preview_path.exists() or args.overwrite_preview:
            _cover_crop(u1_img, 537, 827, fx, fy).save(preview_path, format="PNG")

    u3_files: list[str] = []
    if args.with_u3_static or args.u3_src:
        u3_path = Path(args.u3_src) if args.u3_src else src_path
        if not u3_path.is_file():
            print(f"找不到三破源图：{u3_path}", file=sys.stderr)
            return 1
        with Image.open(u3_path) as u3_img:
            u3_files = _generate_illust_set(u3_img, illust_dir, f"{args.pid}_gacksung", fx, fy, pfy)

    if not args.no_manifest:
        mpath = skin_dir / "manifest.json"
        manifest = _load_or_init_manifest(mpath, args.pid, args.display_name or "", args.author or "")
        manifest.setdefault("meta", {})["preview"] = "preview.png"
        if u3_files:
            manifest["meta"]["illust_tier"] = "u1_and_u3"
            manifest.setdefault("visual", {})["gacksung_static_override"] = {
                "enabled": True,
                "image": f"assets/illust/{args.pid}_gacksung.png",
                "hide_foreground": True,
                "hide_fx": True,
            }
        else:
            manifest["meta"]["illust_tier"] = "u1_only"
        _save_manifest(mpath, manifest)

    print(f"[cut-illust] PID={args.pid} 已生成一破四件套：{u1_files}")
    if u3_files:
        print(f"[cut-illust] 已生成三破静态四件套并写入 gacksung_static_override：{u3_files}")
    print(f"[cut-illust] 输出目录：{skin_dir.resolve()}")
    return 0


# ---------------------------------------------------------------------------
# 3. export-sd-ref — 只读导出原版 SD 参考底板 + 绿幕参考 + sd_layout.json
# ---------------------------------------------------------------------------

def _rgba_bbox_stats(im: Image.Image, alpha_threshold: int = 16) -> dict[str, Any]:
    rgba = im.convert("RGBA")
    w, h = rgba.size
    alpha = rgba.getchannel("A")
    mask = alpha.point(lambda a: 255 if a > alpha_threshold else 0)
    bbox = mask.getbbox()
    if bbox is None:
        return {"w": w, "h": h, "bbox": None, "occ_w": 0, "occ_h": 0, "cx": w * 0.5, "bottom_y": float(h)}
    x0, y0, x1, y1 = bbox
    return {
        "w": w,
        "h": h,
        "bbox": [x0, y0, x1, y1],
        "occ_w": x1 - x0,
        "occ_h": y1 - y0,
        "cx": round((x0 + x1) * 0.5, 2),
        "top_y": y0,
        "bottom_y": y1,
    }


def _pad_on_greenscreen(im: Image.Image, pad: int = 64) -> Image.Image:
    rgba = im.convert("RGBA")
    gw = rgba.width + pad * 2
    gh = rgba.height + pad * 2
    bg = Image.new("RGBA", (gw, gh), (0, 255, 0, 255))
    bg.paste(rgba, (pad, pad), rgba)
    return bg.convert("RGB")


def cmd_export_sd_ref(args: argparse.Namespace) -> int:
    _ensure_lsm_path(args.lsm_dir)
    import UnityPy
    from limbus_skin_manager.core.environment import FALLBACK_UNITY_VERSION, find_personality_bundles, load_config
    from limbus_skin_manager.core.patchers.sd_frame_builder import _collect_sd_meta_in_memory

    warnings.filterwarnings("ignore", message=".*No valid Unity version found.*")
    UnityPy.config.FALLBACK_UNITY_VERSION = FALLBACK_UNITY_VERSION

    cfg = load_config()
    bundles = find_personality_bundles(cfg, args.pid)
    if not bundles:
        print(f"未在本机 Steam Catalog 中找到 PID={args.pid}", file=sys.stderr)
        return 1

    out_dir = Path(args.out)
    rgba_dir = out_dir / "vanilla_rgba_ref"
    green_dir = out_dir / "greenscreen_ref"
    rgba_dir.mkdir(parents=True, exist_ok=True)
    if not args.no_green:
        green_dir.mkdir(parents=True, exist_ok=True)

    layout: dict[str, Any] = {
        "pid": args.pid,
        "notice": "仅供本地临摹/生图姿势参考与自动对齐计算，严禁将原版参考图直接打包进最终皮肤 .zip！",
        "greenscreen_pad": int(args.pad),
        "frames": {},
    }

    exported = 0
    for role, rec in bundles.items():
        if not rec.is_cached or role not in ("main", "sd", "external_sd"):
            continue
        env = UnityPy.load(rec.data_path.read_bytes())
        obj_by_pid = {int(o.path_id): o for o in env.objects}
        meta = _collect_sd_meta_in_memory(env, obj_by_pid, str(args.pid), role)

        # Build SpriteAtlas lookup for atlas-packed frames
        atlas_tex_cache: dict[int, Image.Image] = {}
        sa_rd_by_key: dict[tuple[Any, ...], dict[str, Any]] = {}
        for obj in env.objects:
            if obj.type.name == "SpriteAtlas":
                sa_tree = obj.read_typetree()
                for pair in sa_tree.get("m_RenderDataMap") or []:
                    rk = pair["first"] if isinstance(pair, dict) else pair[0]
                    rv = pair["second"] if isinstance(pair, dict) else pair[1]
                    first = rk["first"] if isinstance(rk, dict) else rk[0]
                    second = rk["second"] if isinstance(rk, dict) else rk[1]
                    f_tup = tuple(first.values()) if isinstance(first, dict) else tuple(first)
                    sa_rd_by_key[(f_tup, second)] = rv

        for fname, info in sorted(meta.items()):
            if fname in layout["frames"]:
                continue
            sp_obj = obj_by_pid.get(int(info["sprite_path_id"]))
            if sp_obj is None:
                continue
            try:
                sp_img: Image.Image | None = None
                if info["source_type"] == "standalone":
                    sp_img = sp_obj.read().image.convert("RGBA")
                else:
                    sp_tree = sp_obj.read_typetree()
                    rk = sp_tree.get("m_RenderDataKey")
                    first = rk["first"] if isinstance(rk, dict) else rk[0]
                    second = rk["second"] if isinstance(rk, dict) else rk[1]
                    f_tup = tuple(first.values()) if isinstance(first, dict) else tuple(first)
                    sard = sa_rd_by_key.get((f_tup, second))
                    if sard is not None:
                        tid = int(sard["texture"]["m_PathID"])
                        if tid not in atlas_tex_cache and tid in obj_by_pid:
                            atlas_tex_cache[tid] = obj_by_pid[tid].read().image.convert("RGBA")
                        sheet = atlas_tex_cache.get(tid)
                        if sheet is not None:
                            tr = sard["textureRect"]
                            rx = int(round(float(tr["x"])))
                            ry = int(round(float(tr["y"])))
                            rw = int(round(float(tr["width"])))
                            rh = int(round(float(tr["height"])))
                            # Unity textureRect y is bottom-up; PIL crop is top-down
                            top = sheet.height - (ry + rh)
                            sp_img = sheet.crop((rx, max(0, top), rx + rw, min(sheet.height, top + rh)))
                if sp_img is None:
                    sp_img = sp_obj.read().image.convert("RGBA")
            except Exception:
                continue

            sp_img.save(rgba_dir / f"{fname}.png", format="PNG")
            if not args.no_green:
                _pad_on_greenscreen(sp_img, pad=int(args.pad)).save(green_dir / f"{fname}.png", format="PNG")

            stats = _rgba_bbox_stats(sp_img)
            layout["frames"][fname] = {
                "role": role,
                "source_type": info["source_type"],
                "width": int(info["width"]),
                "height": int(info["height"]),
                "pivot_x": round(float(info["pivot_x"]), 4),
                "pivot_y": round(float(info["pivot_y"]), 4),
                "primary_frame": info.get("primary_frame"),
                **stats,
            }
            exported += 1

    layout_path = out_dir / "sd_layout.json"
    layout_path.write_text(json.dumps(layout, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"[export-sd-ref] PID={args.pid} 已只读导出 {exported} 个 SD 参考帧到 {out_dir.resolve()}")
    print(f"[export-sd-ref] 布局基准文件：{layout_path.resolve()}")
    return 0


# ---------------------------------------------------------------------------
# 4. align-sd — 可选抠绿幕去绿边 + 按原版脚底与身高自动算 frame_params
# ---------------------------------------------------------------------------

def _chroma_key_green(im: Image.Image, tolerance: float = 42.0, despill: float = 0.85) -> Image.Image:
    """Pure-Pillow #00FF00 greenscreen chroma key + edge green-spill suppressor."""
    rgba = im.convert("RGBA")
    w, h = rgba.size
    px = rgba.load()

    # Sample border average color to verify it is indeed green-screened
    tol = max(10.0, float(tolerance))
    soft = tol * 0.65

    for y in range(h):
        for x in range(w):
            r, g, b, a = px[x, y]
            if a == 0:
                continue
            max_rb = r if r > b else b
            green_dom = g - max_rb
            if green_dom > tol and g > 110:
                px[x, y] = (0, 0, 0, 0)
            elif green_dom > soft and g > 90:
                # Feather alpha on anti-aliased silhouette edge + despill green
                frac = 1.0 - (green_dom - soft) / max(1.0, (tol - soft))
                new_a = max(0, min(255, int(round(a * frac))))
                new_g = int(round(g - (g - max_rb) * despill))
                px[x, y] = (r, max(0, min(255, new_g)), b, new_a)
            elif green_dom > 18 and g > 100:
                # Subtle edge despill only
                new_g = int(round(g - (g - max_rb) * (despill * 0.6)))
                px[x, y] = (r, max(0, min(255, new_g)), b, a)
    return rgba


def _looks_like_greenscreen(im: Image.Image) -> bool:
    rgb = im.convert("RGBA")
    w, h = rgb.size
    corners = [rgb.getpixel((0, 0)), rgb.getpixel((w - 1, 0)), rgb.getpixel((0, h - 1)), rgb.getpixel((w - 1, h - 1))]
    green_hits = sum(1 for r, g, b, a in corners if a > 200 and (g - max(r, b)) > 60 and g > 140)
    return green_hits >= 3


def cmd_align_sd(args: argparse.Namespace) -> int:
    layout_path = Path(args.ref_layout)
    src_dir = Path(args.src)
    skin_dir = Path(args.out)

    if not layout_path.is_file():
        print(f"找不到布局文件：{layout_path}", file=sys.stderr)
        return 1
    if not src_dir.is_dir():
        print(f"找不到重绘帧目录：{src_dir}", file=sys.stderr)
        return 1

    layout = json.loads(layout_path.read_text(encoding="utf-8-sig"))
    pid = int(args.pid or layout.get("pid") or 0)
    ref_frames: dict[str, Any] = layout.get("frames") or {}

    dst_sd_dir = skin_dir / "assets" / "sd_frames"
    dst_sd_dir.mkdir(parents=True, exist_ok=True)

    ref_by_low = {k.lower(): (k, v) for k, v in ref_frames.items()}
    computed_params: dict[str, dict[str, Any]] = {}
    report_items: list[dict[str, Any]] = []

    for png in sorted(src_dir.glob("*.png")):
        match = ref_by_low.get(png.stem.lower())
        if match is None:
            report_items.append({"file": png.name, "status": "skipped_unknown_frame"})
            continue
        frame_name, rmeta = match
        tw = int(rmeta["width"])
        th = int(rmeta["height"])
        ref_occ_h = int(rmeta.get("occ_h") or 0)
        ref_cx = float(rmeta.get("cx") or (tw * 0.5))
        ref_bottom_y = float(rmeta.get("bottom_y") or th)

        with Image.open(png) as raw:
            im = raw.convert("RGBA")
            did_key = False
            if args.key_green or (args.auto_key_green and _looks_like_greenscreen(im)):
                im = _chroma_key_green(im, tolerance=float(args.green_tol))
                did_key = True

            # Tight crop cleanly with 4px breathing margin so scale math is immune to arbitrary canvas padding
            mask = im.getchannel("A").point(lambda a: 255 if a > 16 else 0)
            bbox = mask.getbbox()
            if bbox is None:
                report_items.append({"file": png.name, "frame": frame_name, "status": "skipped_empty"})
                continue
            x0, y0, x1, y1 = bbox
            margin = 4
            cropped = im.crop((max(0, x0 - margin), max(0, y0 - margin), min(im.width, x1 + margin), min(im.height, y1 + margin)))
            cropped.save(dst_sd_dir / f"{frame_name}.png", format="PNG")

            # Compute exact scale & offset_x/offset_y matching sd_frame_builder.apply_image_adjustments()
            # apply_image_adjustments fits image by fit_ratio = min(tw/iw, th/ih), then scales by `scale`,
            # then centers at (tw/2 + offset_x, th/2 + offset_y).
            iw, ih = cropped.size
            new_stats = _rgba_bbox_stats(cropped)
            new_occ_h = max(1, int(new_stats["occ_h"] or ih))
            fit_ratio = min(tw / float(max(1, iw)), th / float(max(1, ih)))

            if ref_occ_h > 0:
                desired_scale = (ref_occ_h / float(new_occ_h)) / max(1e-6, fit_ratio)
                scale = max(float(args.min_scale), min(float(args.max_scale), desired_scale))
            else:
                scale = 1.0

            final_w = iw * fit_ratio * scale
            final_h = ih * fit_ratio * scale
            # Center of new image after paste before offset is (tw/2, th/2)
            # Bottom of occupied content inside cropped is new_stats["bottom_y"] (in cropped coords)
            occ_bottom_in_scaled = float(new_stats["bottom_y"]) * fit_ratio * scale
            occ_cx_in_scaled = float(new_stats["cx"]) * fit_ratio * scale

            cur_bottom_y = (th - final_h) * 0.5 + occ_bottom_in_scaled
            cur_cx = (tw - final_w) * 0.5 + occ_cx_in_scaled

            offset_x = int(round(ref_cx - cur_cx))
            offset_y = int(round(ref_bottom_y - cur_bottom_y))

            computed_params[frame_name] = {
                "scale": round(scale, 4),
                "offset_x": offset_x,
                "offset_y": offset_y,
            }
            report_items.append(
                {
                    "frame": frame_name,
                    "status": "aligned",
                    "keyed_green": did_key,
                    "scale": round(scale, 4),
                    "offset_x": offset_x,
                    "offset_y": offset_y,
                }
            )

    if not args.no_manifest and pid > 0:
        mpath = skin_dir / "manifest.json"
        manifest = _load_or_init_manifest(mpath, pid)
        vis = manifest.setdefault("visual", {})
        vis["force_rgba32_atlas"] = True
        fp = vis.setdefault("frame_params", {})
        for k, v in computed_params.items():
            fp[k] = v
        _save_manifest(mpath, manifest)

    report_path = skin_dir / "_align_sd_report.json"
    if args.write_report:
        report_path.write_text(json.dumps(report_items, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    aligned_cnt = sum(1 for x in report_items if x["status"] == "aligned")
    print(f"[align-sd] 已自动对齐并写入 {aligned_cnt} 帧 SD 到 {dst_sd_dir.resolve()}，并同步更新 manifest.json frame_params")
    return 0


# ---------------------------------------------------------------------------
# 5. recolor-fx — 一键特效主色调改色（纯 Spec v2 源码驱动）
# ---------------------------------------------------------------------------

def _parse_hex_rgb(hex_str: str) -> tuple[float, float, float]:
    s = hex_str.strip().lstrip("#")
    if len(s) == 3:
        s = "".join(c * 2 for c in s)
    if len(s) != 6:
        raise ValueError(f"无效颜色格式（请使用 #RRGGBB）：{hex_str}")
    return (int(s[0:2], 16) / 255.0, int(s[2:4], 16) / 255.0, int(s[4:6], 16) / 255.0)


def _remap_rgba_color(
    r: float,
    g: float,
    b: float,
    a: float,
    target_hsv: tuple[float, float, float],
    secondary_hsv: tuple[float, float, float] | None,
    min_sat: float,
    preserve_hdr: bool = True,
) -> tuple[list[float], bool]:
    """Remap hue/saturation onto target theme color while preserving original brightness/HDR intensity."""
    peak = max(r, g, b, 0.0)
    if peak <= 1e-4:
        return [round(r, 4), round(g, 4), round(b, 4), round(a, 4)], False

    hdr_gain = peak if (preserve_hdr and peak > 1.0) else 1.0
    nr, ng, nb = r / hdr_gain, g / hdr_gain, b / hdr_gain
    _, s, v = colorsys.rgb_to_hsv(max(0.0, min(1.0, nr)), max(0.0, min(1.0, ng)), max(0.0, min(1.0, nb)))

    # Keep neutral white/gray/black highlights unless strongly chromatic
    if s < min_sat:
        if secondary_hsv is not None and v > 0.78:
            sh, ss, _ = secondary_hsv
            out_r, out_g, out_b = colorsys.hsv_to_rgb(sh, min(ss, 0.28), v)
            return [round(out_r * hdr_gain, 4), round(out_g * hdr_gain, 4), round(out_b * hdr_gain, 4), round(a, 4)], True
        return [round(r, 4), round(g, 4), round(b, 4), round(a, 4)], False

    th, ts, tv = target_hsv
    # Blend target saturation proportionally to source saturation so dark smoke stays moody
    new_s = max(0.0, min(1.0, ts * (0.45 + 0.55 * s)))
    new_v = max(0.0, min(1.0, v * (0.75 + 0.25 * tv)))
    out_r, out_g, out_b = colorsys.hsv_to_rgb(th, new_s, new_v)
    return [round(out_r * hdr_gain, 4), round(out_g * hdr_gain, 4), round(out_b * hdr_gain, 4), round(a, 4)], True


def _extract_unity_gradient_recolor(
    grad: dict[str, Any],
    target_hsv: tuple[float, float, float],
    secondary_hsv: tuple[float, float, float] | None,
    min_sat: float,
) -> tuple[list[list[float]], list[list[float]], bool]:
    n_c = max(1, min(8, int(grad.get("m_NumColorKeys", 2))))
    n_a = max(1, min(8, int(grad.get("m_NumAlphaKeys", 2))))
    ckeys: list[list[float]] = []
    akeys: list[list[float]] = []
    changed_any = False

    for i in range(n_c):
        kd = grad.get(f"key{i}") or {}
        t = round(float(grad.get(f"ctime{i}", 0)) / 65535.0, 4)
        nr, ch = _remap_rgba_color(
            float(kd.get("r", 1.0)),
            float(kd.get("g", 1.0)),
            float(kd.get("b", 1.0)),
            1.0,
            target_hsv,
            secondary_hsv,
            min_sat,
            preserve_hdr=False,
        )
        if ch:
            changed_any = True
        ckeys.append([t, nr[0], nr[1], nr[2]])

    for i in range(n_a):
        kd = grad.get(f"key{i}") or {}
        t = round(float(grad.get(f"atime{i}", 0)) / 65535.0, 4)
        akeys.append([t, round(float(kd.get("a", 1.0)), 4)])

    return ckeys, akeys, changed_any


def cmd_recolor_fx(args: argparse.Namespace) -> int:
    _ensure_lsm_path(args.lsm_dir)
    import UnityPy
    from limbus_skin_manager.core.environment import FALLBACK_UNITY_VERSION, find_personality_bundles, load_config
    from limbus_skin_manager.core.patchers.fx_patcher import _build_hierarchy_maps

    warnings.filterwarnings("ignore", message=".*No valid Unity version found.*")
    UnityPy.config.FALLBACK_UNITY_VERSION = FALLBACK_UNITY_VERSION

    tr, tg, tb = _parse_hex_rgb(args.color)
    target_hsv = colorsys.rgb_to_hsv(tr, tg, tb)
    secondary_hsv = None
    if args.secondary:
        sr, sg, sb = _parse_hex_rgb(args.secondary)
        secondary_hsv = colorsys.rgb_to_hsv(sr, sg, sb)
    min_sat = float(args.min_sat)

    cfg = load_config()
    bundles = find_personality_bundles(cfg, args.pid)
    target_roles = [r for r in ("sd", "main") if r in bundles and bundles[r].is_cached]
    if not target_roles:
        print(f"未找到 PID={args.pid} 的已缓存包，无法扫描特效。", file=sys.stderr)
        return 1

    # Prefer sd bundle if dual-bundle personality (matches fx_patcher default routing)
    scan_roles = ["sd"] if "sd" in target_roles else ["main"]

    node_overrides: list[dict[str, Any]] = []
    local_materials: list[dict[str, Any]] = []
    seen_paths: set[str] = set()

    for role in scan_roles:
        env = UnityPy.load(bundles[role].data_path.read_bytes())
        (_, _, _, comp_to_go, _, _, _, path_by_gp, _, _) = _build_hierarchy_maps(env)

        # 1. Scan ParticleSystems
        for obj in env.objects:
            if obj.type.name != "ParticleSystem":
                continue
            gp = comp_to_go.get(int(obj.path_id), 0)
            full_path = path_by_gp.get(gp, "")
            if not full_path or full_path in seen_paths:
                continue
            # Skip gacksung UI background FX unless explicitly requested
            if not args.include_illust_fx and "gacksung" in full_path.lower():
                continue

            pt = obj.read_typetree()
            ov: dict[str, Any] = {"path_suffix": full_path}
            touched = False

            im = pt.get("InitialModule") or {}
            sc = im.get("startColor") or {}
            state = int(sc.get("minMaxState", 0))
            if state == 0:
                mc = sc.get("maxColor") or {}
                c_new, ch = _remap_rgba_color(
                    float(mc.get("r", 1.0)), float(mc.get("g", 1.0)), float(mc.get("b", 1.0)), float(mc.get("a", 1.0)),
                    target_hsv, secondary_hsv, min_sat,
                )
                if ch:
                    ov["start_color"] = c_new
                    touched = True
            elif state == 2:
                c0 = sc.get("minColor") or {}
                c1 = sc.get("maxColor") or {}
                n0, ch0 = _remap_rgba_color(
                    float(c0.get("r", 1.0)), float(c0.get("g", 1.0)), float(c0.get("b", 1.0)), float(c0.get("a", 1.0)),
                    target_hsv, secondary_hsv, min_sat,
                )
                n1, ch1 = _remap_rgba_color(
                    float(c1.get("r", 1.0)), float(c1.get("g", 1.0)), float(c1.get("b", 1.0)), float(c1.get("a", 1.0)),
                    target_hsv, secondary_hsv, min_sat,
                )
                if ch0 or ch1:
                    ov["start_color_random"] = [n0, n1]
                    touched = True
            elif state in (1, 4):
                mg = sc.get("maxGradient")
                if isinstance(mg, dict):
                    cks, aks, ch = _extract_unity_gradient_recolor(mg, target_hsv, secondary_hsv, min_sat)
                    if ch:
                        ov["start_color_gradient"] = {"random": state == 4, "color_keys": cks, "alpha_keys": aks}
                        touched = True

            cm = pt.get("ColorModule") or {}
            if cm.get("enabled"):
                mg = (cm.get("gradient") or {}).get("maxGradient")
                if isinstance(mg, dict):
                    cks, aks, ch = _extract_unity_gradient_recolor(mg, target_hsv, secondary_hsv, min_sat)
                    if ch:
                        ov["color_module"] = {"enabled": True, "color_keys": cks, "alpha_keys": aks}
                        touched = True

            if touched:
                seen_paths.add(full_path)
                node_overrides.append(ov)

        # 2. Scan local FX Materials (skip Spine / Skeleton / Sprite / UI materials)
        if not args.particles_only:
            skip_mat_tokens = ("skeleton", "spine", "sdatlas", "sprite", "ui", "font", "illust")
            for obj in env.objects:
                if obj.type.name != "Material":
                    continue
                mt = obj.read_typetree()
                mname = str(mt.get("m_Name") or "")
                low_m = mname.lower()
                if not mname or any(tok in low_m for tok in skip_mat_tokens):
                    continue
                colors = (mt.get("m_SavedProperties") or {}).get("m_Colors") or []
                items = colors.items() if isinstance(colors, dict) else colors
                c_ovs: dict[str, list[float]] = {}
                for cname, cv in items:
                    if cname not in ("_Color", "_TintColor", "_MainColor", "_EmissionColor", "_GlowColor"):
                        continue
                    if not isinstance(cv, dict):
                        continue
                    new_c, ch = _remap_rgba_color(
                        float(cv.get("r", 1.0)), float(cv.get("g", 1.0)), float(cv.get("b", 1.0)), float(cv.get("a", 1.0)),
                        target_hsv, secondary_hsv, min_sat,
                    )
                    if ch:
                        c_ovs[cname] = new_c
                if c_ovs:
                    local_materials.append({"name": mname, "color_overrides": c_ovs})

    manifest_path = Path(args.manifest)
    manifest = _load_or_init_manifest(manifest_path, args.pid)
    fx_sec = manifest.setdefault("fx", {})
    fx_sec["node_overrides"] = node_overrides
    if local_materials:
        fx_sec["local_materials"] = local_materials
    _save_manifest(manifest_path, manifest)

    print(
        f"[recolor-fx] PID={args.pid} 主色={args.color} → 已写入 {len(node_overrides)} 条粒子改色 + "
        f"{len(local_materials)} 条本地特效材质改色至 {manifest_path.resolve()}"
    )
    return 0


# ---------------------------------------------------------------------------
# 6. gen-image — 默认 API 生图客户端（密钥严格仅读环境变量 ARK_API_KEY）
# ---------------------------------------------------------------------------

def _file_to_data_uri(path: Path) -> str:
    ext = path.suffix.lower().lstrip(".")
    mime = "image/jpeg" if ext in ("jpg", "jpeg") else ("image/webp" if ext == "webp" else "image/png")
    b64 = base64.b64encode(path.read_bytes()).decode("ascii")
    return f"data:{mime};base64,{b64}"


def cmd_gen_image(args: argparse.Namespace) -> int:
    api_key = os.environ.get(args.api_key_env, "").strip()
    if not api_key:
        print(
            f"未检测到环境变量 {args.api_key_env}。请先在终端设置：\n"
            f'  $env:{args.api_key_env}="你的API密钥"\n'
            "（如果不想申请 API，也可直接按 AI_AGENT_CREATOR_SKILL.md 使用「豆包 App 工作模式」手动生图！）",
            file=sys.stderr,
        )
        return 1

    payload: dict[str, Any] = {
        "model": args.model,
        "prompt": args.prompt,
        "size": args.size,
        "response_format": "b64_json",
        "watermark": False,
    }
    ref_images = [_file_to_data_uri(Path(p)) for p in (args.image or [])]
    if len(ref_images) == 1:
        payload["image"] = ref_images[0]
    elif len(ref_images) > 1:
        payload["image"] = ref_images

    req = urllib.request.Request(
        args.endpoint,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=180) as resp:
            body = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        err_text = exc.read().decode("utf-8", errors="replace")
        print(f"[gen-image] API HTTP {exc.code}: {err_text}", file=sys.stderr)
        return 1
    except Exception as exc:
        print(f"[gen-image] 请求失败：{exc}", file=sys.stderr)
        return 1

    items = body.get("data") or []
    if not items:
        print(f"[gen-image] API 返回为空：{body}", file=sys.stderr)
        return 1

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    first = items[0]
    if first.get("b64_json"):
        out_path.write_bytes(base64.b64decode(first["b64_json"]))
    elif first.get("url"):
        with urllib.request.urlopen(first["url"], timeout=120) as img_resp:
            out_path.write_bytes(img_resp.read())
    else:
        print(f"[gen-image] 无法识别的图片响应字段：{list(first.keys())}", file=sys.stderr)
        return 1

    print(f"[gen-image] 已保存生图结果：{out_path.resolve()} ({out_path.stat().st_size:,} bytes)")
    return 0


# ---------------------------------------------------------------------------
# CLI Entrypoint
# ---------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="spec_v2_creator_kit",
        description="Limbus Skin Spec v2 半自动创作者工具箱（一键裁立绘 / SD 参考与对齐 / 一键特效改色 / API 生图）",
    )
    p.add_argument("--lsm-dir", default="", help="可选：绿色版 LimbusSkinManager 目录路径")
    sub = p.add_subparsers(dest="cmd", required=True)

    # probe
    p_pr = sub.add_parser("probe", help="只读反查 PID / 技能 ID / 立绘与 SD 帧槽位")
    p_pr.add_argument("--pid", type=int, default=None, help="5 位官服人格 PID（如 10617）")
    p_pr.add_argument("--query", default="", help="中文人格关键词（如 黑派 / 船长）")
    p_pr.add_argument("--first", action="store_true", help="匹配多个结果时自动取第一个")
    p_pr.add_argument("--out", default="", help="可选：将探测 JSON 保存到指定路径")

    # cut-illust
    p_ci = sub.add_parser("cut-illust", help="1 张高清插画一键裁出立绘四件套（支持三破静态化）")
    p_ci.add_argument("--pid", type=int, required=True, help="5 位官服人格 PID")
    p_ci.add_argument("--src", required=True, help="一破源图 PNG/JPG/WebP 路径")
    p_ci.add_argument("--out", required=True, help="目标 Spec v2 皮肤目录")
    p_ci.add_argument("--u3-src", default="", help="可选：三破静态化专用源图（省略且开启 --with-u3-static 时复用 --src）")
    p_ci.add_argument("--with-u3-static", action="store_true", help="同步生成三破静态四件套并自动开启 gacksung_static_override")
    p_ci.add_argument("--focus-x", type=float, default=0.5, help="裁切焦点 X (0~1，默认 0.5)")
    p_ci.add_argument("--focus-y", type=float, default=0.32, help="裁切焦点 Y (0~1，默认 0.32 照顾人物上半身)")
    p_ci.add_argument("--profile-focus-y", type=float, default=0.22, help="方形头像焦点 Y (0~1，默认 0.22 聚焦脸部)")
    p_ci.add_argument("--display-name", default="", help="可选：写入 manifest.json 的皮肤名称")
    p_ci.add_argument("--author", default="", help="可选：写入 manifest.json 的作者署名")
    p_ci.add_argument("--overwrite-preview", action="store_true", help="覆盖已有 preview.png")
    p_ci.add_argument("--no-manifest", action="store_true", help="仅裁图，不创建/更新 manifest.json")

    # export-sd-ref
    p_es = sub.add_parser("export-sd-ref", help="只读导出原版 SD 帧参考底板 + 绿幕垫底图 + sd_layout.json")
    p_es.add_argument("--pid", type=int, required=True, help="5 位官服人格 PID")
    p_es.add_argument("--out", required=True, help="参考底板输出目录（请放在皮肤包目录之外）")
    p_es.add_argument("--pad", type=int, default=64, help="绿幕四周留白像素（默认 64）")
    p_es.add_argument("--no-green", action="store_true", help="仅导出透明参考与 sd_layout.json，不生成绿幕图")

    # align-sd
    p_as = sub.add_parser("align-sd", help="自动抠绿幕（可选）+ 按原版身高与脚底自动计算 frame_params")
    p_as.add_argument("--ref-layout", required=True, help="export-sd-ref 生成的 sd_layout.json 路径")
    p_as.add_argument("--src", required=True, help="创作者画好/生图完成的 SD 帧 PNG 文件夹")
    p_as.add_argument("--out", required=True, help="目标 Spec v2 皮肤目录")
    p_as.add_argument("--pid", type=int, default=0, help="可选：覆盖 PID")
    p_as.add_argument("--key-green", action="store_true", help="强制对全部输入图执行 #00FF00 绿幕抠图与去绿边")
    p_as.add_argument("--auto-key-green", action="store_true", default=True, help="自动检测四角为绿幕时抠图（默认开启）")
    p_as.add_argument("--green-tol", type=float, default=42.0, help="绿幕色键容差（默认 42）")
    p_as.add_argument("--min-scale", type=float, default=0.55, help="自动缩放下限（默认 0.55）")
    p_as.add_argument("--max-scale", type=float, default=1.65, help="自动缩放上限（默认 1.65）")
    p_as.add_argument("--write-report", action="store_true", help="额外写出 _align_sd_report.json")
    p_as.add_argument("--no-manifest", action="store_true", help="不写回 manifest.json")

    # recolor-fx
    p_fx = sub.add_parser("recolor-fx", help="只读扫描粒子与本地特效材质，一键生成 Spec v2 源码驱动改色配方")
    p_fx.add_argument("--pid", type=int, required=True, help="5 位官服人格 PID")
    p_fx.add_argument("--color", required=True, help="目标主色调 HEX（例如 #E11D48 绯红 / #38BDF8 冰蓝）")
    p_fx.add_argument("--secondary", default="", help="可选：高光辅色 HEX（例如 #FFF1F2）")
    p_fx.add_argument("--manifest", required=True, help="要写入 fx 配方的 manifest.json 路径")
    p_fx.add_argument("--min-sat", type=float, default=0.12, help="最低饱和度阈值，保护纯白/纯黑烟雾质感（默认 0.12）")
    p_fx.add_argument("--particles-only", action="store_true", help="仅改粒子颜色，不改本地特效材质")
    p_fx.add_argument("--include-illust-fx", action="store_true", help="连同三破立绘背景粒子一起改色")

    # gen-image
    p_gi = sub.add_parser("gen-image", help="调用图像编辑 API 生成单张素材（默认火山方舟 Seedream，密钥仅读环境变量）")
    p_gi.add_argument("--prompt", required=True, help="生图提示词")
    p_gi.add_argument("--out", required=True, help="输出 PNG 路径")
    p_gi.add_argument("--image", action="append", help="参考图路径（可多次传入，例如图1姿势底板 + 图2角色外观）")
    p_gi.add_argument("--model", default="doubao-seedream-4-5-251128", help="模型名或推理接入点 ID（如 Seedream 5.0/4.5）")
    p_gi.add_argument("--size", default="2K", help="输出尺寸（如 2K / 1920x1080）")
    p_gi.add_argument(
        "--endpoint",
        default="https://ark.cn-beijing.volces.com/api/v3/images/generations",
        help="兼容 OpenAI/火山方舟格式的生图 API Endpoint",
    )
    p_gi.add_argument("--api-key-env", default="ARK_API_KEY", help="存放密钥的环境变量名（默认 ARK_API_KEY）")
    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    dispatch = {
        "probe": cmd_probe,
        "cut-illust": cmd_cut_illust,
        "export-sd-ref": cmd_export_sd_ref,
        "align-sd": cmd_align_sd,
        "recolor-fx": cmd_recolor_fx,
        "gen-image": cmd_gen_image,
    }
    return dispatch[args.cmd](args)


if __name__ == "__main__":
    raise SystemExit(main())
