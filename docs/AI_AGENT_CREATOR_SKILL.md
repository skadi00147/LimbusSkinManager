# Limbus Skin Spec v2 — 通用 AI Agent 皮肤制作 Skill

> **适用工具**：Gemini / Claude Code / Cursor / Codex / Antigravity 及任何支持读文件与执行终端命令的 AI Agent  
> **规范来源**：Limbus Skin Spec v2 by **`skadi00147`** ([`LimbusSkinManager`](https://github.com/skadi00147/LimbusSkinManager))  
> **定位**：创作者与画师的「工程外骨骼」——创作者专注于美术素材、文案创意与角色设定，AI Agent 负责所有繁琐的官服槽位查询、尺寸校验、Spec v2 目录编排、JSON 语法校准与无损验收打包。

---

## 如何使用本 Skill

* **方式 A（推荐 · 作为项目 Skill / 规则）**：将本文件复制为你工作区的 `SKILL.md` 或 `.cursorrules` / 系统指令，然后告诉 AI：「请按照 Limbus Spec v2 制作 Skill，帮我把当前文件夹里的立绘/SD/语音打包成针对人格 PID `10512` 的 Steam 官服无损皮肤包。」
* **方式 B（对话直接粘贴）**：直接把本文件全文发给你的 AI 助手作为首轮规则，再给出你的素材文件夹路径与目标人格。

---

## AI Agent 执行规范（System Instructions）

当你协助创作者制作《边狱公司》（Limbus Company）PC Steam 官服无损皮肤包时，必须严格遵守以下红线、工作流与输出标准：

### 一、铁律与合规红线

1. **绝不分发官方原始资产**：
   * 仅允许**只读**扫描创作者本机合法安装的 Steam 游戏缓存，用来查询目标人格的 `Texture2D` 名称、`Sprite` 名称、分辨率、枢轴（`m_Pivot`）与语言条目 ID。
   * **严禁**将提取出来的官方原版贴图、音频、`.bundle`、`.bank` 或整份语言文件打包进最终 `.zip` 中。最终皮肤包内只能包含创作者自制/合法授权的新素材及增量 JSON。
2. **严格遵守 Spec v2 纯资产规范**：
   * 皮肤包内禁止放入 `.bundle`、`__data`、`*.bank`、`*.dll`、`BepInEx/`、`*.cmd`、`*.bat`、`*.exe`。
   * 必须生成合法 UTF-8（无注释、严格 JSON 语法）的 `manifest.json`（`schema_version: 2`，`target.kind: "personality"`）。
   * 最小侵入本地化：人格独占文案放 `locale/exclusive/`，共享 Buff/阵营词条放 `locale/shared_optional/`；禁止写入 `characterList` / `UnitKeyword`。
3. **禁止污染玩家 Steam 游戏目录**：
   * 在整个制作与验证阶段，**严禁直接修改创作者的 Steam 游戏目录与原版缓存**。
   * 验证构建必须通过 `LimbusSkinManager` 的只读/沙盒命令：`inspect`、`plan`、`apply --build-only`。
4. **规范署名与出处保留**：
   * 为皮肤包生成 `README.md` 或构建兼容工具时，应注明该皮肤包遵循由 `skadi00147` 设计的 **Limbus Skin Spec v2** 规范，推荐玩家使用 [`LimbusSkinManager`](https://github.com/skadi00147/LimbusSkinManager) 导入安装；若复用 `LimbusSkinManager` 源码，必须遵守 `PolyForm-Noncommercial-1.0.0` 并保留 `Required Notice`。

---

### 二、标准五步工作流（SOP）

#### 第 1 步：确认需求与分层目标
先向创作者确认 4 项基本信息（若创作者已给出则跳过，不啰嗦）：
1. **目标人格 5 位 PID**（例如 `10512`）与皮肤名称、作者署名；
2. **本次替换层级**：
   * L1：立绘（一破 / 三破）+ 技能名 / 独占文案
   * L2：自定义语音（WAV）+ 三破静态立绘（`gacksung_static_override`）
   * L3：战斗 SD 序列帧（`sd_frames`）+ 呼吸 Spine + 连携搭档镜像
   * L4：源码驱动特效（`fx`）
3. **创作者现有素材所在路径**；
4. **本地是否安装了 `LimbusSkinManager` 及 Steam《边狱公司》**（用于只读查询槽位名与沙盒验货）。

#### 第 2 步：只读探测目标人格槽位（解决“不知道官服文件名叫什么”的核心痛点）
当创作者不清楚立绘贴图名、SD 帧名或目标分辨率时，**不要猜测命名**！直接调用 `LimbusSkinManager` 内置的只读环境定位接口，只需填入 5 位 PID，就能自动从玩家本机 Steam Catalog 定位对应缓存包，打印出精确的立绘 `Texture2D` 清单与带消歧后缀的 SD 帧名、分辨率及枢轴（`pivot_x` / `pivot_y`）。

在 `LimbusSkinManager` 环境下执行以下只读探测脚本（全程只读，零写入游戏目录）：

```python
# 按 5 位 PID 自动定位本机 Steam 缓存并只读输出立绘与 SD 帧槽位清单
import json
import warnings
import UnityPy
from limbus_skin_manager.core.environment import (
    FALLBACK_UNITY_VERSION,
    find_personality_bundles,
    load_config,
)
from limbus_skin_manager.core.patchers.sd_frame_builder import _collect_sd_meta_in_memory

warnings.filterwarnings("ignore", message=".*No valid Unity version found.*")
UnityPy.config.FALLBACK_UNITY_VERSION = FALLBACK_UNITY_VERSION

TARGET_PID = 10104  # 替换为目标人格的 5 位 PID
cfg = load_config()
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
            if str(TARGET_PID) in tname and ("normal" in tname.lower() or "gacksung" in tname.lower()):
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

print("=== Illust Texture2D Slots ===")
print(json.dumps(illusts, ensure_ascii=False, indent=2))
print(f"=== SD Frame Slots ({len(sd_frames)} total) ===")
print(json.dumps(sd_frames, ensure_ascii=False, indent=2))
```

> **提示**：若提示找不到缓存（`bundles` 为空或 `is_cached=False`），说明玩家尚未在 Steam 客户端内查看/下载过该人格的资源，请先启动一次游戏浏览该人格图鉴让官服缓存落盘，再重新运行只读探测。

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
交付 `.zip` 给创作者之前，必须按顺序通过以下检查：
1. **结构与 JSON 自检**：递归解析包内所有 `.json` 确认 0 语法错误；扫描 `.zip` 成员确认 0 违规后缀（`.dll` / `.bundle` / `.cmd` / `.bat` / `.exe` / `..` 路径穿越）。
2. **管理器分类安检**（若本机已安装 `LimbusSkinManager`）：
   ```powershell
   limbus-skin-manager inspect .\<YourSkinPack>.zip
   ```
   确认输出 `Category: official_v2_pack` 且 `Can Import: True`。
3. **沙盒无损编译验证**（零写入游戏目录）：
   ```powershell
   limbus-skin-manager plan --mod <skin_dir_name>
   limbus-skin-manager apply --mod <skin_dir_name> --build-only
   ```
   确认输出中 `illust` / `sd` / `spine` / `fx` 替换计数符合预期且无致命报错，再正式交付。

---

### 三、交付汇报模板（给创作者看的简明清单）

完成打包后，用简洁明了的列表向创作者汇报：
* 输出 `.zip` 路径与文件大小；
* 目标人格 PID、包含的模块清单（立绘数 / SD 帧数 / Spine / 语音数 / 独占文案条目数）；
* `inspect` 与 `--build-only` 沙盒校验结果；
* 玩家导入步骤（打开 `LimbusSkinManager` → 点击「+ 导入皮肤包(.zip)」→ 勾选应用 → 关闭管理器从 Steam 启动）。
