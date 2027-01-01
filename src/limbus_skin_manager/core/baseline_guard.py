from __future__ import annotations

import re
import struct
from pathlib import Path
from typing import Any

from .environment import FALLBACK_UNITY_VERSION
from .models import BaselineCheckResult, BaselineVerdict


class CleanBaselineGuard:
    """
    Validates that a live Steam AssetBundle (__data) or FMOD voice bank is an
    unmodified official vanilla baseline before allowing it to be recorded as .clean.

    Calibrated against real Steam official baseline measurements:
    - Vanilla SpriteAtlas textures (132/132): 0 RGBA32 (format=4), 0 >= 4096px;
      all are DXT5 (12) or DXT5Crunched (29).
    - Standalone Texture2D legitimately contains RGBA32 (e.g. portraits/Spine) -> never flag those.
    - Vanilla Sprite.m_IsPolygon is uniformly False -> never use m_IsPolygon alone.
      Instead, patched SD sprites have 4-vertex quads with settingsRaw in (64, 65) and
      loose rect (settingsRaw & 64 != 0 on Tight Mesh vs vertexCount == 4).
    """

    RGBA32_TEXTURE_FORMAT = 4
    VANILLA_ATLAS_COMPRESSED_FORMATS = {12, 29, 48, 49, 50, 51, 52, 53}  # DXT5, DXT5Crunched, ASTC_*
    SUSPECT_ATLAS_DIM_THRESHOLD = 4096
    SUSPECT_QUAD_VERTEX_RATIO = 0.90
    MIN_SPRITES_FOR_QUAD_HEURISTIC = 12
    PORTRAIT_CG_NAME_RE = re.compile(r"^\d{5}_(normal|gacksung)$", re.IGNORECASE)
    MIN_PORTRAIT_CG_DIM = 1024

    def __init__(self, known_patched_hashes: set[str] | None = None) -> None:
        self.known_patched_hashes = set(known_patched_hashes or set())

    def check_bundle(self, data_path: Path, current_sha256: str) -> BaselineCheckResult:
        """Inspect a candidate __data bundle before capturing a .clean backup."""
        if not data_path.is_file():
            return BaselineCheckResult(
                verdict=BaselineVerdict.CORRUPTED,
                reasons=[f"缓存文件不存在：{data_path}"],
            )

        if current_sha256 in self.known_patched_hashes:
            return BaselineCheckResult(
                verdict=BaselineVerdict.SUSPECT_DIRTY,
                reasons=["该 __data 的哈希命中历史已修改产物记录，属于未还原的脏缓存。"],
                metrics={"sha256_match_known_patched": True},
            )

        try:
            import warnings
            import UnityPy

            warnings.filterwarnings("ignore", message=".*No valid Unity version found.*")
            UnityPy.config.FALLBACK_UNITY_VERSION = FALLBACK_UNITY_VERSION
            env = UnityPy.load(data_path.read_bytes())
        except Exception as exc:
            return BaselineCheckResult(
                verdict=BaselineVerdict.CORRUPTED,
                reasons=[f"AssetBundle 解析失败，文件可能已损坏：{exc}"],
            )

        obj_by_pid: dict[int, Any] = {int(o.path_id): o for o in env.objects}
        reasons: list[str] = []

        # 1. Explicit custom markers
        custom_markers: list[str] = []
        for obj in env.objects:
            if obj.type.name == "AssetBundle":
                ab = obj.read_typetree()
                for cname, _ in ab.get("m_Container") or []:
                    if "!custom_" in str(cname).lower():
                        custom_markers.append(str(cname))
                        break
        if custom_markers:
            reasons.append(f"检测到自定义注入标记 ({custom_markers[0]})")

        # 2. SpriteAtlas texture dimension & format distribution
        atlas_tex_pids: set[int] = set()
        atlas_sprite_pids: set[int] = set()
        for obj in env.objects:
            if obj.type.name != "SpriteAtlas":
                continue
            sa = obj.read_typetree()
            for sp_ref in sa.get("m_PackedSprites") or []:
                sp_pid = int(sp_ref.get("m_PathID", 0))
                if sp_pid:
                    atlas_sprite_pids.add(sp_pid)
            for pair in sa.get("m_RenderDataMap") or []:
                rv = pair["second"] if isinstance(pair, dict) else pair[1]
                tpid = int((rv.get("texture") or {}).get("m_PathID", 0))
                if tpid:
                    atlas_tex_pids.add(tpid)

        rgba32_atlases = 0
        compressed_atlases = 0
        oversized_atlases = 0
        max_atlas_dim = 0
        for tid in atlas_tex_pids:
            tobj = obj_by_pid.get(tid)
            if tobj is None or tobj.type.name != "Texture2D":
                continue
            tex = tobj.read()
            w, h = int(tex.m_Width), int(tex.m_Height)
            fmt = int(tex.m_TextureFormat)
            max_atlas_dim = max(max_atlas_dim, w, h)
            if fmt == self.RGBA32_TEXTURE_FORMAT:
                rgba32_atlases += 1
            elif fmt in self.VANILLA_ATLAS_COMPRESSED_FORMATS:
                compressed_atlases += 1
            if w >= self.SUSPECT_ATLAS_DIM_THRESHOLD or h >= self.SUSPECT_ATLAS_DIM_THRESHOLD:
                oversized_atlases += 1

        # 3. Packed Sprite vertex count heuristic (patched sprites are rewritten to 4-vertex quads)
        quad4_sprites = 0
        checked_sprites = 0
        for sp_pid in atlas_sprite_pids:
            sobj = obj_by_pid.get(sp_pid)
            if sobj is None or sobj.type.name != "Sprite":
                continue
            sp_tree = sobj.read_typetree()
            checked_sprites += 1
            vcount = int(((sp_tree.get("m_RD") or {}).get("m_VertexData") or {}).get("m_VertexCount", 0))
            if vcount == 4:
                quad4_sprites += 1

        quad4_ratio = (quad4_sprites / checked_sprites) if checked_sprites > 0 else 0.0

        # 4. Standalone Texture2D / TextAsset binary & TypeTree integrity check
        # + High-precision portrait CG RGBA32 check (calibrated across 153/153 vanilla main bundles:
        #   0 vanilla 1920x1080 *_normal/*_gacksung textures use uncompressed RGBA32).
        rgba32_portraits: list[str] = []
        for obj in env.objects:
            if obj.type.name not in ("Texture2D", "TextAsset"):
                continue
            try:
                parsed = obj.read()
            except Exception as exc:
                return BaselineCheckResult(
                    verdict=BaselineVerdict.CORRUPTED,
                    reasons=[f"检测到损坏的 {obj.type.name} 对象 (path_id={obj.path_id})：{exc}"],
                    metrics={"corrupted_object_type": obj.type.name, "corrupted_path_id": int(obj.path_id)},
                )
            if obj.type.name == "Texture2D":
                tname = str(getattr(parsed, "m_Name", "") or "")
                if self.PORTRAIT_CG_NAME_RE.match(tname):
                    tw = int(getattr(parsed, "m_Width", 0))
                    th = int(getattr(parsed, "m_Height", 0))
                    tfmt = int(getattr(parsed, "m_TextureFormat", 0))
                    if (
                        tfmt == self.RGBA32_TEXTURE_FORMAT
                        and max(tw, th) >= self.MIN_PORTRAIT_CG_DIM
                    ):
                        rgba32_portraits.append(f"{tname}({tw}x{th})")

        # High-confidence dirty rules calibrated so vanilla bundles never false-trigger
        if oversized_atlases > 0:
            reasons.append(
                f"SpriteAtlas 纹理尺寸已扩容至 {max_atlas_dim}px（官服原版图集实测上限 < 4096px），疑似脏缓存"
            )
        elif rgba32_atlases > 0 and compressed_atlases == 0:
            reasons.append(
                f"所有 SpriteAtlas 均为未压缩 RGBA32 ({rgba32_atlases} 张，无原版 DXT5/Crunched 图集)"
            )
        elif rgba32_atlases > 0 and checked_sprites >= self.MIN_SPRITES_FOR_QUAD_HEURISTIC and quad4_ratio >= self.SUSPECT_QUAD_VERTEX_RATIO:
            reasons.append(
                f"SpriteAtlas 含 RGBA32 纹理且 {quad4_sprites}/{checked_sprites} 个打包 Sprite 已被改写为 4 顶点 Quad"
            )
        elif rgba32_portraits:
            reasons.append(
                f"检测到大立绘纹理 {', '.join(rgba32_portraits[:3])} 为未压缩 RGBA32（官服原版大立绘均为压缩格式），疑似曾被旧版管理器或其他工具改写过的脏缓存"
            )

        metrics = {
            "atlas_count": len(atlas_tex_pids),
            "max_atlas_dim": max_atlas_dim,
            "rgba32_atlases": rgba32_atlases,
            "compressed_atlases": compressed_atlases,
            "oversized_atlases": oversized_atlases,
            "checked_sprites": checked_sprites,
            "quad4_sprites": quad4_sprites,
            "quad4_ratio": round(quad4_ratio, 3),
            "rgba32_portraits": rgba32_portraits,
        }

        if reasons:
            return BaselineCheckResult(
                verdict=BaselineVerdict.SUSPECT_DIRTY,
                reasons=reasons,
                metrics=metrics,
            )
        return BaselineCheckResult(verdict=BaselineVerdict.CLEAN, metrics=metrics)

    def inspect_shared_bundle(self, data_path: Path, current_sha256: str) -> BaselineCheckResult:
        """
        Validate a shared/FX UnityFS bundle (without SD SpriteAtlas heuristics)
        to avoid false positives on shared effect bundles.
        """
        if not data_path.is_file():
            return BaselineCheckResult(
                verdict=BaselineVerdict.CORRUPTED,
                reasons=[f"缓存文件不存在：{data_path}"],
            )
        if current_sha256 in self.known_patched_hashes:
            return BaselineCheckResult(
                verdict=BaselineVerdict.SUSPECT_DIRTY,
                reasons=["该共享包哈希命中历史已修改产物记录，属于未还原的脏缓存。"],
                metrics={"sha256_match_known_patched": True},
            )
        try:
            import warnings
            import UnityPy

            warnings.filterwarnings("ignore", message=".*No valid Unity version found.*")
            UnityPy.config.FALLBACK_UNITY_VERSION = FALLBACK_UNITY_VERSION
            env = UnityPy.load(data_path.read_bytes())
        except Exception as exc:
            return BaselineCheckResult(
                verdict=BaselineVerdict.CORRUPTED,
                reasons=[f"共享包 AssetBundle 解析失败：{exc}"],
            )

        has_ab = False
        for obj in env.objects:
            if obj.type.name == "AssetBundle":
                has_ab = True
                ab = obj.read_typetree()
                for cname, _ in ab.get("m_Container") or []:
                    if "!custom_" in str(cname).lower():
                        return BaselineCheckResult(
                            verdict=BaselineVerdict.SUSPECT_DIRTY,
                            reasons=[f"检测到自定义注入标记 ({cname})"],
                        )
        if not env.objects:
            return BaselineCheckResult(
                verdict=BaselineVerdict.CORRUPTED,
                reasons=["共享包内未检测到任何有效 Unity 对象，文件可能已损坏。"],
            )
        return BaselineCheckResult(
            verdict=BaselineVerdict.CLEAN,
            metrics={"object_count": len(env.objects), "has_asset_bundle": has_ab},
        )

    def check_voice_bank_pair(self, meta_path: Path, assets_path: Path) -> BaselineCheckResult:
        """
        Inspect a candidate official (.bank, .assets.bank) pair before clean backup.
        Calibrated against all 37 official PC Steam Voice_*.assets.bank files:
        RIFF/FEV + FMT + LIST + 1..N SND chunks (target FADPCM chunk mode == 16,
        including multi-SND banks such as Voice_Default_S5_3 where FADPCM is SND #1).
        """
        if not meta_path.is_file() or not assets_path.is_file():
            return BaselineCheckResult(
                verdict=BaselineVerdict.CORRUPTED,
                reasons=[f"缺少语音 Bank 文件：{meta_path.name} / {assets_path.name}"],
            )

        adata = assets_path.read_bytes()
        mdata = meta_path.read_bytes()

        if self.known_patched_hashes:
            import hashlib

            a_sha = hashlib.sha256(adata).hexdigest()
            m_sha = hashlib.sha256(mdata).hexdigest()
            if a_sha in self.known_patched_hashes or m_sha in self.known_patched_hashes:
                return BaselineCheckResult(
                    verdict=BaselineVerdict.SUSPECT_DIRTY,
                    reasons=[
                        f"{assets_path.name} 命中历史已修改语音库哈希黑名单，拒绝作为原版备份。"
                    ],
                    metrics={"assets_sha256": a_sha, "meta_sha256": m_sha},
                )

        if adata[:4] != b"RIFF" or adata[8:12] != b"FEV " or mdata[:4] != b"RIFF" or mdata[8:12] != b"FEV ":
            return BaselineCheckResult(
                verdict=BaselineVerdict.CORRUPTED,
                reasons=[f"FMOD Bank 头格式异常（非 RIFF/FEV）：{assets_path.name}"],
            )

        pos = 12
        snd_positions: list[int] = []
        while pos + 8 <= len(adata):
            cid = adata[pos : pos + 4]
            sz = struct.unpack_from("<I", adata, pos + 4)[0]
            if cid == b"SND ":
                snd_positions.append(pos)
            pos += 8 + sz + (sz % 2)
        if not snd_positions:
            return BaselineCheckResult(
                verdict=BaselineVerdict.CORRUPTED,
                reasons=[f"缺少 SND 数据块：{assets_path.name}"],
            )

        snd_infos: list[tuple[int, int, int, int, int, int, int]] = []
        for idx, spos in enumerate(snd_positions):
            foff = adata.find(b"FSB5", spos + 8, spos + 72)
            if foff == -1 or foff + 28 > len(adata):
                continue
            _ver, nsamp, sh_sz, nt_sz, _ds, cmode = struct.unpack_from("<6I", adata, foff + 4)
            snd_infos.append((idx, spos, foff, cmode, nsamp, sh_sz, nt_sz))

        if not snd_infos:
            return BaselineCheckResult(
                verdict=BaselineVerdict.CORRUPTED,
                reasons=[f"缺少 FSB5 头：{assets_path.name}"],
            )

        fadpcm_cands = [item for item in snd_infos if item[3] == 16]
        if not fadpcm_cands:
            modes_seen = [item[3] for item in snd_infos]
            return BaselineCheckResult(
                verdict=BaselineVerdict.SUSPECT_DIRTY,
                reasons=[
                    f"{assets_path.name} 音频编码 mode={modes_seen}（不含官服原版 16/FADPCM 语音块），"
                    "疑似已被第三方语音包/中配工具改写为 Vorbis。"
                ],
                metrics={"modes": modes_seen, "snd_chunks": len(snd_positions)},
            )

        # Pick the primary FADPCM SND chunk (largest sample count, matching voice_patcher._find_fadpcm_snd_chunk)
        target_snd_idx, target_snd_pos, fsb_off, mode, num_samples, sh_size, nt_size = max(
            fadpcm_cands, key=lambda x: x[4]
        )

        # Verify SNDH table offset consistency against the matched SND chunk
        sndh_pos = adata.find(b"SNDH", 0, snd_positions[0])
        if sndh_pos != -1:
            sndh_size = struct.unpack_from("<I", adata, sndh_pos + 4)[0]
            sndh_vals = struct.unpack_from(f"<{sndh_size // 4}I", adata, sndh_pos + 8)
            entry_idx = 1 + target_snd_idx * 2
            if len(sndh_vals) > entry_idx and sndh_vals[entry_idx] != fsb_off:
                return BaselineCheckResult(
                    verdict=BaselineVerdict.SUSPECT_DIRTY,
                    reasons=[f"{assets_path.name} SNDH 偏移与目标 SND #{target_snd_idx} FSB5 实际位置不一致，疑似损坏或非标准修改。"],
                    metrics={"sndh_fsb": sndh_vals[entry_idx], "actual_fsb": fsb_off, "target_snd_idx": target_snd_idx},
                )

        # Structural telemetry only: official Steam 28000Hz FADPCM samples also carry
        # freq_idx==0 + chunk type 2 (frequency=28000) + chunk type 13 (FADPCM), so this
        # metric must NOT be treated as a dirty signal by itself (dirty detection relies on
        # known_patched_hashes, mode==16 check, and SNDH offset integrity above).
        sp = fsb_off + 60
        custom_chunk_hits = 0
        for _ in range(num_samples):
            if sp + 8 > fsb_off + 60 + sh_size:
                break
            raw = struct.unpack_from("<Q", adata, sp)[0]
            sp += 8
            has_next = raw & 1
            freq_idx = (raw >> 1) & 0xF
            has_ct2 = False
            has_ct13 = False
            while has_next:
                ch = struct.unpack_from("<I", adata, sp)[0]
                sp += 4
                has_next = ch & 1
                csz = (ch >> 1) & 0xFFFFFF
                ct = (ch >> 25) & 0x7F
                if ct == 2:
                    has_ct2 = True
                elif ct == 13:
                    has_ct13 = True
                sp += csz
            if freq_idx == 0 and has_ct2 and has_ct13:
                custom_chunk_hits += 1

        metrics = {
            "mode": mode,
            "target_snd_idx": target_snd_idx,
            "snd_chunks": len(snd_positions),
            "num_samples": num_samples,
            "nt_size": nt_size,
            "custom_chunk_hits": custom_chunk_hits,
        }
        return BaselineCheckResult(verdict=BaselineVerdict.CLEAN, metrics=metrics)
