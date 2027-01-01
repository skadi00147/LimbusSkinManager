"""Scrollable identity skin dossier panel with Spec v2 badges, U1 notice, and shared-locale toggle."""

from __future__ import annotations

import tkinter as tk
from pathlib import Path
from tkinter import ttk
from typing import Any, Callable

from ..theme import (
    ASH_GRAY,
    BG_CARD,
    BG_CARD_SEL,
    BG_INPUT,
    BG_PANEL,
    BORDER_DARK,
    CRIMSON_DARK,
    CRIMSON_PRIMARY,
    FONT_FAMILY,
    FONT_MONO,
    GOLD_BRIGHT,
    GOLD_DIM,
    GOLD_PRIMARY,
    PARCHMENT,
    STATE_CLEAN_BG,
    STATE_CLEAN_FG,
    STATE_WARN_BG,
    STATE_WARN_FG,
    make_gold_btn,
    scaled,
)

# Soft display-name fallback ONLY when manifest has no readable custom name
_LEGACY_FALLBACK_NAMES: dict[str, str] = {
    "10316_momoi": "才羽桃井 · 楔子事务所收尾人（堂吉诃德）",
    "11017_midori": "才羽绿 · 楔子事务所收尾人（辛克莱）",
    "11116_arisu": "天童爱丽丝 · 楔子事务所代表（奥提斯）",
}


def load_mod_thumbnail(mod_dir: Path, size: tuple[int, int], *, preview_path: str = "") -> Any | None:
    candidates: list[Path] = []
    if preview_path:
        p = Path(preview_path)
        if p.is_file():
            candidates.append(p)
    if (mod_dir / "preview.png").is_file():
        candidates.append(mod_dir / "preview.png")
    for sub in ("assets/illust", "illust"):
        illust_dir = mod_dir / sub
        if illust_dir.is_dir():
            candidates.extend(sorted(illust_dir.glob("*_normal_profile.png"), key=lambda x: len(x.name)))
            candidates.extend(sorted(illust_dir.glob("*.png")))
    if not candidates:
        return None
    try:
        from PIL import Image, ImageOps, ImageTk

        with Image.open(candidates[0]) as im:
            im = im.convert("RGBA")
            thumb = ImageOps.fit(im, size, method=Image.Resampling.LANCZOS, centering=(0.5, 0.35))
            return ImageTk.PhotoImage(thumb)
    except Exception:
        return None


def resolve_mod_display_name(mod_entry: dict[str, Any]) -> str:
    """Prefer Spec v2 meta.display_name / manifest name; fall back softly for legacy dirs."""
    dname = str(mod_entry.get("dir_name") or "").strip()
    leaf = Path(dname).name
    raw_name = str(mod_entry.get("name") or "").strip()
    if raw_name and raw_name not in {dname, leaf}:
        return raw_name
    if leaf.lower() in _LEGACY_FALLBACK_NAMES:
        return _LEGACY_FALLBACK_NAMES[leaf.lower()]
    return raw_name or leaf or dname


