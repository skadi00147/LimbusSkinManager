"""Collapsible execution log drawer positioned above the anchored footer."""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from ..theme import BG_INPUT, FONT_MONO, GOLD_BRIGHT, GOLD_DIM, scaled


class LogDrawer(tk.Frame):
    """Collapsible log drawer that only borrows space from the middle list."""

    def __init__(self, parent: tk.Widget, *, scale: float) -> None:
        super().__init__(parent, bg=BG_INPUT, highlightbackground=GOLD_DIM, highlightthickness=1)
        self.scale = scale
        self.visible = False

        self.log_text = tk.Text(
            self,
            height=7,
            bg=BG_INPUT,
            fg="#D6CFC2",
            insertbackground=GOLD_BRIGHT,
            font=(FONT_MONO, 8),
            relief=tk.FLAT,
            padx=scaled(8, scale),
            pady=scaled(6, scale),
            wrap=tk.WORD,
            state=tk.DISABLED,
        )
        sb = ttk.Scrollbar(
            self, orient="vertical", command=self.log_text.yview, style="LCB.Vertical.TScrollbar"
        )
        self.log_text.configure(yscrollcommand=sb.set)
        self.log_text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        sb.pack(side=tk.RIGHT, fill=tk.Y)

    def append(self, message: str) -> None:
        self.log_text.configure(state=tk.NORMAL)
        self.log_text.insert(tk.END, message.rstrip() + "\n")
        self.log_text.see(tk.END)
        self.log_text.configure(state=tk.DISABLED)

    def get_text(self) -> str:
        return self.log_text.get("1.0", tk.END).strip()

    def set_visible(self, visible: bool, *, before_widget: tk.Widget) -> None:
        if visible and not self.visible:
            self.pack(side=tk.BOTTOM, fill=tk.X, pady=(scaled(6, self.scale), 0), before=before_widget)
            self.visible = True
        elif not visible and self.visible:
            self.pack_forget()
            self.visible = False
