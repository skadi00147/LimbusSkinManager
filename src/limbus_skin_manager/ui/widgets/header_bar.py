"""Responsive top header, environment toolbar, and wash-recovery banner."""

from __future__ import annotations

import tkinter as tk
from typing import Callable

from ..theme import (
    ASH_GRAY,
    BG_ABYSS,
    BG_PANEL,
    CRIMSON_DARK,
    CRIMSON_HOVER,
    CRIMSON_PRIMARY,
    FONT_FAMILY,
    FONT_MONO,
    GOLD_BRIGHT,
    GOLD_DIM,
    GOLD_PRIMARY,
    PARCHMENT,
    STATE_CLEAN_BG,
    STATE_CLEAN_FG,
    STATE_ERR_BG,
    STATE_ERR_FG,
    STATE_WARN_BG,
    STATE_WARN_FG,
    make_gold_btn,
    make_iron_btn,
    scaled,
)


class HeaderBar(tk.Frame):
    """Top bar using grid columns so status text never overlaps right-side buttons."""

    def __init__(
        self,
        parent: tk.Widget,
        *,
        scale: float,
        on_browse_game_root: Callable[[], None],
        on_import_zips: Callable[[], None],
        on_import_folder: Callable[[], None],
        on_refresh: Callable[[], None],
        on_reapply_washed: Callable[[], None],
        on_check_update: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(parent, bg=BG_ABYSS)
        self.scale = scale
        self._has_new_update = False

        # 1. Title & Global Badge
        title_row = tk.Frame(self, bg=BG_ABYSS)
        title_row.pack(fill=tk.X, pady=(0, scaled(8, scale)))
        title_row.columnconfigure(1, weight=1)

        emblem = tk.Frame(
            title_row,
            bg=CRIMSON_DARK,
            highlightbackground=GOLD_PRIMARY,
            highlightthickness=1,
            padx=scaled(8, scale),
            pady=scaled(4, scale),
        )
        emblem.grid(row=0, column=0, padx=(0, scaled(12, scale)), sticky="w")
        tk.Label(
            emblem,
            text="LCB",
            font=(FONT_MONO, 11, "bold"),
            bg=CRIMSON_DARK,
            fg=GOLD_BRIGHT,
        ).pack()

        title_col = tk.Frame(title_row, bg=BG_ABYSS)
        title_col.grid(row=0, column=1, sticky="ew", padx=(0, scaled(10, scale)))
        tk.Label(
            title_col,
            text="Limbus 皮肤管理器",
            font=(FONT_FAMILY, 16, "bold"),
            bg=BG_ABYSS,
            fg=GOLD_BRIGHT,
            anchor="w",
        ).pack(anchor="w")
        tk.Label(
            title_col,
            text="MEPHISTOPHELES ARCHIVE  //  Steam 官服无损皮肤管理 · 事务回滚 · 零插件冲突",
            font=(FONT_FAMILY, 8),
            bg=BG_ABYSS,
            fg=ASH_GRAY,
            anchor="w",
        ).pack(anchor="w", pady=(1, 0))

        right_top = tk.Frame(title_row, bg=BG_ABYSS)
        right_top.grid(row=0, column=2, sticky="e")

        self.btn_update = make_iron_btn(
            right_top,
            "检查更新",
            on_check_update or (lambda: None),
            scale=scale,
        )
        self.btn_update.pack(side=tk.LEFT, padx=(0, scaled(8, scale)))

        self.state_badge = tk.Label(
            right_top,
            text="[ 正在检测环境... ]",
            font=(FONT_FAMILY, 9, "bold"),
            bg=BG_PANEL,
            fg=ASH_GRAY,
            highlightbackground=GOLD_DIM,
            highlightthickness=1,
            padx=scaled(10, scale),
            pady=scaled(5, scale),
        )
        self.state_badge.pack(side=tk.LEFT)

        tk.Frame(self, bg=GOLD_DIM, height=1).pack(fill=tk.X, pady=(0, scaled(8, scale)))

        # 2. Client & Import Toolbar Card (strict grid layout prevents overlap at all DPIs)
        env_card = tk.Frame(
            self,
            bg=BG_PANEL,
            highlightbackground=GOLD_DIM,
            highlightthickness=1,
            padx=scaled(12, scale),
            pady=scaled(9, scale),
        )
        env_card.pack(fill=tk.X)
        env_card.columnconfigure(1, weight=1, minsize=scaled(180, scale))
        env_card.columnconfigure(2, weight=0)

        # Row 0: Game root path
        tk.Label(
            env_card,
            text="游戏目录",
            font=(FONT_FAMILY, 9, "bold"),
            bg=BG_PANEL,
            fg=GOLD_PRIMARY,
            anchor="w",
        ).grid(row=0, column=0, sticky="w", padx=(0, scaled(10, scale)), pady=(0, scaled(6, scale)))

        self.game_path_lbl = tk.Label(
            env_card,
            text="自动探测中...",
            font=(FONT_FAMILY, 9),
            bg=BG_PANEL,
            fg=PARCHMENT,
            anchor="w",
            justify=tk.LEFT,
        )
        self.game_path_lbl.grid(row=0, column=1, sticky="ew", padx=(0, scaled(10, scale)), pady=(0, scaled(6, scale)))

        self.btn_browse = make_iron_btn(env_card, "更换目录", on_browse_game_root, scale=scale)
        self.btn_browse.grid(row=0, column=2, sticky="e", pady=(0, scaled(6, scale)))

        # Row 1: Client status + import buttons
        tk.Label(
            env_card,
            text="客户端状态",
            font=(FONT_FAMILY, 9, "bold"),
            bg=BG_PANEL,
            fg=GOLD_PRIMARY,
            anchor="nw",
        ).grid(row=1, column=0, sticky="nw", padx=(0, scaled(10, scale)), pady=(scaled(2, scale), 0))

        self.env_info_lbl = tk.Label(
            env_card,
            text="检测中...",
            font=(FONT_FAMILY, 9),
            bg=BG_PANEL,
            fg=ASH_GRAY,
            anchor="w",
            justify=tk.LEFT,
        )
        self.env_info_lbl.grid(row=1, column=1, sticky="ew", padx=(0, scaled(10, scale)))

        btn_group = tk.Frame(env_card, bg=BG_PANEL)
        btn_group.grid(row=1, column=2, sticky="e")

        self.btn_import_zip = make_gold_btn(btn_group, "+ 导入皮肤包(.zip)", on_import_zips, scale=scale)
        self.btn_import_zip.pack(side=tk.LEFT)

        self.btn_import_dir = make_iron_btn(btn_group, "导入文件夹", on_import_folder, scale=scale)
        self.btn_import_dir.pack(side=tk.LEFT, padx=(scaled(6, scale), 0))

        self.btn_refresh = make_iron_btn(btn_group, "刷新", on_refresh, scale=scale)
        self.btn_refresh.pack(side=tk.LEFT, padx=(scaled(6, scale), 0))

        # Bind wraplength dynamically to column width so text wraps cleanly instead of pushing buttons
        env_card.bind("<Configure>", self._on_env_card_resize)

        # 3. Optional Alert Banner (for WASHED_BY_GAME / WAL / Lang warnings)
        self.alert_banner = tk.Frame(
            self,
            bg=STATE_WARN_BG,
            highlightbackground=GOLD_PRIMARY,
            highlightthickness=1,
            padx=scaled(12, scale),
            pady=scaled(7, scale),
        )
        self.alert_banner.columnconfigure(0, weight=1, minsize=scaled(200, scale))
        self.alert_banner.columnconfigure(1, weight=0)

        self.alert_lbl = tk.Label(
            self.alert_banner,
            text="",
            font=(FONT_FAMILY, 9, "bold"),
            bg=STATE_WARN_BG,
            fg=STATE_WARN_FG,
            anchor="w",
            justify=tk.LEFT,
        )
        self.alert_lbl.grid(row=0, column=0, sticky="ew", padx=(0, scaled(10, scale)))

        self.btn_reapply = make_gold_btn(self.alert_banner, "一键重刷已选皮肤", on_reapply_washed, scale=scale)
        self.btn_reapply.grid(row=0, column=1, sticky="e")
        self.alert_banner.bind("<Configure>", self._on_alert_banner_resize)

    def _on_env_card_resize(self, _event: tk.Event) -> None:
        w1 = max(140, self.env_info_lbl.winfo_width() - 4)
        w0 = max(140, self.game_path_lbl.winfo_width() - 4)
        self.env_info_lbl.configure(wraplength=w1)
        self.game_path_lbl.configure(wraplength=w0)

    def _on_alert_banner_resize(self, _event: tk.Event) -> None:
        w_lbl = self.alert_lbl.winfo_width()
        if w_lbl > 60:
            self.alert_lbl.configure(wraplength=max(160, w_lbl - 6))
        else:
            w_ban = self.alert_banner.winfo_width()
            btn_w = self.btn_reapply.winfo_reqwidth() + scaled(40, self.scale)
            self.alert_lbl.configure(wraplength=max(160, w_ban - btn_w))

    def set_busy(self, busy: bool) -> None:
        state = tk.DISABLED if busy else tk.NORMAL
        for btn in (
            self.btn_browse,
            self.btn_import_zip,
            self.btn_import_dir,
            self.btn_refresh,
            self.btn_reapply,
            self.btn_update,
        ):
            btn.configure(state=state)

    def set_update_available(self, version: str | None) -> None:
        if version:
            self._has_new_update = True
            self.btn_update.configure(
                text=f"★ 发现新版 v{version}",
                bg=GOLD_PRIMARY,
                fg="#14110E",
                activebackground=GOLD_BRIGHT,
                activeforeground="#14110E",
                font=(FONT_FAMILY, 9, "bold"),
            )
        else:
            self._has_new_update = False
            self.btn_update.configure(
                text="检查更新",
                bg="#28231F",
                fg=PARCHMENT,
                activebackground="#362F29",
                activeforeground=GOLD_BRIGHT,
                font=(FONT_FAMILY, 9),
            )

    def update_badge(
        self,
        *,
        game_running: bool,
        integrity_label: str,
        is_modded: bool,
        is_washed: bool,
        warn_badge_text: str = "",
    ) -> None:
        if game_running:
            self.state_badge.configure(
                text="[ ▲ 游戏运行中 · 请先关闭 ]",
                bg=STATE_ERR_BG,
                fg=STATE_ERR_FG,
                highlightbackground=CRIMSON_HOVER,
            )
        elif is_washed or warn_badge_text:
            self.state_badge.configure(
                text=f"[ ! {warn_badge_text or '缓存已被官服校验洗白'} ]",
                bg=STATE_WARN_BG,
                fg=STATE_WARN_FG,
                highlightbackground=GOLD_PRIMARY,
            )
        elif is_modded:
            self.state_badge.configure(
                text=f"[ ◆ {integrity_label} ]",
                bg=CRIMSON_DARK,
                fg=GOLD_BRIGHT,
                highlightbackground=GOLD_PRIMARY,
            )
        else:
            self.state_badge.configure(
                text="[ ● 官方纯净原版 ]",
                bg=STATE_CLEAN_BG,
                fg=STATE_CLEAN_FG,
                highlightbackground="#2E6B47",
            )

    def update_client_info(
        self,
        *,
        game_root_ok: bool,
        game_root: str,
        lang_summary: str,
        cache_summary: str,
        game_running: bool,
    ) -> None:
        if game_root_ok:
            self.game_path_lbl.configure(text=f"{game_root}   [已识别]", fg=PARCHMENT)
        else:
            self.game_path_lbl.configure(
                text="未自动找到游戏目录（请点右侧【更换目录】选择 Steam 里的 Limbus Company 文件夹）",
                fg=STATE_ERR_FG,
            )
        proc_str = "进程: 运行中!" if game_running else "进程: 已关闭"
        self.env_info_lbl.configure(
            text=f"{lang_summary}   |   {cache_summary}   |   {proc_str}",
            fg=STATE_WARN_FG if game_running else ASH_GRAY,
        )

    def show_wash_banner(self, visible: bool, message: str = "", show_reapply_btn: bool = True) -> None:
        if visible and message:
            self.alert_lbl.configure(text=message)
            if show_reapply_btn:
                self.btn_reapply.grid(row=0, column=1, sticky="e")
            else:
                self.btn_reapply.grid_remove()
            self.alert_banner.pack(fill=tk.X, pady=(scaled(8, self.scale), 0))
        else:
            self.alert_banner.pack_forget()