class ModListPanel(tk.Frame):
    """Middle flexible dossier list + global apply option checkboxes."""

    def __init__(
        self,
        parent: tk.Widget,
        *,
        scale: float,
        on_import_zips: Callable[[], None],
        on_remove_mod: Callable[[str, str, bool], None],
    ) -> None:
        super().__init__(
            parent,
            bg=BG_PANEL,
            highlightbackground=GOLD_DIM,
            highlightthickness=1,
            padx=scaled(12, scale),
            pady=scaled(9, scale),
        )
        self.scale = scale
        self._on_import_zips = on_import_zips
        self._on_remove_mod = on_remove_mod

        self.mod_vars: dict[str, tk.BooleanVar] = {}
        self.mod_pid_map: dict[str, int] = {}
        self.mod_display_names: dict[str, str] = {}
        self.mod_search_index: dict[str, str] = {}
        self.card_order: list[str] = []
        self.card_widgets: dict[str, tuple[tk.Frame, tk.Frame]] = {}
        self.thumb_refs: list[Any] = []
        self.search_var = tk.StringVar(value="")
        self._no_match_lbl: tk.Label | None = None
        self._total_core_count = 0
        self._mutex_hint = ""

        self.opt_lang_var = tk.BooleanVar(value=True)
        self.opt_shared_locale_var = tk.BooleanVar(value=False)  # Default OFF for minimal intrusion
        self.opt_sync_var = tk.BooleanVar(value=True)
        self.opt_voice_var = tk.BooleanVar(value=True)
        self._voice_user_touched = False
        self._voice_visible = False

        head = tk.Frame(self, bg=BG_PANEL)
        head.pack(fill=tk.X, pady=(0, scaled(7, scale)))
        tk.Label(
            head,
            text="◆ 人格皮肤档案库（勾选本次需要应用的皮肤）",
            font=(FONT_FAMILY, 10, "bold"),
            bg=BG_PANEL,
            fg=GOLD_BRIGHT,
        ).pack(side=tk.LEFT)

        self.mods_hint_lbl = tk.Label(head, text="", font=(FONT_FAMILY, 8), bg=BG_PANEL, fg=ASH_GRAY)
        self.mods_hint_lbl.pack(side=tk.RIGHT)

        search_row = tk.Frame(self, bg=BG_PANEL)
        search_row.pack(fill=tk.X, pady=(0, scaled(6, scale)))
        tk.Label(
            search_row,
            text="筛选：",
            font=(FONT_FAMILY, 8),
            bg=BG_PANEL,
            fg=ASH_GRAY,
        ).pack(side=tk.LEFT)
        self.search_entry = tk.Entry(
            search_row,
            textvariable=self.search_var,
            font=(FONT_FAMILY, 9),
            bg=BG_INPUT,
            fg=PARCHMENT,
            insertbackground=GOLD_BRIGHT,
            relief=tk.FLAT,
            highlightbackground=BORDER_DARK,
            highlightcolor=GOLD_PRIMARY,
            highlightthickness=1,
        )
        self.search_entry.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(4, 4), ipady=2)
        self.btn_clear_search = tk.Button(
            search_row,
            text="清空",
            font=(FONT_FAMILY, 8),
            bg="#262220",
            fg=ASH_GRAY,
            activebackground="#352E2A",
            activeforeground=GOLD_BRIGHT,
            relief=tk.FLAT,
            cursor="hand2",
            padx=6,
            pady=1,
            command=lambda: self.search_var.set(""),
        )
        self.btn_clear_search.pack(side=tk.LEFT)
        self.search_var.trace_add("write", lambda *_a: self.apply_search_filter())

        canvas_wrap = tk.Frame(self, bg=BG_PANEL)
        canvas_wrap.pack(fill=tk.BOTH, expand=True)

        self.mods_canvas = tk.Canvas(canvas_wrap, bg=BG_PANEL, highlightthickness=0, bd=0, height=1)
        self.mods_scroll = ttk.Scrollbar(
            canvas_wrap, orient="vertical", command=self.mods_canvas.yview, style="LCB.Vertical.TScrollbar"
        )
        self.list_frame = tk.Frame(self.mods_canvas, bg=BG_PANEL)
        self.list_frame.bind(
            "<Configure>",
            lambda _e: self.mods_canvas.configure(scrollregion=self.mods_canvas.bbox("all")),
        )
        self._win_id = self.mods_canvas.create_window((0, 0), window=self.list_frame, anchor="nw")
        self.mods_canvas.bind(
            "<Configure>",
            lambda e: self.mods_canvas.itemconfigure(self._win_id, width=e.width),
        )
        self.mods_canvas.configure(yscrollcommand=self.mods_scroll.set)
        self.mods_canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self.mods_scroll.pack(side=tk.RIGHT, fill=tk.Y)

        self.mods_canvas.bind("<Enter>", lambda _e: self.mods_canvas.bind_all("<MouseWheel>", self._on_mousewheel))
        self.mods_canvas.bind("<Leave>", lambda _e: self.mods_canvas.unbind_all("<MouseWheel>"))

        tk.Frame(self, bg=BORDER_DARK, height=1).pack(fill=tk.X, pady=(scaled(7, scale), scaled(7, scale)))

        opts = tk.Frame(self, bg=BG_PANEL)
        opts.pack(fill=tk.X)

        self.chk_lang = tk.Checkbutton(
            opts,
            text="同时写入人格独占汉化文本（仅改写已选角色，不干扰零协工具箱）",
            variable=self.opt_lang_var,
            font=(FONT_FAMILY, 9),
            bg=BG_PANEL,
            fg=PARCHMENT,
            selectcolor=BG_INPUT,
            activebackground=BG_PANEL,
            activeforeground=GOLD_BRIGHT,
            anchor="w",
        )
        self.chk_lang.pack(fill=tk.X, pady=(0, 2))

        self.chk_shared_locale = tk.Checkbutton(
            opts,
            text="应用共享 Buff / 阵营文案（默认关 · 最小侵入，勾选后才修改共享词条表）",
            variable=self.opt_shared_locale_var,
            font=(FONT_FAMILY, 9),
            bg=BG_PANEL,
            fg=ASH_GRAY,
            selectcolor=BG_INPUT,
            activebackground=BG_PANEL,
            activeforeground=GOLD_BRIGHT,
            anchor="w",
        )
        self.chk_shared_locale.pack(fill=tk.X, pady=(0, 2))

        self.chk_sync = tk.Checkbutton(
            opts,
            text="自动同步队友连携画面（防止队友发动连携时闪回原皮）",
            variable=self.opt_sync_var,
            font=(FONT_FAMILY, 9),
            bg=BG_PANEL,
            fg=PARCHMENT,
            selectcolor=BG_INPUT,
            activebackground=BG_PANEL,
            activeforeground=GOLD_BRIGHT,
            anchor="w",
        )
        self.chk_sync.pack(fill=tk.X, pady=(0, 2))

        self.chk_voice = tk.Checkbutton(
            opts,
            text="同时注入官服角色语音（含防爆音限幅与 fmod 验尸 · 游戏更新前请先一键还原）",
            variable=self.opt_voice_var,
            font=(FONT_FAMILY, 9),
            bg=BG_PANEL,
            fg=GOLD_BRIGHT,
            selectcolor=BG_INPUT,
            activebackground=BG_PANEL,
            activeforeground=GOLD_BRIGHT,
            anchor="w",
            command=self._on_voice_toggle,
        )
        self.chk_voice.pack(fill=tk.X)

    def _on_voice_toggle(self) -> None:
        self._voice_user_touched = True

    def _on_mousewheel(self, event: tk.Event) -> None:
        self.mods_canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")

    def _on_mod_toggle(self, toggled_dir: str) -> None:
        self._mutex_hint = ""
        if toggled_dir in self.mod_vars and self.mod_vars[toggled_dir].get():
            pid = self.mod_pid_map.get(toggled_dir)
            if pid is not None:
                unchecked_names: list[str] = []
                for other_dir, other_pid in self.mod_pid_map.items():
                    if other_dir != toggled_dir and other_pid == pid and self.mod_vars[other_dir].get():
                        self.mod_vars[other_dir].set(False)
                        unchecked_names.append(self.mod_display_names.get(other_dir, other_dir))
                if unchecked_names:
                    self._mutex_hint = f"同人格 #{pid} 已自动取消「{unchecked_names[0]}」"
        self._refresh_card_highlights()
        self._update_count_hint()

    def apply_search_filter(self, query: str | None = None) -> int:
        """Filter visible mod cards by name / character / PID without losing hidden selections."""
        q = (self.search_var.get() if query is None else query).strip().lower()
        if not self.card_order:
            self._update_count_hint(visible_count=0)
            return 0
        tokens = [t for t in q.split() if t]
        visible = 0
        for dname in self.card_order:
            pair = self.card_widgets.get(dname)
            if pair is None:
                continue
            card, _stripe = pair
            card.pack_forget()
        for dname in self.card_order:
            pair = self.card_widgets.get(dname)
            if pair is None:
                continue
            card, _stripe = pair
            hay = self.mod_search_index.get(dname, "")
            if not tokens or all(tok in hay for tok in tokens):
                card.pack(fill=tk.X, pady=(0, scaled(6, self.scale)))
                visible += 1
        if self._no_match_lbl is not None:
            self._no_match_lbl.pack_forget()
            if visible == 0 and tokens:
                self._no_match_lbl.configure(text=f"未找到包含「{q}」的皮肤（已勾选的隐藏皮肤仍会保留勾选状态）")
                self._no_match_lbl.pack(fill=tk.X, pady=scaled(12, self.scale))
        self.mods_canvas.yview_moveto(0.0)
        self._update_count_hint(visible_count=visible)
        return visible

    def _update_count_hint(self, *, visible_count: int | None = None) -> None:
        total = self._total_core_count
        selected = len(self.selected_mod_dirs())
        q = self.search_var.get().strip()
        if q and visible_count is not None:
            base = f"筛选 {visible_count}/{total} 套（已选 {selected} 套）"
        else:
            base = f"库内共 {total} 套（已选 {selected} 套）"
        if self._mutex_hint:
            self.mods_hint_lbl.configure(text=f"{self._mutex_hint}  |  {base}", fg=GOLD_BRIGHT)
        else:
            self.mods_hint_lbl.configure(text=base, fg=ASH_GRAY)

    def _recolor_subtree(self, widget: tk.Widget, old_bgs: set[str], new_bg: str) -> None:
        try:
            if str(widget.cget("bg")) in old_bgs:
                widget.configure(bg=new_bg)
                if isinstance(widget, tk.Checkbutton):
                    widget.configure(activebackground=new_bg)
        except Exception:
            pass
        for child in widget.winfo_children():
            self._recolor_subtree(child, old_bgs, new_bg)

    def _refresh_card_highlights(self) -> None:
        for dname, (card, stripe) in self.card_widgets.items():
            sel = bool(self.mod_vars.get(dname) and self.mod_vars[dname].get())
            new_bg = BG_CARD_SEL if sel else BG_CARD
            self._recolor_subtree(card, {BG_CARD, BG_CARD_SEL}, new_bg)
            card.configure(highlightbackground=GOLD_PRIMARY if sel else BORDER_DARK)
            stripe.configure(bg=CRIMSON_PRIMARY if sel else BORDER_DARK)

    def selected_mod_dirs(self) -> list[str]:
        return [name for name, var in self.mod_vars.items() if var.get()]

    def set_busy(self, busy: bool) -> None:
        state = tk.DISABLED if busy else tk.NORMAL
        for w in (self.chk_lang, self.chk_shared_locale, self.chk_sync, self.chk_voice):
            w.configure(state=state)

    def render_mods(
        self,
        *,
        workspace_root: Path,
        core_mods: list[dict[str, Any]],
        sync_mods: list[dict[str, Any]],
        active_mod_set: set[str],
        is_modded: bool,
        lang_name: str,
        lang_ok: bool,
        lang_hint: str = "",
    ) -> None:
        for child in self.list_frame.winfo_children():
            child.destroy()
        self.thumb_refs.clear()
        self.card_widgets.clear()
        self.card_order.clear()
        self.mod_display_names.clear()
        self.mod_search_index.clear()
        self._no_match_lbl = None
        self._total_core_count = len(core_mods)
        self._mutex_hint = ""

        old_selection = {k: v.get() for k, v in self.mod_vars.items()}
        self.mod_vars.clear()
        self.mod_pid_map.clear()

        pid_counts: dict[int, int] = {}
        for m in core_mods:
            p = int(m["pid"])
            pid_counts[p] = pid_counts.get(p, 0) + 1

        total_voice_wavs = 0
        any_has_lang = False
        any_has_shared_locale = False
        any_mirror_hosts: list[int] = []
        chosen_pid_seen: set[int] = set()

        if not core_mods:
            empty_box = tk.Frame(
                self.list_frame,
                bg=BG_CARD,
                highlightbackground=BORDER_DARK,
                highlightthickness=1,
                padx=scaled(18, self.scale),
                pady=scaled(22, self.scale),
            )
            empty_box.pack(fill=tk.X, pady=scaled(8, self.scale))
            tk.Label(
                empty_box,
                text="— 当前皮肤档案库为空 —",
                font=(FONT_FAMILY, 11, "bold"),
                bg=BG_CARD,
                fg=GOLD_PRIMARY,
            ).pack()
            tk.Label(
                empty_box,
                text="请点击上方或下方按钮导入皮肤压缩包（支持 Spec v2 纯资产包及旧版带脚本压缩包）。",
                font=(FONT_FAMILY, 9),
                bg=BG_CARD,
                fg=ASH_GRAY,
                pady=scaled(8, self.scale),
            ).pack()
            make_gold_btn(empty_box, "+ 立即导入皮肤压缩包 (.zip)", self._on_import_zips, scale=self.scale).pack(
                pady=(4, 0)
            )
        else:
            thumb_px = scaled(48, self.scale)
            for m in core_mods:
                dname = str(m["dir_name"])
                mod_dir = Path(m.get("mod_dir") or (workspace_root / "mods" / dname))
                pid = int(m["pid"])
                cached = bool(m.get("cached"))
                vcount = int(m.get("voice_count", 0))
                has_lang = bool(m.get("has_lang"))
                has_shared_loc = bool(m.get("has_shared_optional_locale"))
                is_u1_only = bool(m.get("is_u1_only", False))
                has_advanced_fx = bool(m.get("has_advanced_fx", False))
                has_unsupported_fx = bool(m.get("has_unsupported_fx", False))
                mirror_hosts = [int(x) for x in (m.get("combo_mirror_hosts") or [])]
                author = str(m.get("author") or "").strip()
                version = str(m.get("version") or "").strip()
                schema_ver = int(m.get("schema_version") or 1)
                is_active = dname in active_mod_set and is_modded
                is_dup_pid = pid_counts.get(pid, 0) > 1

                total_voice_wavs += vcount
                any_has_lang = any_has_lang or has_lang
                any_has_shared_locale = any_has_shared_locale or has_shared_loc
                for h in mirror_hosts:
                    if h not in any_mirror_hosts:
                        any_mirror_hosts.append(h)

                if dname in old_selection:
                    default_sel = old_selection[dname]
                elif active_mod_set:
                    default_sel = dname in active_mod_set
                else:
                    default_sel = pid not in chosen_pid_seen
                if default_sel and pid in chosen_pid_seen:
                    default_sel = False
                if default_sel:
                    chosen_pid_seen.add(pid)

                var = tk.BooleanVar(value=default_sel)
                self.mod_vars[dname] = var
                self.mod_pid_map[dname] = pid

                card_bg = BG_CARD_SEL if default_sel else BG_CARD
                card = tk.Frame(
                    self.list_frame,
                    bg=card_bg,
                    highlightbackground=GOLD_PRIMARY if default_sel else BORDER_DARK,
                    highlightthickness=1,
                )
                card.pack(fill=tk.X, pady=(0, scaled(6, self.scale)))

                stripe = tk.Frame(card, bg=CRIMSON_PRIMARY if default_sel else BORDER_DARK, width=4)
                stripe.pack(side=tk.LEFT, fill=tk.Y)
                self.card_widgets[dname] = (card, stripe)

                inner = tk.Frame(card, bg=card_bg, padx=scaled(10, self.scale), pady=scaled(7, self.scale))
                inner.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
                inner.columnconfigure(2, weight=1)

                cb = tk.Checkbutton(
                    inner,
                    variable=var,
                    bg=card_bg,
                    selectcolor=BG_INPUT,
                    activebackground=card_bg,
                    cursor="hand2",
                    command=lambda dn=dname: self._on_mod_toggle(dn),
                )
                cb.grid(row=0, column=0, padx=(0, scaled(8, self.scale)), sticky="w")

                thumb = load_mod_thumbnail(
                    mod_dir,
                    size=(thumb_px, thumb_px),
                    preview_path=str(m.get("preview_path") or ""),
                )
                if thumb is not None:
                    self.thumb_refs.append(thumb)
                    tk.Label(
                        inner,
                        image=thumb,
                        bg=BG_INPUT,
                        highlightbackground=GOLD_DIM,
                        highlightthickness=1,
                        bd=0,
                    ).grid(row=0, column=1, padx=(0, scaled(10, self.scale)), sticky="w")
                else:
                    tk.Label(
                        inner,
                        text=str(pid),
                        font=(FONT_MONO, 9, "bold"),
                        bg=BG_INPUT,
                        fg=GOLD_PRIMARY,
                        highlightbackground=GOLD_DIM,
                        highlightthickness=1,
                        width=6,
                        height=2,
                    ).grid(row=0, column=1, padx=(0, scaled(10, self.scale)), sticky="w")

                info_col = tk.Frame(inner, bg=card_bg)
                info_col.grid(row=0, column=2, sticky="ew")

                title_row = tk.Frame(info_col, bg=card_bg)
                title_row.pack(fill=tk.X)

                disp_name = resolve_mod_display_name(m)
                self.mod_display_names[dname] = disp_name
                self.card_order.append(dname)
                self.mod_search_index[dname] = " ".join(
                    [
                        disp_name,
                        dname,
                        str(pid),
                        str(m.get("character_label") or ""),
                        author,
                        str(m.get("pack_name") or ""),
                        str(m.get("description") or ""),
                    ]
                ).lower()
                tk.Label(
                    title_row,
                    text=disp_name,
                    font=(FONT_FAMILY, 10, "bold"),
                    bg=card_bg,
                    fg=PARCHMENT,
                    anchor="w",
                ).pack(side=tk.LEFT)

                tk.Label(
                    title_row,
                    text=f" #{pid}",
                    font=(FONT_MONO, 8),
                    bg=card_bg,
                    fg=GOLD_PRIMARY,
                ).pack(side=tk.LEFT, padx=(4, 0))

                if version:
                    tk.Label(
                        title_row,
                        text=f"v{version}",
                        font=(FONT_MONO, 7),
                        bg=card_bg,
                        fg=ASH_GRAY,
                    ).pack(side=tk.LEFT, padx=(4, 0))

                if is_active:
                    tk.Label(
                        title_row,
                        text="生效中",
                        font=(FONT_FAMILY, 7, "bold"),
                        bg=CRIMSON_DARK,
                        fg=GOLD_BRIGHT,
                        highlightbackground=GOLD_PRIMARY,
                        highlightthickness=1,
                        padx=5,
                        pady=1,
                    ).pack(side=tk.LEFT, padx=(6, 0))

                if mirror_hosts:
                    hosts_str = ", ".join(str(h) for h in mirror_hosts)
                    tk.Label(
                        title_row,
                        text=f"连携镜像: {hosts_str}",
                        font=(FONT_FAMILY, 7, "bold"),
                        bg="#1D2630",
                        fg="#9CC6F5",
                        highlightbackground="#395370",
                        highlightthickness=1,
                        padx=5,
                        pady=1,
                    ).pack(side=tk.LEFT, padx=(6, 0))

                if is_u1_only:
                    tk.Label(
                        title_row,
                        text="仅改一破立绘 · 进游戏切回一破查看",
                        font=(FONT_FAMILY, 7, "bold"),
                        bg=STATE_WARN_BG,
                        fg=GOLD_BRIGHT,
                        highlightbackground=GOLD_DIM,
                        highlightthickness=1,
                        padx=5,
                        pady=1,
                    ).pack(side=tk.LEFT, padx=(6, 0))

                tags = [f"v{schema_ver}"]
                if author:
                    tags.append(f"作者:{author}")
                tags.append("视觉")
                if has_lang:
                    tags.append("独占汉化")
                if has_shared_loc:
                    tags.append("含共享Buff文案")
                if vcount > 0:
                    tags.append(f"语音 {vcount} 条")
                if is_dup_pid:
                    tags.append("同人格二选一")
                if has_advanced_fx:
                    tags.append("高阶特效(FX)")
                if has_unsupported_fx:
                    tags.append("含私服编译态FX(将跳过)")
                tk.Label(
                    info_col,
                    text=" · ".join(tags),
                    font=(FONT_FAMILY, 8),
                    bg=card_bg,
                    fg=ASH_GRAY,
                    anchor="w",
                ).pack(fill=tk.X, pady=(2, 0))

                right_col = tk.Frame(inner, bg=card_bg)
                right_col.grid(row=0, column=3, padx=(scaled(8, self.scale), 0), sticky="e")

                if cached:
                    tk.Label(
                        right_col,
                        text="已就绪",
                        font=(FONT_FAMILY, 8, "bold"),
                        bg=STATE_CLEAN_BG,
                        fg=STATE_CLEAN_FG,
                        highlightbackground="#2E6B47",
                        highlightthickness=1,
                        padx=7,
                        pady=2,
                    ).pack(side=tk.LEFT, padx=(0, scaled(6, self.scale)))
                else:
                    tk.Label(
                        right_col,
                        text="需进游戏看图鉴",
                        font=(FONT_FAMILY, 8, "bold"),
                        bg=STATE_WARN_BG,
                        fg=STATE_WARN_FG,
                        highlightbackground="#7A4F17",
                        highlightthickness=1,
                        padx=6,
                        pady=2,
                    ).pack(side=tk.LEFT, padx=(0, scaled(6, self.scale)))

                tk.Button(
                    right_col,
                    text="移除",
                    font=(FONT_FAMILY, 8),
                    bg="#281C1C",
                    fg="#D8A0A2",
                    activebackground=CRIMSON_DARK,
                    activeforeground=PARCHMENT,
                    highlightbackground="#54282A",
                    highlightthickness=1,
                    relief=tk.FLAT,
                    cursor="hand2",
                    padx=7,
                    pady=2,
                    command=lambda dn=dname, label=disp_name, act=is_active: self._on_remove_mod(dn, label, act),
                ).pack(side=tk.LEFT)

        # Sync checkbox (supports v2 combo.mirror_into_hosts AND legacy sync_mods)
        if any_mirror_hosts or sync_mods:
            parts: list[str] = []
            if any_mirror_hosts:
                parts.append("镜像宿主: " + ",".join(str(h) for h in any_mirror_hosts))
            for sm in sync_mods:
                parts.append(f"{sm.get('pid')}({'已缓存' if sm.get('cached') else '未缓存自动跳过'})")
            self.chk_sync.configure(
                state=tk.NORMAL,
                text=f"自动同步队友连携画面（{' / '.join(parts)}）",
            )
            self.chk_sync.pack(fill=tk.X, pady=(0, 2))
        else:
            self.chk_sync.pack_forget()

        # Exclusive Lang checkbox
        if any_has_lang and lang_ok:
            suffix = f" · {lang_hint}" if lang_hint else ""
            self.chk_lang.configure(
                state=tk.NORMAL,
                text=f"同时写入人格独占汉化文本（检测到 {lang_name}{suffix}，仅改写已选角色）",
            )
        elif any_has_lang:
            self.chk_lang.configure(
                state=tk.DISABLED,
                text="同时写入人格独占汉化文本（未检测到零协汉化目录，将自动跳过仅应用视觉）",
            )
        else:
            self.chk_lang.configure(state=tk.DISABLED, text="当前已导入皮肤不含独占汉化补丁")

        # Shared Optional Locale checkbox (default OFF, shown when any imported skin has shared buff/keyword patches)
        if any_has_shared_locale and lang_ok:
            self.chk_shared_locale.configure(
                state=tk.NORMAL,
                text="应用共享 Buff / 阵营文案（默认关 · 最小侵入，勾选后才修改共享词条表）",
            )
            self.chk_shared_locale.pack(fill=tk.X, pady=(0, 2))
        else:
            self.opt_shared_locale_var.set(False)
            self.chk_shared_locale.pack_forget()

        # Voice checkbox (preserve default-ON when voice skins appear after starting with an empty library)
        if total_voice_wavs > 0:
            if not self._voice_visible and not self._voice_user_touched:
                self.opt_voice_var.set(True)
            self._voice_visible = True
            self.chk_voice.configure(
                state=tk.NORMAL,
                text=f"同时注入官服角色语音（当前库内共 {total_voice_wavs} 条 WAV · 游戏更新前请先点一键还原）",
            )
            self.chk_voice.pack(fill=tk.X)
        else:
            self._voice_visible = False
            self.opt_voice_var.set(False)
            self.chk_voice.pack_forget()

        if core_mods:
            self._no_match_lbl = tk.Label(
                self.list_frame,
                text="",
                font=(FONT_FAMILY, 9),
                bg=BG_PANEL,
                fg=ASH_GRAY,
                pady=scaled(10, self.scale),
            )

        self.apply_search_filter()
