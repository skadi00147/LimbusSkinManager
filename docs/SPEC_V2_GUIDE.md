# Limbus Skin Spec v2 官方制作与规范指南

> **规范名称**：Limbus Skin Spec v2（纯净资产声明式无损皮肤包规范）  
> **原创设计与首发维护**：`skadi001` / [`skadi00147/LimbusSkinManager`](https://github.com/skadi00147/LimbusSkinManager)  
> **适用引擎版本**：`LimbusSkinManager v2.6.4+`（PC Steam 官方客户端无损皮肤管理器）

---

## 0. 规范归属、开放授权与第三方工具署名要求

1. **面向全体创作者自由开放**：  
   **Limbus Skin Spec v2** 面向所有《边狱公司》（Limbus Company）玩家、画师与 Mod 创作者开放。创作者可以完全自由地遵循本规范制作、分享自己的纯净素材皮肤包。
2. **第三方工具兼容与署名要求（重要）**：  
   欢迎其他非商业社区工具兼容 Spec v2 规范以改善玩家体验；但任何第三方启动器、管理器、打包器或可视化工作台在兼容本架构、基于本架构开发衍生工具，或引用本仓库文档/源码时，必须遵循以下原则：
   * **架构出处署名**：请在软件界面、关于页、项目 `README` 及发布说明中明确标明采用/兼容了由 **`skadi00147`** 设计与首发的 **`Limbus Skin Spec v2`** 规范，并附带原始规范仓库链接 `https://github.com/skadi00147/LimbusSkinManager`，**不得隐匿架构来源或将其包装为自研原创规范**。
   * **源码与衍生文档授权**：本仓库所有源码及规范文档采用 [**PolyForm Noncommercial License 1.0.0**](../LICENSE) 授权，严禁任何商业用途；凡复用、改写或集成部分源码的项目，**必须依法保留完整许可证声明与 `Required Notice`**（见仓库根目录 [`NOTICE`](../NOTICE)）。
   * **禁止阉割核心安全承诺时冒用标准名义**：若第三方实现省略了清白基线校验、事务回滚、本地化或语音质检等核心模块，请如实向用户说明其仅支持“Spec v2 子集”，避免将兼容缺陷误归咎于 Spec v2 标准或 `LimbusSkinManager`。

```text
推荐署名格式：
Compatible with Limbus Skin Spec v2 — designed by skadi00147
https://github.com/skadi00147/LimbusSkinManager
```

---

## 1. 为什么选择 Spec v2？

传统官服换皮包通常直接分发改写后的整包 Unity AssetBundle（动辄几十至几百 MB）或缓存直替文件，存在四大痛点：
* 携带大量官方原始资产，体积臃肿且易产生版权争议；
* 多个皮肤修改同一依赖包或同一语言表时互相覆盖，无法叠装；
* 游戏大更新后缓存校验哈希一变即全部失效甚至报错；
* 缺乏原子回滚机制，容易把原版游戏文件改脏。

**Spec v2（纯净资产包）** 的核心思想是 **「源资产 + 声明式清单，本地无损实时编译」**：
* 皮肤包里**只放创作者自己的 PNG 图片、WAV 语音、增量文案 JSON 与一份清单 `manifest.json`**，不打包任何官方 `.bundle`、`__data` 或 `.bank`；
* 玩家导入 `.zip` 后，由 `LimbusSkinManager` 在玩家本机读取其纯净官方缓存，按正交槽位实时无损缝合并记录 SHA-256 指纹与 WAL 回滚账本；
* 无需 BepInEx / Doorstop，不注入游戏进程，不常驻后台，应用完毕关闭管理器即可从 Steam 正常启动。

---

## 2. 两种标准目录结构

### 2.1 单皮肤紧凑包（最推荐新手 / 单人格皮肤）

根目录直接放置 `manifest.json`，**只创建你实际用到的资产目录，未涉及的目录全部可以省略**：

```text
MySkinPack/
├── manifest.json              # [必填] Spec v2 皮肤清单
├── preview.png                # [可选] 管理器列表预览图（支持 png/jpg/webp）
├── assets/
│   ├── illust/                # [可选] 一破 / 三破立绘 PNG
│   ├── sd_frames/             # [可选] 战斗小人序列帧 PNG
│   ├── spine/                 # [可选] 呼吸/战斗 Spine (.png + .atlas + .json)
│   └── fx/                    # [可选] 自定义特效源图 PNG
├── locale/
│   ├── exclusive/             # [可选·默认启用] 人格独占文案（技能/被动/气泡/台词等）
│   └── shared_optional/       # [可选·默认关闭] 共享 Buff/阵营关键词文案（需玩家手动勾选）
└── voice/                     # [可选] 自定义替换语音 WAV（自动编码为 FMOD FADPCM）
```

> **提示**：可直接参考仓库内的即用范例 [`templates/minimal_spec_v2/single_skin/`](../templates/minimal_spec_v2/single_skin/)。

### 2.2 多皮肤合集包（适合系列套皮 / 连携搭档组合）

根目录放合集总清单 `pack.json`，每个皮肤独立放在 `skins/<skin_id>/` 下：

```text
MySkinSeriesPack/
├── pack.json                  # [必填] 合集总清单（schema_version: 2）
├── preview.png                # [可选] 合集封面图
├── LICENSE                    # [可选] 你的皮肤包自定协议
├── README.md                  # [可选] 玩家安装说明
└── skins/
    ├── 10512_skin_a/
    │   ├── manifest.json
    │   ├── preview.png
    │   ├── assets/
    │   ├── locale/
    │   └── voice/
    └── 10612_skin_b/
        └── manifest.json
```

`pack.json` 标准结构示例：

```json
{
  "schema_version": 2,
  "pack_id": "my_skin_series",
  "name": "我的系列换皮合集",
  "version": "1.0.0",
  "author": "YourName",
  "description": "使用 Limbus Skin Spec v2 制作的无损官服换皮合集",
  "preview": "preview.png",
  "compat_targets": ["steam_official"],
  "skins": [
    "10512_skin_a",
    "10612_skin_b"
  ]
}
```

---

## 3. 分层上手指南（从 5 分钟入门到顶配全套）

制作 Spec v2 皮肤**不需要一次性填满所有字段**。建议按下面四个层级按需解锁：

### Level 1：极简入门（仅立绘 + 改名 / 台词）

只需准备 **1 张立绘 PNG + 15 行 `manifest.json`** 就能做出一个可导入的官服皮肤包：

1. **立绘命名**：将 PNG 放入 `assets/illust/`，**文件名（不含 `.png`）必须与目标人格包内的 `Texture2D.m_Name` 完全一致**。常见一破立绘命名形态如：
   * `<PID>_normal.png`（一破主立绘）
   * `<PID>_normal_info.png`（一破信息头像/缩略图）
   * 具体名称因人格而异，请以玩家本地游戏包内实际 `Texture2D` 名称为准（可用 [`AI_AGENT_CREATOR_SKILL.md`](AI_AGENT_CREATOR_SKILL.md) 里的只读探测脚本秒查）。
2. **仅改一破提示**：如果只替换了一破立绘，在 `meta.illust_tier` 中填写 `"u1_only"`，管理器界面会自动提示玩家「仅改一破立绘 · 进游戏切回一破查看」。
3. **改技能名（最简单写法）**：直接在 `manifest.json` 的 `locale.skill_names` 中按技能 ID 覆盖：
   ```json
   "locale": {
     "skill_names": {
       "1051201": "自定义一技能名",
       "1051202": {
         "default": "自定义二技能名",
         "by_level": { "4": "四破强化二技能名" }
       }
     }
   }
   ```
4. **改人格名 / 被动 / 战斗气泡 / 语音台词**：将增量 JSON 放到 `locale/exclusive/<子目录>/` 下，支持的标准目录名如下（均支持 `{"dataList": [ ... ]}` 格式，只写你要改的条目即可，未列出的条目保持原版汉化不动）：
   * `locale/exclusive/personalityList/*.json` → 写入 `Personalities.json`
   * `locale/exclusive/skillList/*.json` → 写入 `Skills_personality-*.json`
   * `locale/exclusive/passiveList/*.json` → 写入 `Passives.json`
   * `locale/exclusive/battleSpeechBubbleText/*.json` → 写入 `BattleSpeechBubbleDlg.json`
   * `locale/exclusive/illustGetConditionText/*.json` → 写入 `Personality_Get_Condition.json`
   * `locale/exclusive/personalityVoiceDlg/*.json` → 写入 `PersonalityVoiceDlg/*.json`

> **最小侵入原则**：共享的 `bufList/`、`keywordList/` 请放进 `locale/shared_optional/`，官服管理器默认不注入（防串改其他角色词条），只有玩家主动勾选「应用共享 Buff / 阵营文案」时才生效。全局 `characterList` / `UnitKeyword` 在官服会被默认跳过。

---

### Level 2：语音替换 + 三破动态立绘静态化

#### 2.1 自定义语音（`voice/`）
* 将 16-bit PCM WAV 放入 `voice/` 目录（推荐单声道 `28000 Hz` 或 `44100/48000 Hz`，双声道与非标准采样率由管理器自动降混/重采样）。
* **文件名（不含 `.wav`）需与原版 FMOD 语音事件/音轨名一致**（例如 `battle_entry_<PID>_1.wav` 等）。
* 应用时，`LimbusSkinManager` 会自动完成：直流消除、`-0.5 dBFS` 防爆音限幅、`3ms` 首尾淡入淡出、FADPCM 比特级编码、`TLNS` 防截断修补，并调用游戏内置 `fmodstudio.dll` 执行离线信噪比质检（不达标直接阻断，绝不写出炸麦 `.bank`）。

#### 2.2 三破动态立绘静态化（`visual.gacksung_static_override`）
如果不想重做复杂的三破 Spine 骨骼动画，只想把三破界面直接替换为一张高精静态插画，只需在 `visual` 中开启：

```json
"visual": {
  "gacksung_static_override": {
    "enabled": true,
    "image": "assets/illust/10512_gacksung.png",
    "hide_foreground": true,
    "hide_fx": true,
    "hide_nodes": [],
    "params": {
      "scale": 1.0,
      "offset_x": 0,
      "offset_y": 0
    }
  }
}
```
管理器会自动替换 `<PID>_gacksung.prefab` 的背景图、安全隐去 `SkeletonGraphic`（设 Alpha 为 0 而非删组件，防止游戏代码空指针），并按需隐藏前景遮挡层与 `FXMASK` 粒子。

---

### Level 3：战斗小人（SD 序列帧）、Spine 骨骼与连携搭档镜像

#### 3.1 战斗 SD 序列帧（`assets/sd_frames/`）
* 将重绘好的透明背景 RGBA PNG 放入 `assets/sd_frames/`，文件名对应目标人格包内解析出的唯一帧名（例如 `idle.png`、`move.png`、`skill1_1.png`、`dead.png` 等）。
* 引擎会自动识别独立 Sprite、`SDAtlas` / `OFFSDAtlas` 正反成对图集、`Base_Common` / `Base_SDAtlas` 倒地帧，并在图集空间不足时自动重排与溢出分页，同时重算 Tight Mesh 四边形顶点防止残影与拉伸。
* **画质选项**：在 `visual` 中设置 `"force_rgba32_atlas": true` 可强制以无损 `RGBA32` 重写图集（避免压缩伪影，代价是略增内存占用）。
* **单帧微调与接地校准（`visual.frame_params`）**：每帧可独立配置缩放、位移、色彩和枢轴（`pivot_x` / `pivot_y` 需 `min_manager_version: "2.6.3"`）：

```json
"visual": {
  "force_rgba32_atlas": true,
  "frame_params": {
    "idle": {
      "scale": 1.05,
      "offset_x": 0,
      "offset_y": -6,
      "alpha_choke": 0,
      "brightness": 1.0,
      "contrast": 1.0,
      "saturation": 1.0
    },
    "skill1_1_b": {
      "scale": 1.0,
      "pivot_x": 0.5,
      "pivot_y": 0.08
    }
  }
}
```

#### 3.2 呼吸 / 战斗 Spine 骨骼（`assets/spine/`）
* 放入对应的 `.png`、`.atlas`（或 `.atlas.txt`）与 `.json` 骨骼文件。
* 当同一个包内同时存在同名战斗 SD 骨骼与界面 Graphic 骨骼时，在 `visual.spine_targets` 中显式消歧：
  ```json
  "spine_targets": {
    "10512_skeleton": "sd"
  }
  ```
  （可选值：`"sd"` 或 `"graphic"`）。
* 引擎内置 Spine 4.0 `"name": null` 自动消毒、缺失动画/引用骨骼兜底，以及自动根据 `.atlas` 的 `pma` 与材质 `_StraightAlphaInput` 对齐预乘 Alpha，彻底规避黑边和进图闪退。

#### 3.3 连携搭档镜像（`combo.mirror_into_hosts`）
当某人格 A 会作为连携搭档客串出现在人格 B/C 的技能演出中时，**无需再制作旧版空壳 `*_sync` 假 Mod 目录**，直接在人格 A 的 `manifest.json` 里声明：

```json
"combo": {
  "partners": [],
  "mirror_into_hosts": [10216, 11116]
}
```
规划器会自动将人格 A 的 SD 帧按正交槽位镜像进对应宿主包中：若宿主自己也装了换皮，二者自动单次合并互不覆盖；若玩家本地未缓存该宿主包，则友好告警跳过。

---

### Level 4：高阶源码驱动特效（`fx`，可选）

Spec v2 支持纯源码声明式特效改色与重构，无需分发修改后的特效 `.bundle`。在 `manifest.json` 的 `fx` 分区中支持以下数组字段（具体 Schema 可直接查阅 `src/limbus_skin_manager/core/patchers/fx_patcher.py`）：

* `dir`: 特效源图目录（默认 `"assets/fx"`）
* `shadow_specs`: 残影/阴影 Sprite 映射
* `custom_sprites` / `custom_materials`: 新增或替换特效 Sprite 与材质
* `local_materials` / `local_textures`: 原地覆写当前包内本地材质颜色/浮点参数与本地 `Texture2D`
* `clone_materials` / `clone_nodes`: 克隆独立材质或粒子节点挂载到指定父节点
* `node_overrides`: 调整粒子系统/渲染器属性
* `clip_color_overrides`: 改写旧时代 `AnimationClip` 材质颜色曲线（建议声明 `compat.min_manager_version: "2.6.2"`）
* `shared_bundle_patches`: 面向白名单共享特效包的局部隔离修补（通过 `source_bundle_query` + `scope_prefabs` 限定作用范围）

---

## 4. `manifest.json` 完整字段速查表

| 顶层分区 | 字段 | 类型 | 说明 |
| :--- | :--- | :--- | :--- |
| *(顶层)* | `schema_version` | `int` | **必填**，固定为 `2` |
| *(顶层)* | `skin_id` | `str` | 可选，皮肤唯一标识（缺省取目录名） |
| *(顶层)* | `enabled` / `priority` | `bool` / `int` | 可选，默认 `true` / `100`（数字越大优先级越高） |
| **`meta`** | `display_name` | `str` | **推荐**，管理器内显示的皮肤名称 |
| | `character_label` | `str` | 可选，人格标签（如 `"以实玛利 · 船长"`） |
| | `version` / `author` / `description` | `str` | 版本号、作者署名、简介 |
| | `illust_tier` | `str` | `"u1_only"` / `"u1_and_u3"` / `"none"`（省略时自动推断） |
| | `preview` | `str` | 相对路径，默认自动识别 `preview.png` |
| **`target`** | `kind` | `str` | **必填**，Steam 官服人格必须为 `"personality"` |
| | `personality_id` | `int` | **必填**，5 位官服人格 ID（如 `10512`） |
| **`compat`** | `targets` | `list[str]` | 兼容目标平台，官服为 `["steam_official"]` |
| | `min_manager_version` | `str` | 可选，最低要求管理器版本（如 `"2.6.3"`） |
| | `capabilities` | `list` / `dict` | 可选，声明用到的能力标签 |
| **`visual`** | `force_rgba32_atlas` | `bool` | 是否强制无损 RGBA32 重排 SD 图集 |
| | `illust_params` | `dict` | 按立绘贴图名配置缩放/位移/调色参数 |
| | `frame_params` | `dict` | 按 SD 帧名配置缩放/位移/调色/`pivot_x`/`pivot_y` |
| | `spine_targets` | `dict` | 同名 Spine 骨骼消歧（`"sd"` / `"graphic"`） |
| | `gacksung_static_override` | `dict` | 三破动态立绘静态化配置 |
| **`combo`** | `partners` / `mirror_into_hosts` | `list` | 关联搭档与连携镜像目标宿主 PID 列表 |
| **`locale`** | `exclusive_dir` / `shared_optional_dir` | `str` | 独占/共享文案目录，默认 `locale/exclusive` 与 `locale/shared_optional` |
| | `skill_names` / `skill_flavors` | `dict` | 按技能 ID 快捷覆盖技能名与风味描述 |
| **`voice`** | `dir` / `bank_hints` | `str` / `list` | 语音目录（默认 `"voice"`）与可选 Bank 提示 |
| **`fx`** | `dir` / `shadow_specs` / ... | `dict` | 源码驱动特效声明 |
| **`private_server`** | *(可选隔离区)* | `dict` | 供跨平台同源包存放私服专用扩展；**Steam 官服管理器会自动安全忽略，绝不污染官服** |

---

## 5. 官服安检红线与发包前自检

`LimbusSkinManager` 导入前会执行严格安检，以下内容在官服包中**严禁出现**（出现即被拦截或警告剥离）：
1. **禁止放编译后的游戏大包**：严禁包含 `.bundle`、`__data`、`*.bank`、散装哈希缓存目录。
2. **禁止放代码与脚本**：严禁包含 `*.dll`、`BepInEx/`、`.cmd`、`.bat`、`.exe`、`.ps1`、`modular_lua/`。
3. **禁止放非官服人格目标**：`target.kind` 必须为 `"personality"` 且 `personality_id` 为合法 5 位人格 ID。
4. **禁止路径穿越**：打包 `.zip` 时使用标准相对路径，严禁包含 `..` 或盘符绝对路径。

### 一键命令行验收（强烈推荐发布前跑一遍）

```powershell
# 1. 安检分类校验（确认识别为 official_v2_pack 且 Can Import: True）
limbus-skin-manager inspect .\MySkinPack.zip

# 2. 规划干跑（检查目标包、冲突与告警，不修改游戏文件）
limbus-skin-manager plan --mod <已导入目录名>

# 3. 沙盒实测构建（在临时目录跑完真实编译缝合，零写入游戏目录）
limbus-skin-manager apply --mod <已导入目录名> --build-only
```

如果你想借助 AI 编程助手（Gemini / Claude / Cursor / Codex 等）自动化完成资产槽位探测、清单生成、格式校对与打包验收，请直接阅读配套的 [**AI Agent 创作者通用制作 Skill**](AI_AGENT_CREATOR_SKILL.md)。
