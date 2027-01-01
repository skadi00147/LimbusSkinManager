<div align="center">

# LimbusSkinManager

**《边狱公司》（Limbus Company）PC Steam 官方客户端无损皮肤管理器**

[![Release](https://img.shields.io/github/v/release/skadi00147/LimbusSkinManager?style=flat-square&label=%E6%9C%80%E6%96%B0%E7%89%88%E6%9C%AC&color=b91c1c&labelColor=1f2430)](https://github.com/skadi00147/LimbusSkinManager/releases)
[![Platform](https://img.shields.io/static/v1?style=flat-square&label=%E6%94%AF%E6%8C%81%E5%B9%B3%E5%8F%B0&message=Windows%20PC%20Steam&color=475569&labelColor=1f2430)](#快速开始)
[![License](https://img.shields.io/static/v1?style=flat-square&label=%E8%AE%B8%E5%8F%AF%E8%AF%81&message=PolyForm-Noncommercial-1.0.0&color=2563eb&labelColor=1f2430)](LICENSE)

**零插件框架 · 零进程注入 · 不常驻后台 · 纯本地无损编译缝合 · SHA-256 指纹一键逐字节还原**

[设计理念](#设计理念) · [核心特性](#核心特性) · [快速开始](#快速开始) · [Spec v2 制作指南与模板](#spec-v2-纯资产包规范与创作者生态) · [AI 辅助制作 Skill](docs/AI_AGENT_CREATOR_SKILL.md) · [许可证与署名](#许可证与版权)

</div>

---

## 设计理念

传统的官服换皮方案往往需要在“分发几百 MB 的改包大文件（一更新就报废、多皮肤互相覆盖）”与“安装常驻注入框架 / 挂钩游戏进程”之间二选一。

**LimbusSkinManager** 走的是另一条极致干净、最小侵入的技术路线——**「声明式轻配方（Spec v2）+ 本地无损实时编译」**：

* **不装 BepInEx / Doorstop，不往游戏进程注入 DLL，不读写游戏内存，不绑定任何第三方账号。**
* **不常驻后台**：安装皮肤后直接关闭管理器，像平时一样从 Steam 启动游戏即可。
* **只分发轻资产，不分发官方大包**：皮肤包仅包含散装图片、音频、文本与声明清单，体积轻巧；应用时由管理器在玩家本地自动与官方原版资产无损缝合。
* **可验证、可回滚、抗更新**：写入前强制留存清白原版备份与 SHA-256 指纹；中途失败自动按 WAL 事务账本回滚，卸载或游戏大更新洗白时一键逐字节还原 / 重刷。

---

## 核心特性

| 模块 | 能力说明 |
| :--- | :--- |
| **包安检与旧包脱敏** | 导入前扫描包形态并拦截 Zip Slip 路径穿越；一等公民放行 Spec v2 纯资产包，向下兼容旧版 v1 皮肤包（自动剥离 `.cmd` / `.bat` 脚本仅提取安全素材）；**硬拦截 Lethe 私服包、异想体包、`BepInEx/` / `*.dll`、缓存直替包与安卓包**。 |
| **目标规划与多皮共存** | `ResourceTargetPlanner` 按物理目标包、语言文件与语音库归并正交槽位，支持连携搭档镜像（`mirror_into_hosts`）与 `p<pid>_additionaltimeline_*` 连携演出包，多皮肤叠装互不覆盖。 |
| **清白基线与事务回滚** | `CleanBaselineGuard` + `ApplyTransaction`（WAL 日志）：拒绝把已被第三方改脏的文件当原版备份；所有构建在 Staging 区完成验货后才原子替换；支持大更新洗白检测与一键逐字节还原。 |
| **视觉与骨骼引擎** | 支持立绘、三破静态化、68/68 正反战斗小人图集（`SDAtlas` / `OFFSDAtlas` / `Base_Common` / `Base_SDAtlas`）自动重排与溢出分页、接地 `pivot_x/y` 精准对齐、以及 Spine 4.0 `"name": null` 消毒防闪退。 |
| **高阶特效引擎（FX）** | 源码驱动支持自定义 Sprite/材质、本地材质与贴图原地覆写、克隆材质与克隆粒子节点、白名单共享特效包隔离修补，以及 `AnimationClip` 材质颜色曲线精确染色。 |
| **FMOD 语音无损注入** | 原地编码 `28000 Hz` 单声道 WAV 为游戏专用 FADPCM，支持多事件共享母带切片合并、直流消除、`-0.5 dBFS` 峰值限幅、`TLNS` 防截断修补，并调用官方 `fmodstudio.dll` 执行离线信噪比质检。 |
| **最小侵入本地化** | 物理隔离人格独占文案（`locale/exclusive/`，默认启用）与共享 Buff/阵营文案（`locale/shared_optional/`，默认关闭），零协防倒灌。 |
| **绿色运维与增量更新** | 发行版自带便携 Python 3.13 运行时；内置「环境急救箱」、脱敏诊断导出，以及 GitHub + 多镜像 SHA-256 校验在线源码热更新（保留已导入皮肤与 `.state/` 原版备份）。 |

---

## 快速开始

### 普通玩家（推荐：下载绿色便携版）

1. 前往 [**Releases**](https://github.com/skadi00147/LimbusSkinManager/releases) 下载最新版 `LimbusSkinManager-vX.Y.Z.zip`。
2. 将整个压缩包**完整解压**到一个固定文件夹（请勿直接在压缩软件预览窗内运行，也不要解压到游戏目录内）。
3. 双击 **`点我打开_Limbus皮肤管理器.cmd`**（或无黑窗 **`launch_manager.vbs`**）打开图形界面。
4. 点击 **【+ 导入皮肤包(.zip)】** 导入 Spec v2（或兼容的旧版 v1）皮肤包；关闭《边狱公司》后勾选皮肤并点击 **【应用已选皮肤】**。
5. 完成后可直接关闭管理器，从 Steam 正常启动游戏。游戏更新前或卸载时点击 **【一键还原原版】** 即可。

> [!IMPORTANT]
> 请妥善保留管理器目录及里面的 `.state/` 文件夹，你的纯净官方原版备份与还原账本均存放在 `.state/` 中。
> 建议勿与会直接修改官服缓存或 `.bank` 的其他工具混用，以免触发清白基线保护拦截。

### 开发者 / 从源码运行

环境要求：Windows 10 / 11 + Python 3.11+（推荐 Python 3.13）。

```powershell
git clone https://github.com/skadi00147/LimbusSkinManager.git
cd LimbusSkinManager
python -m pip install -e .

# 启动图形界面
python -m limbus_skin_manager.ui.app

# 或使用纯命令行模式（支持 --no-lang / --no-voice / --build-only 等精细开关）
limbus-skin-manager status
limbus-skin-manager plan --mods <mod_dir_name>
limbus-skin-manager apply --mods <mod_dir_name>
limbus-skin-manager revert
```

---

## 架构总览

```text
src/limbus_skin_manager/
├── packages/          # 包安检分类 (classifier)、v1→v2 脱敏转换 (converter)、安全入库 (importer)
├── core/
│   ├── manifest.py    # Spec v2 / v1 清单解析与能力校验
│   ├── environment.py # Steam 游戏目录、Addressables Catalog 与缓存定位
│   ├── external_sd.py # 外置独占演出/连携 SD 包发现
│   ├── planner.py     # 正交槽位规划器与冲突检测
│   ├── baseline_guard.py # 清白原版备份、SHA-256 校验与大更新洗白探测
│   ├── ledger.py      # 事务账本与磁盘指纹状态
│   ├── transaction.py # Staging → 原子 Commit → WAL 全量回滚引擎
│   └── patchers/      # sd_frame_builder / atlas_packer / spine / fx / voice / lang 五大无损修补工坊
├── app/service.py     # 统一应用服务层（GUI 与 CLI 完全解耦）
├── cli/main.py        # 命令行入口
├── runtime/           # 零子进程游戏运行检测、脱敏诊断导出、多镜像 SHA-256 增量热更新
└── ui/                # Tkinter 桌面界面与组件
```

---

## Spec v2 纯资产包规范与创作者生态

**Limbus Skin Spec v2** 是由 **`skadi001`（[`skadi00147`](https://github.com/skadi00147/LimbusSkinManager)）** 原创设计与首发的《边狱公司》Steam 官服纯净资产无损皮肤规范，面向全体玩家与 Mod 创作者开放。

* **[Spec v2 官方制作与规范指南 (`docs/SPEC_V2_GUIDE.md`)](docs/SPEC_V2_GUIDE.md)**：从 Level 1 极简立绘+改名，到语音、三破静态化、SD 序列帧、Spine、连携镜像与高阶特效的完整分层手册。
* **[通用 AI Agent 创作者制作 Skill (`docs/AI_AGENT_CREATOR_SKILL.md`)](docs/AI_AGENT_CREATOR_SKILL.md)**：可直接丢给 Antigravity / Cursor / Claude Code / Codex 使用的半自动制包工作流（支持默认 API 生图与豆包 App 工作模式生图，免装 Python）。
* **[Spec v2 半自动创作者工具箱 (`tools/spec_v2_creator_kit.py`)](tools/spec_v2_creator_kit.py)**：零额外依赖开箱即用，内置中文反查 PID/槽位 (`probe`)、1 张图一键裁立绘四件套 (`cut-illust`)、导出 SD 绿幕参考与自动脚底对齐 (`export-sd-ref` / `align-sd`)、一键特效主色调改色 (`recolor-fx`) 与 API 单帧生图 (`gen-image`)。
* **[SD 战斗小人离线手动对齐兜底工具 (`tools/sd_align_helper.html`)](tools/sd_align_helper.html)**：纯单文件前端工具，无需安装任何运行环境，双击浏览器即可打开；遇到极少数动作复杂、AI 自动对齐不理想的 SD 帧时，可直接载入原帧与重绘帧手动叠图微调（像素公式与引擎 `sd_frame_builder` 1:1 一致），一键复制参数发给 AI 或导出更新后的 `manifest.json`。
* **[即拷即用极简皮肤包模板 (`templates/README.md`)](templates/README.md)**：内置通过官方安检校验的「单皮肤紧凑包」与「多皮肤合集包」范例，3 分钟改出你的第一个官服无损皮肤包。

一个标准单皮肤 Spec v2 压缩包结构极简清爽（仅需放入你想替换的资产，未涉及目录均可省略）：

```text
<MySkinPack>/
├── manifest.json             # 皮肤清单（schema_version: 2, meta, target, visual, locale, voice, fx 等）
├── preview.png               # [可选] 皮肤预览图
├── assets/
│   ├── illust/               # [可选] 一破 / 静态化三破立绘 PNG
│   ├── sd_frames/            # [可选] 战斗小人序列帧 PNG
│   ├── spine/                # [可选] 呼吸 Spine (.png + .atlas + .json)
│   └── fx/                   # [可选] 自定义特效源图
├── locale/
│   ├── exclusive/            # [可选·默认启用] 人格独占技能/台词增量 JSON
│   └── shared_optional/      # [可选·默认关闭] 共享 Buff/阵营词条 JSON
└── voice/                    # [可选] 16-bit PCM WAV（自动编码为 FMOD FADPCM）
```

多皮肤合集包可在根目录放 `pack.json` 并将各皮肤置于 `skins/<skin_id>/` 下。

---

## 许可证与版权

* **源码、规范文档与程序本体**：本仓库代码与文档采用 [**PolyForm Noncommercial License 1.0.0**](LICENSE) 授权发布。
  * **允许**：个人免费使用、学习研究、以及**纯粹非商业用途**的修改、集成与再分发。
  * **强制要求**：任何基于本软件或其部分代码/文档的分发、修改、衍生工具或集成项目，**必须保留原许可证全文/链接及下方的 `Required Notice` 版权声明**，不得去除原作者署名或擅自改换为其他许可证。
  * **禁止**：**严禁任何商业用途**（包括但不限于收费售卖、打包倒卖、付费墙分发、嵌入任何商业软件或盈利项目）。
* **Spec v2 架构兼容与第三方工具署名要求**：
  * **皮肤创作者**：可完全自由、免费地遵循 Spec v2 规范制作并分发个人皮肤包。
  * **第三方启动器 / 管理器 / 打包器 / 可视化工作台**：若兼容 **Limbus Skin Spec v2** 规范或基于本目录与清单架构进行二次开发，**请在软件界面、关于页、项目 README 及发布说明中明确标明采用/兼容了由 `skadi00147` 设计的 `Limbus Skin Spec v2` 规范，并附带原始仓库链接 `https://github.com/skadi00147/LimbusSkinManager`**，不得隐匿架构来源或将其包装为自研原创架构。
* **免责声明**：本工具为非官方社区作品，与 Project Moon（月亮计划）无任何关联；本仓库与发行包均**不包含任何官方游戏资产**。

```text
Required Notice: Copyright (c) 2026-2027 skadi00147 (https://github.com/skadi00147/LimbusSkinManager)
```
