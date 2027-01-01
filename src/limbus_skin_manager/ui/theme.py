"""Mephistopheles Archive theme palette, DPI scaling helpers, and button factories."""

from __future__ import annotations

import ctypes
import sys
import tkinter as tk
from tkinter import ttk
from typing import Any, Callable

BG_ABYSS = "#0E0D0D"
BG_PANEL = "#171514"
BG_CARD = "#201D1B"
BG_CARD_SEL = "#27211C"
BG_INPUT = "#121010"

GOLD_PRIMARY = "#C8A252"
GOLD_BRIGHT = "#EAD196"
GOLD_DIM = "#6F592E"
BORDER_DARK = "#312B27"

CRIMSON_PRIMARY = "#8C1D22"
CRIMSON_HOVER = "#AE252B"
CRIMSON_DARK = "#4A1115"

PARCHMENT = "#EDE3D0"
ASH_GRAY = "#A29889"
SMOKE_MUTED = "#6E665B"

STATE_CLEAN_BG = "#162A1F"
STATE_CLEAN_FG = "#8AD4A3"
STATE_WARN_BG = "#3A240E"
STATE_WARN_FG = "#F0BA5E"
STATE_ERR_BG = "#461517"
STATE_ERR_FG = "#F6A1A5"

FONT_FAMILY = "Microsoft YaHei UI"
FONT_MONO = "Consolas"


def enable_windows_dpi_awareness() -> None:
    """Enable DPI awareness on Windows before creating the Tk root window."""
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def compute_dpi_scale(root: tk.Tk) -> float:
    """Return DPI scale ratio relative to 96 DPI, clamped to [1.0, 2.25]."""
    try:
        dpi = float(root.winfo_fpixels("1i"))
        ratio = dpi / 96.0
        return max(1.0, min(2.25, ratio))
    except Exception:
        return 1.0


def scaled(px: int, scale: float) -> int:
    """Scale pixel geometry value by the active DPI ratio."""
    return max(1, int(round(px * scale)))


def configure_ttk_styles(scale: float) -> None:
    """Configure custom Mephistopheles ttk styles."""
    style = ttk.Style()
    try:
        style.theme_use("clam")
    except Exception:
        pass
    style.configure(
        "LCB.Horizontal.TProgressbar",
        troughcolor=BG_INPUT,
        background=GOLD_PRIMARY,
        bordercolor=GOLD_DIM,
        lightcolor=GOLD_BRIGHT,
        darkcolor=GOLD_DIM,
        thickness=scaled(7, scale),
    )
    style.configure(
        "LCB.Vertical.TScrollbar",
        background=BG_CARD,
        troughcolor=BG_PANEL,
        bordercolor=BORDER_DARK,
        arrowcolor=GOLD_PRIMARY,
    )


def make_iron_btn(
    parent: tk.Widget,
    text: str,
    command: Callable[[], Any],
    *,
    scale: float = 1.0,
    font_size: int = 8,
) -> tk.Button:
    return tk.Button(
        parent,
        text=text,
        font=(FONT_FAMILY, font_size),
        bg="#25211F",
        fg=PARCHMENT,
        activebackground="#352F2B",
        activeforeground=GOLD_BRIGHT,
        disabledforeground=SMOKE_MUTED,
        highlightbackground=BORDER_DARK,
        highlightthickness=1,
        relief=tk.FLAT,
        cursor="hand2",
        padx=scaled(9, scale),
        pady=scaled(3, scale),
        command=command,
    )


def make_gold_btn(
    parent: tk.Widget,
    text: str,
    command: Callable[[], Any],
    *,
    scale: float = 1.0,
    font_size: int = 8,
) -> tk.Button:
    return tk.Button(
        parent,
        text=text,
        font=(FONT_FAMILY, font_size, "bold"),
        bg="#2C2217",
        fg=GOLD_BRIGHT,
        activebackground="#3D2E1C",
        activeforeground=PARCHMENT,
        disabledforeground=SMOKE_MUTED,
        highlightbackground=GOLD_PRIMARY,
        highlightthickness=1,
        relief=tk.FLAT,
        cursor="hand2",
        padx=scaled(10, scale),
        pady=scaled(3, scale),
        command=command,
    )


def make_crimson_btn(
    parent: tk.Widget,
    text: str,
    command: Callable[[], Any],
    *,
    scale: float = 1.0,
    font_size: int = 11,
) -> tk.Button:
    return tk.Button(
        parent,
        text=text,
        font=(FONT_FAMILY, font_size, "bold"),
        bg=CRIMSON_PRIMARY,
        fg=PARCHMENT,
        activebackground=CRIMSON_HOVER,
        activeforeground=GOLD_BRIGHT,
        disabledforeground=SMOKE_MUTED,
        relief=tk.FLAT,
        cursor="hand2",
        padx=scaled(20, scale),
        pady=scaled(9, scale),
        command=command,
    )
