"""Bottom-anchored execution bar (never clipped on HiDPI or compact windows)."""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Callable

from ..theme import (
    ASH_GRAY,
    BG_ABYSS,
    FONT_FAMILY,
    GOLD_BRIGHT,
    GOLD_DIM,
    GOLD_PRIMARY,
    PARCHMENT,
    SMOKE_MUTED,
    make_crimson_btn,
    make_iron_btn,
    scaled,
)


class ActionFooter(tk.Frame):
    """Anchored footer containing status row, progress bar, and primary apply/revert buttons."""

    def __init__(
        self,
        parent: tk.Widget,
        *,
        scale: float,
        on_apply: Callable[[], None],
        on_revert: Callable[[], None],
        on_toggle_log: Callable[[], None],
        on_copy_log: Callable[[], None],
        on_export_diag: Callable[[], None],
        on_show_help: Callable[[], None],
        on_open_rescue: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(parent, bg=BG_ABYSS)
        self.scale = scale

        prog_row = tk.Frame(self, bg=BG_ABYSS)
        prog_row.pack(fill=tk.X, pady=(0, scaled(6, scale)))
        prog_row.columnconfigure(0, weight=1, minsize=scaled(160, scale))
        prog_row.columnconfigure(1, weight=0)

        self.progress_lbl = tk.Label(
            prog_row,
            text="准备就绪。请确认游戏已关闭后再执行应用或还原。",
            font=(FONT_FAMILY, 9),
            bg=BG_ABYSS,
            fg=ASH_GRAY,
            anchor="w",
            justify=tk.LEFT,
        )
        self.progress_lbl.grid(row=0, column=0, sticky="ew", padx=(0, scaled(8, scale)))

        util_btns = tk.Frame(prog_row, bg=BG_ABYSS)
        util_btns.grid(row=0, column=1, sticky="e")

        self.btn_rescue = make_iron_btn(
            util_btns,
            "环境急救箱",
            on_open_rescue or (lambda: None),
            scale=scale,
        )
        self.btn_rescue.pack(side=tk.LEFT)

        self.btn_help = make_iron_btn(util_btns, "使用须知", on_show_help, scale=scale)
        self.btn_help.pack(side=tk.LEFT, padx=(scaled(5, scale), 0))

        self.btn_copy_log = make_iron_btn(util_btns, "复制脱敏日志", on_copy_log, scale=scale)
        self.btn_copy_log.pack(side=tk.LEFT, padx=(scaled(5, scale), 0))

        self.btn_export_diag = make_iron_btn(util_btns, "导出诊断包", on_export_diag, scale=scale)
        self.btn_export_diag.pack(side=tk.LEFT, padx=(scaled(5, scale), 0))

        self.btn_toggle_log = make_iron_btn(util_btns, "展开详情日志", on_toggle_log, scale=scale)
        self.btn_toggle_log.pack(side=tk.LEFT, padx=(scaled(5, scale), 0))

        prog_row.bind("<Configure>", self._on_prog_resize)

        self.progressbar = ttk.Progressbar(
            self, mode="determinate", maximum=100, style="LCB.Horizontal.TProgressbar"
        )
        self.progressbar.pack(fill=tk.X, pady=(0, scaled(8, scale)))

        btn_row = tk.Frame(self, bg=BG_ABYSS)
        btn_row.pack(fill=tk.X)
        btn_row.columnconfigure(0, weight=1)
        btn_row.columnconfigure(1, weight=0)

        install_wrap = tk.Frame(btn_row, bg=GOLD_PRIMARY, padx=1, pady=1)
        install_wrap.grid(row=0, column=0, sticky="ew", padx=(0, scaled(10, scale)))
        self.btn_install = make_crimson_btn(install_wrap, "应用已选皮肤", on_apply, scale=scale)
        self.btn_install.pack(fill=tk.BOTH, expand=True)

        revert_wrap = tk.Frame(btn_row, bg=GOLD_DIM, padx=1, pady=1)
        revert_wrap.grid(row=0, column=1, sticky="e")
        self.btn_revert = tk.Button(
            revert_wrap,
            text="一键还原原版",
            font=(FONT_FAMILY, 11, "bold"),
            bg="#262220",
            fg=GOLD_BRIGHT,
            activebackground="#352E2A",
            activeforeground=PARCHMENT,
            disabledforeground=SMOKE_MUTED,
            relief=tk.FLAT,
            cursor="hand2",
            padx=scaled(22, scale),
            pady=scaled(9, scale),
            command=on_revert,
        )
        self.btn_revert.pack(fill=tk.BOTH, expand=True)

    def _on_prog_resize(self, _event: tk.Event) -> None:
        w = max(140, self.progress_lbl.winfo_width() - 4)
        self.progress_lbl.configure(wraplength=w)

    def set_status(self, text: str, fg: str = ASH_GRAY) -> None:
        self.progress_lbl.configure(text=text, fg=fg)

    def set_progress(self, value: float | None = None, indeterminate: bool = False) -> None:
        if indeterminate:
            self.progressbar.configure(mode="indeterminate")
            self.progressbar.start(12)
        else:
            self.progressbar.stop()
            self.progressbar.configure(mode="determinate", value=0 if value is None else max(0.0, min(100.0, value)))

    def set_busy(self, busy: bool) -> None:
        state = tk.DISABLED if busy else tk.NORMAL
        self.btn_install.configure(state=state)
        self.btn_revert.configure(state=state)
        self.btn_export_diag.configure(state=state)
        self.btn_rescue.configure(state=state)

    def set_log_toggle_text(self, expanded: bool) -> None:
        self.btn_toggle_log.configure(text="收起详情日志" if expanded else "展开详情日志")
