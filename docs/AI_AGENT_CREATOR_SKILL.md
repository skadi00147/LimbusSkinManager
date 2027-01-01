# Limbus Skin Spec v2 — 通用 AI Agent 皮肤制作 Skill

> **适用工具**：Gemini / Claude Code / Cursor / Codex / Antigravity 及任何支持读文件与执行终端命令的 AI Agent  
> **规范来源**：Limbus Skin Spec v2 by **`skadi00147`** ([`LimbusSkinManager`](https://github.com/skadi00147/LimbusSkinManager))  
> **定位**：创作者与画师的「工程外骨骼」——创作者专注于美术素材、文案创意与角色设定，AI Agent 负责所有繁琐的官服槽位查询、尺寸校验、Spec v2 目录编排、JSON 语法校准与无损验收打包。

---

## 如何使用本 Skill

* **方式 A（推荐 · 本地 AI Agent 全自动，免装 Python）**：将本文件复制为工作区规则（如 `SKILL.md` / `.cursorrules`）或直接发给 Antigravity / Cursor / Claude Code / Codex / Trae，然后发一句人话即可开工：
  > 「请按照 Limbus Spec v2 制作 Skill，帮我把 `D:\我的素材` 里的图做成【黑派 3F 鸿璐】（或目标人格名称）的 Steam 官服无损皮肤包；我的绿色版 LimbusSkinManager 解压在 `D:\LimbusSkinManager-v2.6.4`，请直接用它自带的 `runtime\python.exe` 查槽位、打包 `.zip` 并完成沙盒验货。」
* **方式 B（网页版 AI 半自动）**：如果使用网页版 ChatGPT / Gemini / DeepSeek（无法读取本地文件），可将本文件与 [`SPEC_V2_GUIDE.md`](SPEC_V2_GUIDE.md) 一起发给 AI，让它为你生成合规的 `manifest.json` 和独占文案 JSON，再手动与图片打包为 `.zip`。

> **零环境配置提示**：只要创作者电脑上解压了绿色便携版 `LimbusSkinManager-vX.Y.Z.zip`，其目录内已自带完整的 `runtime\python.exe`（预装 Python 3.13、`UnityPy`、`Pillow`、`lz4` 等全部依赖）与 `src\limbus_skin_manager`，**创作者完全无需自己安装 Python 或 pip 依赖**！

---

## AI Agent 执行规范（System Instructions）

当你协助创作者制作《边狱公司》（Limbus Company）PC Steam 官服无损皮肤包时，必须严格遵守以下红线、工作流与输出标准：

### 一、铁律与合规红线

1. **绝不分发官方原始资产**：
   * 仅允许**只读**扫描创作者本机合法安装的 Steam 游戏缓存与汉化 JSON，用来查询目标人格的 5 位 PID、技能 ID、`Texture2D` 名称、`Sprite` 名称、分辨率与枢轴（`m_Pivot`）。
   * **严禁**将提取出来的官方原版贴图、音频、`.bundle`、`.bank` 或整份语言文件打包进最终 `.zip` 中。最终皮肤包内只能包含创作者自制/合法授权的新素材及增量 JSON。
2. **严格遵守 Spec v2 纯资产规范**：
   * 皮肤包内禁止放入 `.bundle`、`__data`、`*.bank`、`*.dll`、`BepInEx/`、`*.cmd`、`*.bat`、`*.exe`。
   * 必须生成合法 UTF-8（无注释、严格 JSON 语法）的 `manifest.json`（`schema_version: 2`，`target.kind: "personality"`）。
   * 最小侵入本地化：人格独占文案放 `locale/exclusive/`，共享 Buff/阵营词条放 `locale/shared_optional/`；禁止写入 `characterList` / `UnitKeyword`。
3. **禁止污染玩家 Steam 游戏目录与正式管理器目录**：
   * 在整个制作与验证阶段，**严禁直接修改创作者的 Steam 游戏目录、原版缓存以及正式管理器的 `.state/` 备份**。
   * 验证构建必须指定独立的临时 `--workspace <临时沙盒目录>` 并使用只读/沙盒命令：`inspect`、`plan`、`apply --build-only`。
4. **规范署名与出处保留**：
   * 为皮肤包生成 `README.md` 或构建兼容工具时，应注明该皮肤包遵循由 `skadi00147` 设计的 **Limbus Skin Spec v2** 规范，推荐玩家使用 [`LimbusSkinManager`](https://github.com/skadi00147/LimbusSkinManager) 导入安装；若复用 `LimbusSkinManager` 源码，必须遵守 `PolyForm-Noncommercial-1.0.0` 并保留 `Required Notice`。

---

### 二、标准五步工作流（SOP）

#### 第 1 步：确认需求、运行时与分层目标
先向创作者确认 4 项基本信息（若创作者已给出则跳过，不啰嗦）：
1. **目标人格**（创作者直接说中文人格名即可，例如“黑派 3F 鸿璐”“船长以实玛利”，不必背 5 位 PID；若有 5 位 PID 更佳）与皮肤名称、作者署名；
2. **本次替换层级**：
   * L1：立绘（一破 / 三破）+ 技能名 / 独占文案
   * L2：自定义语音（WAV）+ 三破静态立绘（`gacksung_static_override`）
   * L3：战斗 SD 序列帧（`sd_frames`）+ 呼吸 Spine + 连携搭档镜像
   * L4：源码驱动特效（`fx`）
3. **创作者现有素材所在路径**；
4. **本地 `LimbusSkinManager` 目录路径**：
   * 若是绿色便携版（目录下有 `runtime\python.exe` 与 `src\limbus_skin_manager`），后续所有 Python 探测和验收命令**一律直接调用 `<管理器目录>\runtime\python.exe`**，不依赖系统 Python。

#### 第 2 步：只读反查 PID / 技能 ID 并探测目标槽位（彻底告别盲猜文件名）
当创作者只给出中文人格名，或不清楚立绘贴图名、技能 ID、SD 帧名与目标分辨率时，**严禁猜测命名**！用绿色版自带的 `<管理器目录>\runtime\python.exe`（或已安装环境的 `python`）运行下方**全只读探测脚本**，一次查清 PID、技能 ID、立绘槽位与 SD 帧名：

```python
# 只读反查 5 位 PID / 技能 ID，并探测立绘 Texture2D 与 SD 帧槽位（零写入游戏目录）
import json
import sys
import warnings
from pathlib import Path

# 1. 指向创作者本机的 LimbusSkinManager 目录（绿色便携版或源码仓库根目录）
LSM_DIR = Path(r"REPLACE_WITH_LIMBUS_SKIN_MANAGER_DIR")
if (LSM_DIR / "src").is_dir():
    sys.path.insert(0, str(LSM_DIR / "src"))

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

# 2. 填 5 位数字 PID（如 10617），或留 None 用中文关键词（如 "黑派" / "鸿璐"）自动反查
TARGET_PID: int | None = None
SEARCH_KEYWORD = "黑派"

cfg = load_config()
lang_root = cfg.game_data_dir / "Lang"
all_bundles = find_all_personality_bundles(cfg)

if TARGET_PID is None:
    hits = []
    for pf in sorted(lang_root.rglob("Personalities.json"))[:1] if lang_root.is_dir() else []:
        data = json.loads(pf.read_text(encoding="utf-8-sig"))
        for item in data.get("dataList", []):
            pid = int(item.get("id", 0))
            label = f"{item.get('name', '')} | {str(item.get('title', '')).replace(chr(10), ' ')}"
            if SEARCH_KEYWORD.lower() in label.lower():
                cached = pid in all_bundles and "main" in all_bundles[pid] and all_bundles[pid]["main"].is_cached
                hits.append({"pid": pid, "label": label, "cached": cached})
    print("=== Matched Personalities ===")
    print(json.dumps(hits, ensure_ascii=False, indent=2))
    if not hits:
        raise SystemExit("未匹配到人格，请更换关键词或直接指定 TARGET_PID")
    TARGET_PID = hits[0]["pid"]

bundles = find_personality_bundles(cfg, TARGET_PID)
illusts = []
sd_frames = {}
for role, rec in bundles.items():
    if not rec.is_cached or role not in ("main", "sd", "external_sd"):
        continue
    env = UnityPy.load(rec.data_path.read_bytes())
    obj_by_pid = {int(o.path_id): o for o in env.objects}
    for obj in env.objects:
        if obj.type.name == "Texture2D":
            tex = obj.read()
            tname = str(tex.m_Name)
            if str(TARGET_PID) in tname and not tname.startswith("sactx-"):
                illusts.append({"role": role, "name": tname, "w": int(tex.m_Width), "h": int(tex.m_Height)})
    meta = _collect_sd_meta_in_memory(env, obj_by_pid, str(TARGET_PID), role)
    for k, v in meta.items():
        sd_frames.setdefault(k, {
            "role": role,
            "w": v["width"],
            "h": v["height"],
            "pivot_x": v["pivot_x"],
            "pivot_y": v["pivot_y"],
            "source_type": v["source_type"],
        })

skills = []
if lang_root.is_dir():
    for sf in sorted(lang_root.rglob("Skills_personality-*.json")):
        try:
            d = json.loads(sf.read_text(encoding="utf-8-sig"))
        except Exception:
            continue
        for item in d.get("dataList", []):
            sid = str(item.get("id", ""))
            if sid.startswith(str(TARGET_PID)):
                lvl0 = (item.get("levelList") or [{}])[0]
                skills.append({"id": sid, "name": lvl0.get("name", "")})
        if skills:
            break

print(f"=== Target PID: {TARGET_PID} | Illust & Icon Texture2D Slots ({len(illusts)}) ===")
print(json.dumps(illusts, ensure_ascii=False, indent=2))
print(f"=== Skills ({len(skills)}) ===")
print(json.dumps(skills, ensure_ascii=False, indent=2))
print(f"=== SD Frame Slots ({len(sd_frames)} total) ===")
print(json.dumps(sd_frames, ensure_ascii=False, indent=2))
```

> **提示**：
> * 若匹配出多个候选人格，先让创作者确认具体 5 位 PID 后再继续；
> * 若 `bundles` 为空或 `is_cached=False`，说明创作者尚未在 Steam 客户端内查看/下载过该人格资源，请提示他先启动游戏看一眼该人格图鉴让缓存落盘，再重新探测。

#### 第 3 步：素材体检与规范整理
将创作者准备好的素材复制到新建的输出工作目录（不破坏原稿），并逐项体检：
1. **立绘（`assets/illust/`）**：
   * 必须是 RGBA/RGB PNG，文件名精确匹配目标 `Texture2D.m_Name`；
   * 若宽高比与原图偏差较大，提醒创作者或在 `visual.illust_params.<tex_name>` 中设置 `scale`、`offset_x`、`offset_y`。
2. **三破静态立绘（可选）**：
   * 若创作者只想用静态插画替换三破动态立绘，将图放入 `assets/illust/<PID>_gacksung.png`，并在 `visual.gacksung_static_override` 中配置 `"enabled": true` 与 `"image": "assets/illust/<PID>_gacksung.png"`。
3. **战斗 SD 序列帧（`assets/sd_frames/`）**：
   * 必须是透明背景 RGBA PNG，无白边/杂底；
   * 若开启高清防压缩失真，建议设 `"force_rgba32_atlas": true`；
   * 如遇原版个别帧枢轴异常导致战中脚底悬空或下陷，在 `visual.frame_params.<frame_name>` 中补 `pivot_x` / `pivot_y`，并在 `compat.min_manager_version` 中标明 `"2.6.3"`。
4. **Spine 骨骼（`assets/spine/`）**：
   * 确保 `.png`、`.atlas`、`.json` 三件套齐全且贴图引用名与 `.atlas` 首行一致；
   * 若与包内同名骨骼冲突，配置 `visual.spine_targets`。
5. **本地化文案（`locale/`）**：
   * 校验所有 JSON 语法合法（无尾逗号、UTF-8 编码）；
   * 独占表放 `locale/exclusive/<personalityList|skillList|passiveList|battleSpeechBubbleText|illustGetConditionText|personalityVoiceDlg>/`；
   * 共享 Buff/词条放 `locale/shared_optional/<bufList|keywordList>/`；
   * 快捷技能改名直接写进 `manifest.json` 的 `locale.skill_names`。
6. **语音（`voice/`）**：
   * 校验全部为 16-bit PCM WAV（非 MP3/OGG 改后缀）；建议提前用 `ffmpeg` 或 Python 转为 `28000 Hz` 或 `44100 Hz` 单声道 PCM16。

#### 第 4 步：生成 `manifest.json`（及可选 `pack.json`）并打包 `.zip`
* 单皮肤包使用紧凑结构（根目录直接 `manifest.json`），不生成空目录；多皮肤系列包使用 `pack.json` + `skins/<skin_id>/manifest.json`。
* 若只替换一破立绘，设置 `"illust_tier": "u1_only"`；若同时替换一破与三破（或开启三破静态化），设置 `"illust_tier": "u1_and_u3"`；若无立绘则设为 `"none"`。
* 打包 `.zip` 时使用标准 UTF-8 相对路径，**禁止包含 `.DS_Store`、`Thumbs.db`、`__pycache__` 或临时备份文件**。

#### 第 5 步：自动化安检与沙盒验证（交付前必做）
交付 `.zip` 给创作者之前，必须按顺序通过以下检查（**使用独立临时沙盒 `--workspace`，零写入游戏目录与正式管理器 `.state/`**）：
1. **结构与 JSON 自检**：递归解析包内所有 `.json` 确认 0 语法错误；扫描 `.zip` 成员确认 0 违规后缀（`.dll` / `.bundle` / `.cmd` / `.bat` / `.exe` / `..` 路径穿越）。
2. **管理器分类安检**：
   ```powershell
   # 绿色便携版（免装 Python，在 LimbusSkinManager 目录内运行）
   .\runtime\python.exe -m limbus_skin_manager.cli.main inspect .\<YourSkinPack>.zip

   # 若已通过 pip install -e . 安装，可直接用：
   limbus-skin-manager inspect .\<YourSkinPack>.zip
   ```
   确认输出 `Category: official_v2_pack` 且 `Can Import: True`。
3. **沙盒无损编译验证**（将做好的皮肤解压到临时沙盒目录 `<sandbox>\mods\<skin_dir>` 后执行，零写入游戏目录）：
   ```powershell
   # 绿色便携版示例
   .\runtime\python.exe -m limbus_skin_manager.cli.main --workspace .\temp_sandbox plan --mod <skin_dir_name>
   .\runtime\python.exe -m limbus_skin_manager.cli.main --workspace .\temp_sandbox apply --mod <skin_dir_name> --build-only
   ```
   确认输出中 `illust` / `sd` / `spine` / `fx` 替换计数符合预期、无致命报错，验证完成后删除 `temp_sandbox` 再正式交付 `.zip`。

---

### 三、交付汇报模板（给创作者看的简明清单）

完成打包后，用简洁明了的列表向创作者汇报：
* 输出 `.zip` 路径与文件大小；
* 目标人格 PID、包含的模块清单（立绘数 / SD 帧数 / Spine / 语音数 / 独占文案条目数）；
* `inspect` 与 `--build-only` 沙盒校验结果；
* 玩家导入步骤（打开 `LimbusSkinManager` → 点击「+ 导入皮肤包(.zip)」→ 勾选应用 → 关闭管理器从 Steam 启动）。
