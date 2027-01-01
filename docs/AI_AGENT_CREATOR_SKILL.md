# Limbus Skin Spec v2 — 通用 AI Agent 皮肤制作 Skill

> **适用工具**：Antigravity / Cursor / Claude Code / Codex / Trae / Gemini CLI 及任何支持读文件与执行终端命令的 AI Agent  
> **配套工具箱**：[`tools/spec_v2_creator_kit.py`](../tools/spec_v2_creator_kit.py)（零额外依赖，直接用绿色版自带的 `runtime\python.exe` 即可运行）  
> **规范来源**：Limbus Skin Spec v2 by **`skadi00147`** ([`LimbusSkinManager`](https://github.com/skadi00147/LimbusSkinManager))  
> **定位**：面向全体创作者与玩家的「半自动做 Mod 外骨骼」——一键反查人格槽位、一键裁立绘四件套、只读导出 SD 绿幕参考底板、支持 **API 生图（默认）** 与 **豆包 App 工作模式生图**、自动抠绿幕与脚底身高对齐、一键特效主色调改色、最终自动打包 `.zip` 并沙盒无损验货。

---

## 如何使用本 Skill

* **方式 A（推荐 · 本地 AI Agent 半自动一条龙，免装 Python）**：将本文件复制为工作区规则（`SKILL.md` / `.cursorrules`）或直接发给 AI，然后说一句人话即可开工：
  > 「请按照 Limbus Spec v2 制作 Skill，帮我给【黑派 3F 鸿璐】（或目标人格名）做一个官服无损皮肤包。我的绿色版 LimbusSkinManager 解压在 `D:\LimbusSkinManager-v2.6.4`，我的素材图放在 `D:\我的素材`，请直接用 `runtime\python.exe` 调用 `tools\spec_v2_creator_kit.py` 帮我裁立绘四件套、对齐 SD 帧、给特效改成绯红色，打包 `.zip` 并跑完沙盒验货。」
* **方式 B（网页版 AI 半自动）**：如果使用网页版 ChatGPT / Gemini / DeepSeek（无法读取本地文件），可将本文件与 [`SPEC_V2_GUIDE.md`](SPEC_V2_GUIDE.md) 一起发给 AI 生成 `manifest.json` 和文案，再配合本地命令行运行 `spec_v2_creator_kit.py`。

> **零环境配置提示**：绿色便携版 `LimbusSkinManager-vX.Y.Z.zip` 内已自带完整的 `runtime\python.exe`（预装 Python 3.13、`UnityPy`、`Pillow`、`lz4` 等全部依赖）与 `src\limbus_skin_manager`，**完全无需额外安装 Python 或 `pip install` 任何包**！

---

## AI Agent 执行规范（System Instructions）

当你协助创作者制作《边狱公司》（Limbus Company）PC Steam 官服无损皮肤包时，必须严格遵守以下红线、工作流与工具调用规范：

### 一、铁律与合规红线

1. **绝不分发官方原始资产**：
   * `probe` / `export-sd-ref` / `recolor-fx` 均仅对创作者本机合法 Steam 缓存执行**只读扫描**，用于获取槽位名、参考底板和粒子路径。
   * **严禁**将 `export-sd-ref` 导出的原版参考图、绿幕底板、官方 `.bundle`、`__data`、`.bank` 打包进最终 `.zip`。最终皮肤包内只能包含创作者自制/新生成的素材与声明清单。
2. **严格遵守 Spec v2 纯资产规范**：
   * 皮肤包内禁止放入 `.bundle`、`__data`、`*.bank`、`*.dll`、`BepInEx/`、`*.cmd`、`*.bat`、`*.exe`。
   * 必须生成合法 UTF-8（严格 JSON、无注释）的 `manifest.json`（`schema_version: 2`，`target.kind: "personality"`）。
   * 最小侵入本地化：人格独占文案放 `locale/exclusive/`，共享 Buff/阵营词条放 `locale/shared_optional/`；禁止写入 `characterList` / `UnitKeyword`。
3. **禁止污染 Steam 游戏目录与正式管理器 `.state/`**：
   * 制作与验货全程严禁修改 Steam 游戏目录与正式管理器的 `.state/` 备份；验收必须指定独立临时 `--workspace .\temp_sandbox` 并加 `--build-only`。
4. **API 密钥安全**：
   * 严禁把 API Key 写入任何文件、脚本或聊天记录里；调用 `gen-image` 时只读取创作者自行设置的环境变量（默认 `ARK_API_KEY`）。
5. **规范署名与出处保留**：
   * 为皮肤包生成说明或开发兼容工具时，应注明遵循由 `skadi00147` 设计的 **Limbus Skin Spec v2** 规范，附带原始仓库链接 `https://github.com/skadi00147/LimbusSkinManager`。

---

### 二、端到端半自动工作流（SOP）

约定：下文命令中的 `$PY` 指向绿色版自带的 `.\runtime\python.exe`（若为源码安装环境则为 `python`），`$KIT` 指向 `tools\spec_v2_creator_kit.py`。

#### 第 1 步：确认需求与反查人格槽位（`probe`）
只需让创作者说出**中文人格名**（不必背 5 位 PID）、皮肤名称、想做哪些模块（立绘 / 战斗 SD / 特效改色 / 语音 / 文案）以及绿色版 `LimbusSkinManager` 解压目录，然后直接运行：

```powershell
# 按中文关键词自动反查 5 位 PID（若匹配多个，请让创作者确认后传入 --pid）
.\runtime\python.exe tools\spec_v2_creator_kit.py probe --query "黑派"

# 精确探测目标 PID 的立绘槽位、技能 ID 与全部 SD 帧
.\runtime\python.exe tools\spec_v2_creator_kit.py probe --pid 10617
```

> 若提示 `cached: false`，请提示创作者先启动一次 Steam 游戏在图鉴里看一眼该人格让官服缓存落盘，再重新探测。

---

#### 第 2 步：一键裁立绘四件套 + 可选三破静态化（`cut-illust`）
只要创作者提供 **1 张高清插画 PNG**（若三破想用另一张图，额外传 `--u3-src`），一条命令直接生成全部官服 UI 裁切并自动写入 `manifest.json`：
* `<pid>_normal.png`（`1920×1080` 一破主立绘）
* `<pid>_normal_info.png`（`537×827` 一破人物卡片）
* `<pid>_normal_profile.png`（`256×256` 一破方头像）
* `<pid>_normal_profile_support_personality.png`（`197×982` 一破助战竖条）
* 加 `--with-u3-static` 时同步生成三破静态四件套并自动开启 `visual.gacksung_static_override`！

```powershell
.\runtime\python.exe tools\spec_v2_creator_kit.py cut-illust `
  --pid 10617 `
  --src "D:\我的素材\主立绘.png" `
  --out ".\work\10617_my_skin" `
  --with-u3-static `
  --focus-x 0.5 --focus-y 0.30 --profile-focus-y 0.20 `
  --display-name "我的黑派宝皮肤" --author "你的名字"
```

> **微调提示**：如果生成的方头像或卡片把人物脸部裁偏了，只需调 `--focus-x`（左右 0~1）、`--focus-y`（上下 0~1）和 `--profile-focus-y`（头像上下 0~1）重跑一次，1 秒出新图。

---

#### 第 3 步：战斗小人（SD 帧）半自动制作与对齐

##### 3.1 只读导出原版 SD 参考与 `#00FF00` 绿幕底板（`export-sd-ref`）
将原版 SD 帧与布局信息导出到**皮肤目录之外**的独立参考目录（例如 `.\work_ref\10617_ref`）：

```powershell
.\runtime\python.exe tools\spec_v2_creator_kit.py export-sd-ref `
  --pid 10617 `
  --out ".\work_ref\10617_ref"
```
产物包括：
* `vanilla_rgba_ref/`：原版透明姿势参考；
* `greenscreen_ref/`：已自动四周留白 64px 的纯 `#00FF00` 绿幕姿势底板；
* `sd_layout.json`：每帧精确宽高、人物有效高度、脚底接地坐标与 `pivot_x/y`（后续自动对齐的核心基准）。

##### 3.2 重绘 / 生图获取方式（双轨方案：默认走 API，也可零门槛用豆包 App 工作模式）

创作者可按自己条件任选以下一种方式把 `greenscreen_ref/` 中的帧替换成目标新角色（**建议先从 `Default.png` / `idle.png` 定好一张满意的“基准外观图”，后续动作帧都以“图1=当前动作绿幕底板 + 图2=基准外观图”单跳生成，避免画风越跑越偏**）：

* **方式 ①（默认推荐 · API 自动化生图，`gen-image`）**：
  * 创作者在火山方舟（或其他兼容图像编辑 API 平台）获取密钥后，**仅在当前终端设置环境变量**（不写进任何代码）：
    ```powershell
    $env:ARK_API_KEY="你的API密钥"
    ```
  * 使用工具箱内置的 `gen-image` 逐帧出图（支持传入多张参考图，如姿势底板 + 角色外观基准图）：
    ```powershell
    .\runtime\python.exe tools\spec_v2_creator_kit.py gen-image `
      --model "doubao-seedream-4-5-251128" `
      --image ".\work_ref\10617_ref\greenscreen_ref\skill1_1.png" `
      --image "D:\我的素材\角色外观基准图.png" `
      --prompt "严格保持图1中人物的动作姿势、朝向、四肢与武器位置完全一致，将人物外观、服装与武器完整替换为图2中的角色，保持《边狱公司》厚涂暗黑手绘 2D Q版战斗小人风格、清晰深黑外描边、纯色 #00FF00 亮绿背景零光晕零阴影，不要多余肢体。" `
      --size "2K" `
      --out ".\work_ref\10617_redrawn\skill1_1.png"
    ```
  * **生图铁律**：一次只出 1 帧并人工抽查质量，避免盲目连跑浪费额度；不要把“发光/光晕”写进绿幕提示词（容易在人物边缘染出绿黄糊边）。

* **方式 ②（免 API Key / 零门槛 · 豆包 App 工作模式生图）**：
  * 不想折腾 API 密钥和计费的创作者，可以直接打开 **豆包 App / 豆包桌面端 / 豆包网页版**，切换至支持多图参考与精确指令执行的 **「工作模式 / 图像生成（参考图生图）」**：
    1. 上传 **图 1**：`work_ref\<pid>_ref\greenscreen_ref\<帧名>.png`（作为动作姿势与站位底板）；
    2. 上传 **图 2**：创作者自己的新角色设定图或已定稿的待机帧（作为外观与画风锁定）；
    3. 粘贴下方标准绿幕重绘提示词：
       > 请参考图1的完整人物动作、朝向、重心与武器握持角度，把角色替换为图2的服装、发型、配色与武器。要求：保持2D手绘赛璐珞厚涂游戏战斗小人质感，清晰锐利的深色外描边，背景必须是纯平 #00FF00 亮绿色幕布（无渐变、无光晕、无地面投影、无文字水印），严格保证只有正常数量的手臂与武器。
    4. 出图满意后下载保存到 `.\work_ref\10617_redrawn\`，并将文件名保持与原帧名一致（例如 `skill1_1.png`）。
  * *注：手工绘图、约稿或使用其他合法绘图工具产出的透明背景 PNG 同样直接放入该目录即可。*

##### 3.3 一键自动抠绿幕 + 2D 轮廓自动对齐 + 真机外扩审阅图（`align-sd`）
把重绘/下载好的全部帧放进同一个文件夹后，运行一条命令即可**自动识别纯绿幕抠图去绿边、紧裁留白、基于 2D 轮廓最大重叠搜索（`--align-mode silhouette`，防长武器/尾巴/长发拉偏）自动算出贴合原版身高与脚底接地线的 `scale` / `offset_x` / `offset_y`**，直接写入皮肤目录的 `assets/sd_frames/` 与 `manifest.json`，并可传 `--preview-dir`（放在皮肤包目录外）直接生成带游戏真实外扩留白（绝不裁断长刀/头发）的四联对比审阅图（同时自动区分引擎继承的同构衍生帧，不误报假缺失）：

```powershell
.\runtime\python.exe tools\spec_v2_creator_kit.py align-sd `
  --ref-layout ".\work_ref\10617_ref\sd_layout.json" `
  --src ".\work_ref\10617_redrawn" `
  --out ".\work\10617_my_skin" `
  --preview-dir ".\work_ref\10617_review" `
  --write-report
```
> 若遇到个别原版帧自带异常枢轴导致战中浮空或下陷，可在 `manifest.json` 的 `visual.frame_params.<帧名>` 中补写 `pivot_x` / `pivot_y`，并在 `compat.min_manager_version` 注明 `"2.6.3"`。**严禁自行用窄原版画布硬裁生成审阅图，请直接使用 `--preview-dir`。**
>
> **人工兜底对齐（`tools/sd_align_helper.html`）**：若遇到极少数动作幅度极大、特效遮挡或 AI 反复调整仍无法对准的疑难帧，直接让创作者双击打开仓库内置的离线单文件工具 **`tools/sd_align_helper.html`**，拖入原版参考帧（`vanilla_rgba_ref`）、重绘帧与现有 `manifest.json`，手动拖动/滚轮缩放/方向键 1px 叠图微调后，点击「复制给 AI 的微调指令」或「导出 manifest.json」即可无缝接回流程（其渲染数学公式与 `sd_frame_builder.py` 1:1 一致）。

---

#### 第 4 步：一键特效主色调改色（`recolor-fx` · 纯 Spec v2 源码驱动）
不想研究复杂的 Unity 粒子树？只需选一个契合新角色的主题主色 HEX（可选高光辅色），工具箱会自动只读扫描目标人格的原版 `ParticleSystem` 与本地特效 `Material`，**在保留原版明度、透明度和烟雾质感的前提下，自动生成完整的 Spec v2 `fx.node_overrides` + `fx.local_materials` 配方写入 `manifest.json`**（零贴图污染、体积仅几 KB）：

```powershell
.\runtime\python.exe tools\spec_v2_creator_kit.py recolor-fx `
  --pid 10617 `
  --color "#E11D48" `
  --secondary "#FFF1F2" `
  --manifest ".\work\10617_my_skin\manifest.json"
```

---

#### 第 5 步：补充文案 / 语音（可选）、打包 `.zip` 与沙盒验货
1. **快捷改技能名**：在 `manifest.json` 的 `locale.skill_names` 按第 1 步查出的技能 ID 写入新名称；人格名/被动/气泡/台词增量 JSON 放 `locale/exclusive/`；16-bit PCM WAV 语音放 `voice/`。
2. **清理无关临时文件后打包 `.zip`**：确保不把 `work_ref/`、`_align_sd_report.json`、`.DS_Store` 或任何违规文件打进压缩包。
3. **强制跑通两道官方安检与沙盒无损构建**（全程使用临时 `--workspace .\temp_sandbox`，零写入 Steam 游戏目录）：
   ```powershell
   # 1. 包分类安检（确认 Category: official_v2_pack 且 Can Import: True）
   .\runtime\python.exe -m limbus_skin_manager.cli.main inspect ".\10617_my_skin.zip"

   # 2. 解压到 temp_sandbox\mods\10617_my_skin 后执行规划与沙盒编译实测
   .\runtime\python.exe -m limbus_skin_manager.cli.main --workspace .\temp_sandbox plan --mod 10617_my_skin
   .\runtime\python.exe -m limbus_skin_manager.cli.main --workspace .\temp_sandbox apply --mod 10617_my_skin --build-only
   ```
   确认输出中 `illust`、`sd`、`fx_nodes`、`fx_mat` 替换计数全部符合预期且 0 报错后，删除 `temp_sandbox`，交付 `.zip` 给创作者导入 `LimbusSkinManager`！

---

### 三、交付汇报模板（给创作者看的简明清单）

完成打包后，用简洁明了的列表向创作者汇报：
* 输出 `.zip` 路径与文件大小；
* 目标人格 PID 与本次包含的模块（立绘数 / 已对齐 SD 帧数 / 改色特效节点与材质数 / 文案或语音数）；
* `inspect` 与 `--build-only` 沙盒校验结果；
* 导入步骤（打开 `LimbusSkinManager` → 点击「+ 导入皮肤包(.zip)」→ 勾选应用 → 关闭管理器从 Steam 启动；随时可一键还原原版）。
