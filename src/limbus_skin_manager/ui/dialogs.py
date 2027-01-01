"""Dialogs for LimbusSkinManager GUI."""

from __future__ import annotations

import re
import tkinter as tk
import webbrowser
from pathlib import Path
from tkinter import filedialog, messagebox
from typing import Any, Callable

from ..packages import ImportSummary, PackageClassification
from ..runtime import UpdateCheckResult, UpdateReleaseInfo
from .theme import (
    ASH_GRAY,
    BG_ABYSS,
    BG_CARD,
    BG_INPUT,
    BG_PANEL,
    BORDER_DARK,
    CRIMSON_DARK,
    FONT_FAMILY,
    FONT_MONO,
    GOLD_BRIGHT,
    GOLD_DIM,
    GOLD_PRIMARY,
    PARCHMENT,
    STATE_CLEAN_FG,
    STATE_WARN_FG,
    make_crimson_btn,
    make_gold_btn,
    make_iron_btn,
    scaled,
)


def ask_game_root_dir(parent: tk.Widget | None = None) -> Path | None:
    chosen = filedialog.askdirectory(
        parent=parent,
        title="请选择《边狱公司》游戏根目录（内含 LimbusCompany_Data）",
    )
    if not chosen:
        return None
    p = Path(chosen)
    if not (p / "LimbusCompany_Data").is_dir():
        messagebox.showwarning(
            "目录不对",
            f"所选文件夹下没有找到 LimbusCompany_Data：\n{p}\n\n"
            "请选择 Steam 安装目录下的「Limbus Company」主文件夹。",
            parent=parent,
        )
        return None
    return p


def ask_import_zip_paths(parent: tk.Widget | None = None) -> list[Path]:
    paths = filedialog.askopenfilenames(
        parent=parent,
        title="选择皮肤压缩包（支持多选 .zip，兼容旧版带脚本包）",
        filetypes=[("皮肤压缩包", "*.zip"), ("所有文件", "*.*")],
    )
    return [Path(p) for p in paths]


def ask_import_folder_path(parent: tk.Widget | None = None) -> Path | None:
    chosen = filedialog.askdirectory(
        parent=parent,
        title="选择已解压的皮肤文件夹（包含 mod.json 或 mods/）",
    )
    return Path(chosen) if chosen else None


def ask_export_diag_path(default_name: str, parent: tk.Widget | None = None) -> Path | None:
    chosen = filedialog.asksaveasfilename(
        parent=parent,
        title="导出脱敏诊断包 (.zip)",
        defaultextension=".zip",
        initialfile=default_name,
        filetypes=[("诊断压缩包", "*.zip")],
    )
    return Path(chosen) if chosen else None


def show_help_dialog(parent: tk.Widget | None = None) -> None:
    messagebox.showinfo(
        "Limbus 皮肤管理器 · 使用与更新须知",
        "【本工具只做一件事】\n"
        "纯本地管理、校验与无损替换 Steam 官服皮肤（零插件、不改 Steam 启动项、不与零协工具箱冲突）。\n\n"
        "【3 步轻松上手】\n"
        "1. 点击【+ 导入皮肤包(.zip)】导入新旧版本标准皮肤包（自动跳过旧版脚本与 .cmd）。\n"
        "2. 若某皮肤提示「需进游戏看图鉴」，打开游戏在图鉴/编队看一眼该人格再退出游戏（状态会自动刷新）。\n"
        "3. 勾选想要的角色与开关，点击【应用已选皮肤】即可；若皮肤仅改一破立绘，进游戏请切回「一破」查看。\n\n"
        "【游戏更新与洗白恢复】\n"
        "• 请长期保留本管理器文件夹，官方原版备份安全保存在 .state 目录中。\n"
        "• 游戏更新或校验资源后若顶部提示「已被洗白」，直接点【一键重刷已选皮肤】即可一键恢复！",
        parent=parent,
    )


