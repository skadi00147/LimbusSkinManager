# Limbus Skin Spec v2 极简皮肤包模板

本目录提供两套**可直接复制修改并通过 `LimbusSkinManager` 安检验证**的最小 Spec v2 纯资产模板：

1. **[`single_skin/`](minimal_spec_v2/single_skin/)** — **单皮肤紧凑包（最推荐）**  
   适合单个角色/单人格皮肤：根目录直接放 `manifest.json`，无需外层 `pack.json`。
2. **[`multi_skin_pack/`](minimal_spec_v2/multi_skin_pack/)** — **多皮肤合集包**  
   适合系列套皮或连携搭档合集：根目录放 `pack.json`，各皮肤分别放于 `skins/<skin_id>/`。

---

## 3 分钟快速制作你的第一个皮肤包

1. 复制 `minimal_spec_v2/single_skin/` 到任意新文件夹（例如 `my_first_skin/`）。
2. 打开 `manifest.json`，修改以下 4 处基础信息：
   * `skin_id`：你的皮肤英文唯一标识（如 `"10512_my_skin"`）
   * `meta.display_name` / `meta.author` / `meta.character_label`
   * `target.personality_id`：替换为你目标人格的 5 位官服 PID（如 `10512`）
   * `locale.skill_names`：按需改成目标人格的真实技能 ID，不需要改名时可直接删掉该字段
3. 按需放入你的自制素材（没用到的目录不必创建）：
   * 换立绘 → 新建 `assets/illust/`，放入与原版贴图同名的 `.png`
   * 换战斗小人 → 新建 `assets/sd_frames/`，放入与目标帧同名的透明背景 `.png`
   * 换语音 → 新建 `voice/`，放入与原版事件同名的 16-bit PCM `.wav`
   * 改台词/人格标题 → 编辑 `locale/exclusive/` 下的增量 `.json`
4. 将文件夹打包为 `.zip`（或直接用 CLI 检验），使用 [`LimbusSkinManager`](../README.md) 导入并勾选应用！

---

## 命令行快速验货

在项目根目录运行以下命令即可检验模板或你的自定义包是否 100% 符合 Spec v2：

```powershell
limbus-skin-manager inspect .\templates\minimal_spec_v2\single_skin
limbus-skin-manager inspect .\templates\minimal_spec_v2\multi_skin_pack
```

完整字段说明请参见 [**Spec v2 官方制作指南**](../docs/SPEC_V2_GUIDE.md)；如需让 AI 助手帮你自动查槽位、配参数和打包，请参见 [**AI Agent 创作者通用 Skill**](../docs/AI_AGENT_CREATOR_SKILL.md)。