def format_import_report(
    summaries: list[ImportSummary],
    rejected: list[tuple[str, PackageClassification]],
    other_errors: list[str],
) -> tuple[str, str, str]:
    """Build (level, title, body) for import feedback dialog."""
    lines: list[str] = []
    warnings: list[str] = []

    total_mods: list[str] = []
    total_wavs = 0
    for s in summaries:
        total_mods.extend(s.imported_mods)
        total_wavs += s.imported_wavs
        for w in s.warnings:
            if w not in warnings:
                warnings.append(w)

    if total_mods or total_wavs > 0:
        lines.append(f"成功导入 {len(total_mods)} 套皮肤，附加语音 {total_wavs} 条。")
        if total_mods:
            lines.append("导入皮肤：" + "、".join(total_mods))
    if warnings:
        lines.append("")
        lines.append("【提示】")
        lines.extend(f"• {w}" for w in warnings)

    if rejected:
        lines.append("")
        lines.append("【以下压缩包/目录未导入（已识别包形态）】")
        for name, cls in rejected:
            lines.append(f"• {name} -> [{cls.title}]")
            lines.append(f"  {cls.detail}")

    if other_errors:
        lines.append("")
        lines.append("【导入异常】")
        lines.extend(f"• {err}" for err in other_errors)

    if rejected or other_errors:
        if total_mods or total_wavs > 0:
            return ("warning", "部分皮肤包导入完成", "\n".join(lines).strip())
        return ("warning", "未能导入所选皮肤包", "\n".join(lines).strip())

    return ("info", "导入完成", "\n".join(lines).strip())


def show_feedback_dialog(level: str, title: str, message: str, parent: tk.Widget | None = None) -> None:
    if level == "error":
        messagebox.showerror(title, message, parent=parent)
    elif level == "warning":
        messagebox.showwarning(title, message, parent=parent)
    else:
        messagebox.showinfo(title, message, parent=parent)


def show_update_dialog(
    parent: tk.Widget,
    check_result: UpdateCheckResult,
    *,
    scale: float = 1.0,
    on_start_incremental: Callable[[UpdateReleaseInfo], None],
) -> None:
    """Modal update dialog supporting one-click incremental source update or full zip link."""
    rel = check_result.release
    if rel is None or not check_result.has_update:
        messagebox.showinfo(
            "检查更新",
            f"当前已是最新版本（v{check_result.current_version}），无需更新。",
            parent=parent,
        )
        return

    win = tk.Toplevel(parent)
    win.title(f"发现新版本 v{rel.version}")
    win.configure(bg=BG_ABYSS)
    win.transient(parent)
    win.grab_set()
    w, h = scaled(520, scale), scaled(390, scale)
    win.minsize(scaled(440, scale), scaled(320, scale))
    win.geometry(f"{w}x{h}")

    body = tk.Frame(win, bg=BG_ABYSS, padx=scaled(16, scale), pady=scaled(14, scale))
    body.pack(fill=tk.BOTH, expand=True)

    tk.Label(
        body,
        text=f"★ 发现新版本：v{check_result.current_version}  →  v{rel.version}",
        font=(FONT_FAMILY, 12, "bold"),
        bg=BG_ABYSS,
        fg=GOLD_BRIGHT,
        anchor="w",
    ).pack(fill=tk.X)

    size_hint = f" · 增量包约 {max(1, rel.patch_size_bytes // 1024)} KB" if rel.patch_size_bytes else ""
    mode_hint = (
        f"支持一键原位增量更新{size_hint}（自动保留已导入皮肤、配置与 .state 原版备份，带 SHA-256 校验与失败回滚）。"
        if check_result.can_incremental
        else "本次更新需要完整便携包（或当前为非常规目录布局），请点击下方按钮前往发布页下载完整压缩包。"
    )
    tk.Label(
        body,
        text=mode_hint,
        font=(FONT_FAMILY, 9),
        bg=BG_ABYSS,
        fg=STATE_CLEAN_FG if check_result.can_incremental else STATE_WARN_FG,
        anchor="w",
        justify=tk.LEFT,
        wraplength=scaled(480, scale),
    ).pack(fill=tk.X, pady=(scaled(6, scale), scaled(10, scale)))

    log_card = tk.Frame(
        body,
        bg=BG_PANEL,
        highlightbackground=GOLD_DIM,
        highlightthickness=1,
        padx=scaled(10, scale),
        pady=scaled(8, scale),
    )
    log_card.pack(fill=tk.BOTH, expand=True)
    tk.Label(
        log_card,
        text="更新内容",
        font=(FONT_FAMILY, 9, "bold"),
        bg=BG_PANEL,
        fg=GOLD_PRIMARY,
        anchor="w",
    ).pack(fill=tk.X, pady=(0, 4))

    txt = tk.Text(
        log_card,
        font=(FONT_FAMILY, 9),
        bg=BG_INPUT,
        fg=PARCHMENT,
        relief=tk.FLAT,
        wrap=tk.WORD,
        height=8,
        padx=8,
        pady=6,
    )
    txt.insert("1.0", rel.changelog or f"LimbusSkinManager v{rel.version} 维护与功能升级。")
    txt.configure(state=tk.DISABLED)
    txt.pack(fill=tk.BOTH, expand=True)

    btn_row = tk.Frame(body, bg=BG_ABYSS)
    btn_row.pack(fill=tk.X, pady=(scaled(12, scale), 0))

    if check_result.can_incremental:
        def _do_update() -> None:
            win.destroy()
            on_start_incremental(rel)

        make_gold_btn(btn_row, f"立即增量更新至 v{rel.version}", _do_update, scale=scale).pack(side=tk.LEFT)

    if rel.full_zip_url:
        make_iron_btn(
            btn_row,
            "打开发布页手动下载",
            lambda: webbrowser.open(rel.full_zip_url),
            scale=scale,
        ).pack(side=tk.LEFT, padx=(scaled(8, scale) if check_result.can_incremental else 0, 0))

    make_iron_btn(btn_row, "稍后再说", win.destroy, scale=scale).pack(side=tk.RIGHT)


def show_rescue_toolkit_dialog(
    parent: tk.Widget,
    *,
    scale: float,
    core_mods: list[dict[str, Any]],
    lang_summary: str,
    on_purge_pids: Callable[[list[int]], None],
    on_reset_lang: Callable[[], None],
) -> None:
    """Built-in Rescue Toolkit dialog for targeted Unity cache purge and LLC_zh-CN reset."""
    win = tk.Toplevel(parent)
    win.title("环境急救箱 · 精准清缓存 / 重置零协汉化")
    win.configure(bg=BG_ABYSS)
    win.transient(parent)
    win.grab_set()
    w, h = scaled(560, scale), scaled(500, scale)
    win.minsize(scaled(480, scale), scaled(420, scale))
    win.geometry(f"{w}x{h}")

    body = tk.Frame(win, bg=BG_ABYSS, padx=scaled(16, scale), pady=scaled(12, scale))
    body.pack(fill=tk.BOTH, expand=True)

    tk.Label(
        body,
        text="◆ 环境急救箱（替代手工命令行，安全精准修复脏缓存与损坏汉化）",
        font=(FONT_FAMILY, 10, "bold"),
        bg=BG_ABYSS,
        fg=GOLD_BRIGHT,
        anchor="w",
    ).pack(fill=tk.X, pady=(0, scaled(8, scale)))

    # Section 1: Targeted Personality Unity Cache Purge
    sec1 = tk.Frame(
        body,
        bg=BG_PANEL,
        highlightbackground=GOLD_DIM,
        highlightthickness=1,
        padx=scaled(12, scale),
        pady=scaled(10, scale),
    )
    sec1.pack(fill=tk.BOTH, expand=True, pady=(0, scaled(10, scale)))

    tk.Label(
        sec1,
        text="1. 精准清理指定角色的 Unity 脏缓存（仅删目标 32 位哈希目录，不伤其他缓存）",
        font=(FONT_FAMILY, 9, "bold"),
        bg=BG_PANEL,
        fg=GOLD_PRIMARY,
        anchor="w",
    ).pack(fill=tk.X)
    tk.Label(
        sec1,
        text="适用场景：旧版管理器/一键包未还原导致报「拒绝将疑似脏缓存作为原版备份」或立绘残留。\n清理后打开游戏在图鉴看一眼对应角色即可重下纯净原版。",
        font=(FONT_FAMILY, 8),
        bg=BG_PANEL,
        fg=ASH_GRAY,
        anchor="w",
        justify=tk.LEFT,
        wraplength=scaled(500, scale),
    ).pack(fill=tk.X, pady=(3, scaled(6, scale)))

    pid_vars: dict[int, tk.BooleanVar] = {}
    if core_mods:
        list_wrap = tk.Frame(sec1, bg=BG_INPUT, highlightbackground=BORDER_DARK, highlightthickness=1)
        list_wrap.pack(fill=tk.BOTH, expand=True, pady=(0, scaled(6, scale)))
        canvas = tk.Canvas(list_wrap, bg=BG_INPUT, highlightthickness=0, height=scaled(140, scale))
        sb = tk.Scrollbar(list_wrap, orient="vertical", command=canvas.yview)
        inner = tk.Frame(canvas, bg=BG_INPUT)
        inner.bind("<Configure>", lambda _e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.create_window((0, 0), window=inner, anchor="nw")
        canvas.configure(yscrollcommand=sb.set)
        canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        sb.pack(side=tk.RIGHT, fill=tk.Y)

        seen_pids: set[int] = set()
        for m in core_mods:
            pid = int(m.get("pid") or 0)
            if pid <= 0 or pid in seen_pids:
                continue
            seen_pids.add(pid)
            v = tk.BooleanVar(value=False)
            pid_vars[pid] = v
            name = str(m.get("name") or m.get("dir_name") or pid)
            tk.Checkbutton(
                inner,
                text=f"#{pid}  {name}",
                variable=v,
                font=(FONT_FAMILY, 9),
                bg=BG_INPUT,
                fg=PARCHMENT,
                selectcolor=BG_CARD,
                activebackground=BG_INPUT,
                activeforeground=GOLD_BRIGHT,
                anchor="w",
            ).pack(fill=tk.X, padx=6, pady=1)

    manual_row = tk.Frame(sec1, bg=BG_PANEL)
    manual_row.pack(fill=tk.X, pady=(0, scaled(6, scale)))
    tk.Label(
        manual_row,
        text="手动补充 PID（空格/逗号分隔，如 10415 11116）：",
        font=(FONT_FAMILY, 8),
        bg=BG_PANEL,
        fg=ASH_GRAY,
    ).pack(side=tk.LEFT)
    manual_pid_var = tk.StringVar(value="")
    tk.Entry(
        manual_row,
        textvariable=manual_pid_var,
        font=(FONT_MONO, 9),
        bg=BG_INPUT,
        fg=PARCHMENT,
        insertbackground=GOLD_BRIGHT,
        relief=tk.FLAT,
        highlightbackground=BORDER_DARK,
        highlightcolor=GOLD_PRIMARY,
        highlightthickness=1,
    ).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(6, 0), ipady=2)

    def _do_purge() -> None:
        chosen = {pid for pid, var in pid_vars.items() if var.get()}
        raw_manual = manual_pid_var.get().strip()
        if raw_manual:
            for tok in re.findall(r"\d{5}", raw_manual):
                chosen.add(int(tok))
        if not chosen:
            messagebox.showwarning("未选择角色", "请先勾选至少一个角色，或在输入框填入 5 位人格编号（如 10415）。", parent=win)
            return
        pids_sorted = sorted(chosen)
        if not messagebox.askyesno(
            "确认精准清理角色缓存",
            f"即将精确删除以下人格的本地 Unity 缓存目录：\n{', '.join(str(p) for p in pids_sorted)}\n\n"
            "• 不会影响其他角色缓存与游戏本体；\n"
            "• 清理后启动游戏进图鉴看一眼对应角色即可自动重下纯净原版。\n\n确定继续？",
            parent=win,
        ):
            return
        win.destroy()
        on_purge_pids(pids_sorted)

    make_gold_btn(sec1, "精准清理选中角色缓存", _do_purge, scale=scale).pack(anchor="e")

    # Section 2: Reset LLC_zh-CN Localization Directory
    sec2 = tk.Frame(
        body,
        bg=BG_PANEL,
        highlightbackground=GOLD_DIM,
        highlightthickness=1,
        padx=scaled(12, scale),
        pady=scaled(10, scale),
    )
    sec2.pack(fill=tk.X, pady=(0, scaled(10, scale)))

    tk.Label(
        sec2,
        text="2. 一键重置零协汉化目录（修复 JSON 语法损坏 / 覆盖安装无效）",
        font=(FONT_FAMILY, 9, "bold"),
        bg=BG_PANEL,
        fg=GOLD_PRIMARY,
        anchor="w",
    ).pack(fill=tk.X)
    tk.Label(
        sec2,
        text=f"当前状态：{lang_summary}\n若应用时提示「零协汉化 JSON 语法损坏」或零协工具箱点覆盖不生效，点下方重置后重装纯净最新版零协汉化即可。",
        font=(FONT_FAMILY, 8),
        bg=BG_PANEL,
        fg=ASH_GRAY,
        anchor="w",
        justify=tk.LEFT,
        wraplength=scaled(500, scale),
    ).pack(fill=tk.X, pady=(3, scaled(8, scale)))

    def _do_reset_lang() -> None:
        if not messagebox.askyesno(
            "确认重置零协汉化目录",
            "即将删除游戏目录 LimbusCompany_Data/Lang/ 下当前激活的零协汉化子目录（如 LLC_zh-CN），\n"
            "并清理管理器账本中对应的旧汉化记录。\n\n"
            "重置后请打开【零协汉化工具箱】重新安装一次最新版纯净汉化，再回来应用皮肤。\n确定继续？",
            parent=win,
        ):
            return
        win.destroy()
        on_reset_lang()

    make_crimson_btn(sec2, "一键重置零协汉化目录", _do_reset_lang, scale=scale).pack(anchor="e")

    make_iron_btn(body, "关闭", win.destroy, scale=scale).pack(anchor="e")
