"""Main Tkinter desktop application for LimbusSkinManager."""

from __future__ import annotations

import queue
import threading
import tkinter as tk
from datetime import datetime
from pathlib import Path
from tkinter import messagebox
from typing import Any

from .. import __version__
from ..app import ManagerService
from ..core.models import ApplyResult, ExecutionPlan, IntegrityStatus, ProgressEvent, RevertResult
from ..packages import ImportSummary, PackageClassification, PackageImportError
from ..runtime import (
    ProcessWatcher,
    UpdateApplyResult,
    UpdateCheckResult,
    UpdateReleaseInfo,
    append_persistent_log,
    detect_temp_launch_risk,
    restart_manager_gui,
)
from .dialogs import (
    ask_export_diag_path,
    ask_game_root_dir,
    ask_import_folder_path,
    ask_import_zip_paths,
    format_import_report,
    show_feedback_dialog,
    show_help_dialog,
    show_rescue_toolkit_dialog,
    show_update_dialog,
)
from .theme import (
    ASH_GRAY,
    BG_ABYSS,
    CRIMSON_PRIMARY,
    GOLD_BRIGHT,
    GOLD_PRIMARY,
    STATE_CLEAN_FG,
    STATE_ERR_FG,
    STATE_WARN_FG,
    compute_dpi_scale,
    configure_ttk_styles,
    enable_windows_dpi_awareness,
    scaled,
)
from .widgets import ActionFooter, HeaderBar, LogDrawer, ModListPanel


class LimbusSkinManagerApp:
    """Thin reactive UI bound directly to ManagerService (zero subprocesses)."""

    def __init__(self, root: tk.Tk, workspace_root: Path | None = None) -> None:
        self.root = root
        self.service = ManagerService(workspace_root=workspace_root)
        self.state_dir = self.service.get_config().state_dir
        self.watcher = ProcessWatcher()

        self.scale = compute_dpi_scale(root)
        self.status_data: dict[str, Any] = {}
        self.busy = False
        self.log_visible = False
        self.wal_prompted = False
        self.latest_update_check: UpdateCheckResult | None = None
        self.session_logs: list[str] = []
        self.ui_queue: queue.Queue[tuple[str, Any]] = queue.Queue()

        self._configure_window()
        configure_ttk_styles(self.scale)
        self._build_ui()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

        self.root.after(60, self.refresh_status)
        self.root.after(80, self._poll_queue)
        self.root.after(1500, self._poll_process_state)
        self.root.after(1800, self._auto_check_updates)

    def _configure_window(self) -> None:
        self.root.title(f"Limbus 皮肤管理器 v{__version__}")
        self.root.configure(bg=BG_ABYSS)
        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()

        w = min(scaled(840, self.scale), int(sw * 0.92))
        h = min(scaled(720, self.scale), int(sh * 0.88))
        min_w = min(scaled(720, self.scale), int(sw * 0.86))
        min_h = min(scaled(540, self.scale), int(sh * 0.80))

        self.root.minsize(min_w, min_h)
        x = max(0, (sw - w) // 2)
        y = max(0, (sh - h) // 2 - 16)
        self.root.geometry(f"{w}x{h}+{x}+{y}")

    def _build_ui(self) -> None:
        trim_bar = tk.Frame(self.root, bg=BG_ABYSS, height=3)
        trim_bar.pack(fill=tk.X)
        tk.Frame(trim_bar, bg=CRIMSON_PRIMARY, width=scaled(220, self.scale), height=3).pack(side=tk.LEFT, fill=tk.Y)
        tk.Frame(trim_bar, bg=GOLD_PRIMARY, height=3).pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        container = tk.Frame(
            self.root,
            bg=BG_ABYSS,
            padx=scaled(16, self.scale),
            pady=scaled(10, self.scale),
        )
        container.pack(fill=tk.BOTH, expand=True)

        # Pack order guarantees footer is ALWAYS anchored and never clipped:
        # 1. HeaderBar -> TOP
        # 2. ActionFooter -> BOTTOM
        # 3. ModListPanel -> TOP (expand=True, absorbs compression & log_drawer height)
        self.header = HeaderBar(
            container,
            scale=self.scale,
            on_browse_game_root=self._on_browse_game_root,
            on_import_zips=self._on_import_zips,
            on_import_folder=self._on_import_folder,
            on_refresh=self.refresh_status,
            on_reapply_washed=self._on_reapply_washed_click,
            on_check_update=self._on_check_update_click,
        )
        self.header.pack(side=tk.TOP, fill=tk.X, pady=(0, scaled(8, self.scale)))

        self.footer = ActionFooter(
            container,
            scale=self.scale,
            on_apply=self._on_apply_click,
            on_revert=self._on_revert_click,
            on_toggle_log=self._on_toggle_log,
            on_copy_log=self._on_copy_sanitized_logs,
            on_export_diag=self._on_export_diagnostics,
            on_show_help=lambda: show_help_dialog(self.root),
            on_open_rescue=self._on_open_rescue_toolkit,
        )
        self.footer.pack(side=tk.BOTTOM, fill=tk.X, pady=(scaled(6, self.scale), 0))

        self.mod_list = ModListPanel(
            container,
            scale=self.scale,
            on_import_zips=self._on_import_zips,
            on_remove_mod=self._on_remove_mod,
        )
        self.mod_list.pack(side=tk.TOP, fill=tk.BOTH, expand=True)

        self.log_drawer = LogDrawer(container, scale=self.scale)

    def _append_log(self, msg: str) -> None:
        self.session_logs.append(msg)
        self.log_drawer.append(msg)
        append_persistent_log(self.state_dir, msg)

    def _on_toggle_log(self) -> None:
        self.log_visible = not self.log_visible
        # Pack before mod_list with side=BOTTOM so drawer sits just above footer without pushing it off-screen
        self.log_drawer.set_visible(self.log_visible, before_widget=self.mod_list)
        self.footer.set_log_toggle_text(self.log_visible)

    def _set_busy(self, busy: bool, status_text: str | None = None) -> None:
        self.busy = busy
        self.header.set_busy(busy)
        self.mod_list.set_busy(busy)
        self.footer.set_busy(busy)
        self.footer.set_progress(indeterminate=busy)
        if status_text is not None:
            self.footer.set_status(status_text, fg=GOLD_BRIGHT)

    def _emit_progress(self, ev: ProgressEvent) -> None:
        self.ui_queue.put(("progress_event", ev))

    def _poll_queue(self) -> None:
        try:
            while True:
                kind, payload = self.ui_queue.get_nowait()
                if kind == "log":
                    self._append_log(str(payload))
                elif kind == "progress_event":
                    ev: ProgressEvent = payload
                    self._append_log(f"[{ev.phase}] {ev.message}")
                    self.footer.set_status(ev.message, fg=GOLD_BRIGHT)
                    if ev.total > 0:
                        pct = (ev.current / ev.total) * 100.0
                        self.footer.set_progress(value=pct, indeterminate=False)
                elif kind == "status_loaded":
                    self._apply_status_to_ui(payload)
                elif kind == "process_changed":
                    self._handle_process_change(payload)
                elif kind == "import_done":
                    summaries, rejected, errs = payload
                    self._set_busy(False)
                    level, title, body = format_import_report(summaries, rejected, errs)
                    self._append_log(f"[导入] {title}: {body.replace(chr(10), ' | ')}")
                    self.refresh_status()
                    show_feedback_dialog(level, title, body, parent=self.root)
                elif kind == "task_done":
                    ok, title, summary_text, dialog_msg = payload
                    self._set_busy(False)
                    self.footer.set_progress(value=100.0 if ok else 0.0, indeterminate=False)
                    self.footer.set_status(title, fg=STATE_CLEAN_FG if ok else STATE_ERR_FG)
                    if not ok and not self.log_visible:
                        self._on_toggle_log()
                    self.refresh_status()
                    if ok:
                        messagebox.showinfo(summary_text, dialog_msg, parent=self.root)
                    else:
                        messagebox.showerror(summary_text, dialog_msg, parent=self.root)
                elif kind == "diag_done":
                    ok, msg = payload
                    self._set_busy(False)
                    self.footer.set_status(msg, fg=STATE_CLEAN_FG if ok else STATE_ERR_FG)
                    show_feedback_dialog("info" if ok else "error", "诊断包导出", msg, parent=self.root)
                elif kind == "update_checked":
                    res_chk, interactive = payload
                    self._handle_update_check_result(res_chk, interactive=interactive)
                elif kind == "update_applied":
                    upd_res: UpdateApplyResult = payload
                    self._handle_update_apply_result(upd_res)
                elif kind == "update_progress":
                    u_msg, u_cur, u_tot = payload
                    self.footer.set_status(u_msg, fg=GOLD_BRIGHT)
                    if u_tot > 0:
                        self.footer.set_progress(value=(u_cur / u_tot) * 100.0, indeterminate=False)
        except queue.Empty:
            pass
        finally:
            self.root.after(80, self._poll_queue)

    def _poll_process_state(self) -> None:
        if not self.busy and self.status_data:
            def _check() -> None:
                change = self.watcher.poll()
                if change.changed:
                    self.ui_queue.put(("process_changed", change))

            threading.Thread(target=_check, daemon=True).start()
        self.root.after(1500, self._poll_process_state)

    def _handle_process_change(self, change: Any) -> None:
        self.status_data["game_running"] = change.running
        self._sync_header_from_status()
        if change.became_stopped:
            self._append_log("[监控] 检测到游戏已关闭，正在自动刷新状态与缓存...")
            self.refresh_status()
        elif change.became_running:
            self._append_log("[监控] 检测到《边狱公司》已启动，写入操作已锁定。")
            self.footer.set_status("检测到《边狱公司》正在运行，请先关闭游戏再执行应用或还原。", fg=STATE_WARN_FG)

    def refresh_status(self) -> None:
        if self.busy:
            return
        self.footer.set_status("正在读取游戏目录、缓存与本地皮肤档案...", fg=ASH_GRAY)

        def _worker() -> None:
            try:
                data = self.service.get_status(include_catalog=True)
            except Exception as exc:
                data = {"error": str(exc)}
            self.ui_queue.put(("status_loaded", data))

        threading.Thread(target=_worker, daemon=True).start()

    def _sync_header_from_status(self) -> None:
        data = self.status_data
        game_running = bool(data.get("game_running"))
        integ = data.get("integrity", {}) or {}
        integ_status = str(integ.get("status") or IntegrityStatus.CLEAN.value)
        washed_targets = list(integ.get("washed_targets") or [])
        ext_targets = list(integ.get("externally_modified_targets") or [])
        stale_targets = list(integ.get("stale_catalog_targets") or [])
        needs_reapply = bool(
            integ.get("needs_reapply") or washed_targets or ext_targets or stale_targets
        )

        is_washed = integ_status == IntegrityStatus.WASHED_BY_GAME.value
        is_modded = integ_status in {
            IntegrityStatus.MODDED_INTACT.value,
            IntegrityStatus.MODIFIED_EXTERNALLY.value,
            IntegrityStatus.PARTIAL.value,
        }

        last_applied = (integ.get("last_profile") or {}).get("applied_mods") or []
        parts: list[str] = []
        if integ.get("patched_bundles"):
            nb = len(integ["patched_bundles"])
            if last_applied:
                parts.append(f"{len(last_applied)}套/{nb}资源包")
            else:
                parts.append(f"视觉/文本({nb}资源包)")
        if integ.get("modded_voices"):
            parts.append("官服语音")
        if integ_status == IntegrityStatus.PARTIAL.value:
            label = f"部分生效（{' + '.join(parts) or '需检查'}）"
        elif integ_status == IntegrityStatus.MODIFIED_EXTERNALLY.value:
            label = "存在外部/官方更新"
        else:
            label = f"皮肤已生效：{' + '.join(parts) or '已写入'}"

        warn_badge_text = ""
        if stale_targets:
            warn_badge_text = "游戏已更新 · 需重刷皮肤"
        elif ext_targets:
            warn_badge_text = "官方/汉化已更新 · 建议重刷"
        elif is_washed or washed_targets:
            warn_badge_text = "缓存已被官服校验洗白"

        self.header.update_badge(
            game_running=game_running,
            integrity_label=label,
            is_modded=is_modded,
            is_washed=is_washed,
            warn_badge_text=warn_badge_text,
        )

        ls = data.get("lang_status", {}) or {}
        if ls.get("is_detected"):
            ver = f" ({ls['version']})" if ls.get("version") else ""
            lang_summary = f"零协汉化: {ls.get('active_lang', '')}{ver}"
        else:
            lang_summary = "汉化: 未检测到自定义语言包"
        cache_summary = (
            f"缓存: {data.get('cached_bundles', 0)}/{data.get('total_bundles', 0)}"
            if data.get("catalog_ok")
            else "缓存: 未找到"
        )
        self.header.update_client_info(
            game_root_ok=bool(data.get("game_root_ok")),
            game_root=str(data.get("game_root") or ""),
            lang_summary=lang_summary,
            cache_summary=cache_summary,
            game_running=game_running,
        )

        last_applied = (integ.get("last_profile") or {}).get("applied_mods") or []
        if needs_reapply:
            banner_parts: list[str] = []
            if stale_targets:
                banner_parts.append(
                    f"检测到游戏更新已切换 {len(stale_targets)} 项资源的新版缓存目录，旧补丁已失效（若提示未缓存请先进游戏看一眼角色）"
                )
            if ext_targets:
                banner_parts.append(
                    f"检测到 {len(ext_targets)} 项游戏/语音或汉化文件已被官方或零协更新至新版本，新版文件已自动保护"
                )
            if washed_targets:
                banner_parts.append(
                    f"检测到 {len(washed_targets)} 项游戏文件已被官服校验洗白，原版备份仍完好"
                )
            banner_msg = "；".join(banner_parts) + "。"
            if last_applied:
                banner_msg += " 点击右侧【一键重刷已选皮肤】即可基于新版官方文件建备份并重新注入！"
            else:
                banner_msg += " 请在下方重新勾选皮肤后点击【应用已选皮肤】。"
            self.header.show_wash_banner(True, banner_msg, show_reapply_btn=bool(last_applied))
        else:
            self.header.show_wash_banner(False)

    def _apply_status_to_ui(self, data: dict[str, Any]) -> None:
        if "error" in data:
            self._append_log(f"[状态检测失败] {data['error']}")
            self.footer.set_status(f"状态检测失败：{data['error']}", fg=STATE_ERR_FG)
            return

        self.status_data = data
        self.watcher.set_initial(bool(data.get("game_running")))
        self._sync_header_from_status()

        integ = data.get("integrity", {}) or {}
        integ_status = str(integ.get("status") or IntegrityStatus.CLEAN.value)
        active_mod_set = set((integ.get("last_profile") or {}).get("applied_mods") or [])
        is_modded = integ_status in {IntegrityStatus.MODDED_INTACT.value, IntegrityStatus.PARTIAL.value}

        ls = data.get("lang_status", {}) or {}
        self.mod_list.render_mods(
            workspace_root=Path(data["workspace_root"]),
            core_mods=data.get("core_mods", []),
            sync_mods=data.get("sync_mods", []),
            active_mod_set=active_mod_set,
            is_modded=is_modded,
            lang_name=str(ls.get("active_lang") or ""),
            lang_ok=bool(ls.get("is_detected")),
            lang_hint=str(ls.get("version") or ""),
        )

        if data.get("has_pending_wal") and not self.wal_prompted:
            self.wal_prompted = True
            if messagebox.askyesno(
                "检测到上次写入中断残留",
                "检测到上次皮肤写入未正常完成（存在未提交事务 WAL）。\n是否立即按备份自动恢复受影响文件，以确保客户端一致？",
                parent=self.root,
            ):
                self._run_wal_recovery()
                return

        if data.get("game_running"):
            self.footer.set_status("检测到《边狱公司》正在运行，请先关闭游戏再执行应用或还原。", fg=STATE_WARN_FG)
        elif not data.get("game_root_ok"):
            self.footer.set_status("请先点击上方【更换目录】指定 Steam 版《边狱公司》根目录。", fg=STATE_ERR_FG)
        elif integ.get("needs_reapply") or integ_status in {
            IntegrityStatus.WASHED_BY_GAME.value,
            IntegrityStatus.MODIFIED_EXTERNALLY.value,
            IntegrityStatus.PARTIAL.value,
        }:
            self.footer.set_status(
                "检测到游戏/汉化更新或官服校验洗白，可点上方【一键重刷已选皮肤】或重新勾选应用。",
                fg=STATE_WARN_FG,
            )
        elif not data.get("core_mods"):
            self.footer.set_status("皮肤档案库为空，点击【+ 导入皮肤包(.zip)】导入你下载的皮肤压缩包吧。", fg=GOLD_PRIMARY)
        else:
            self.footer.set_status("环境正常，勾选皮肤后点【应用已选皮肤】即可安全写入。", fg=ASH_GRAY)

    def _run_wal_recovery(self) -> None:
        self._set_busy(True, "正在从事务日志 WAL 恢复原版基线...")

        def _worker() -> None:
            try:
                res = self.service.recover_pending_wal(progress_cb=self._emit_progress)
                if res.success:
                    self.ui_queue.put(
                        ("task_done", (True, "WAL 残留恢复完成", "恢复完成", "未完成的事务文件已按原版备份安全回滚。"))
                    )
                else:
                    self.ui_queue.put(
                        ("task_done", (False, "WAL 恢复失败", "恢复失败", res.error_message or "请查看详情日志。"))
                    )
            except Exception as exc:
                self.ui_queue.put(("task_done", (False, "WAL 恢复异常", "恢复异常", str(exc))))

        threading.Thread(target=_worker, daemon=True).start()

    def _on_browse_game_root(self) -> None:
        if self.busy:
            return
        chosen = ask_game_root_dir(self.root)
        if chosen is None:
            return
        self.service.set_game_root(chosen)
        self._append_log(f"[设置] 已保存游戏目录: {chosen}")
        self.refresh_status()

    def _run_import_paths(self, paths: list[Path]) -> None:
        self._set_busy(True, "正在校验并导入皮肤包...")

        def _worker() -> None:
            summaries: list[ImportSummary] = []
            rejected: list[tuple[str, PackageClassification]] = []
            errs: list[str] = []
            for p in paths:
                try:
                    summaries.append(self.service.import_package(p))
                except PackageImportError as exc:
                    rejected.append((p.name, exc.classification))
                except Exception as exc:
                    errs.append(f"{p.name}: {exc}")
            self.ui_queue.put(("import_done", (summaries, rejected, errs)))

        threading.Thread(target=_worker, daemon=True).start()

    def _on_import_zips(self) -> None:
        if self.busy:
            return
        paths = ask_import_zip_paths(self.root)
        if paths:
            self._run_import_paths(paths)

    def _on_import_folder(self) -> None:
        if self.busy:
            return
        folder = ask_import_folder_path(self.root)
        if folder is not None:
            self._run_import_paths([folder])

    def _on_remove_mod(self, dir_name: str, display_name: str, is_active: bool) -> None:
        if self.busy:
            return
        warn_extra = (
            "\n\n注意：该皮肤目前正处于「生效中」状态。\n"
            "移除后请点击【一键还原原版】或重新【应用已选皮肤】。"
            if is_active
            else ""
        )
        if not messagebox.askyesno(
            "确认移除皮肤",
            f"确定要从本地皮肤档案库移除：\n{display_name}（{dir_name}）？{warn_extra}",
            parent=self.root,
        ):
            return
        removed = self.service.remove_mod(dir_name)
        self._append_log(f"[移除] 已移除: {', '.join(removed) or dir_name}")
        self.refresh_status()

    def _on_apply_click(self) -> None:
        if self.busy:
            return
        if not self.status_data.get("game_root_ok"):
            messagebox.showwarning("未找到游戏目录", "请先点击上方【更换目录】选择《边狱公司》安装目录。", parent=self.root)
            return
        if self.status_data.get("game_running"):
            messagebox.showwarning("请先关闭游戏", "检测到《边狱公司》正在运行！请先彻底退出游戏再试。", parent=self.root)
            return

        selected_dirs = self.mod_list.selected_mod_dirs()
        if not selected_dirs:
            messagebox.showwarning("未勾选皮肤", "请先导入并至少勾选一套要应用的皮肤。", parent=self.root)
            return

        core_map = {m["dir_name"]: m for m in self.status_data.get("core_mods", [])}
        cached_selected = [d for d in selected_dirs if core_map.get(d, {}).get("cached")]
        uncached_selected = [d for d in selected_dirs if not core_map.get(d, {}).get("cached")]
        if not cached_selected:
            messagebox.showwarning(
                "尚未在游戏内缓存人格",
                "你勾选的皮肤对应人格尚未本地缓存。\n请先打开游戏在图鉴/编队看一眼对应人格，关闭游戏后即可直接应用！",
                parent=self.root,
            )
            return
        if uncached_selected:
            names = "、".join(str(core_map[d].get("name") or d) for d in uncached_selected)
            if not messagebox.askyesno(
                "部分人格尚未缓存",
                f"以下皮肤对应人格尚未缓存，本次将自动跳过：\n{names}\n\n是否先应用其余已就绪皮肤？",
                parent=self.root,
            ):
                return

        want_lang = self.mod_list.opt_lang_var.get()
        want_shared_locale = self.mod_list.opt_shared_locale_var.get()
        want_sync = self.mod_list.opt_sync_var.get()
        want_voice = self.mod_list.opt_voice_var.get()
        u1_mods = [str(core_map[d].get("name") or d) for d in cached_selected if core_map.get(d, {}).get("is_u1_only")]

        self._set_busy(True, "正在规划合并目标并执行事务写入...")

        def _worker() -> None:
            try:
                plan, result = self.service.execute_apply(
                    selected_dirs,
                    apply_lang=want_lang,
                    apply_combo_sync=want_sync,
                    apply_voice=want_voice,
                    apply_shared_locale=want_shared_locale,
                    dry_run=False,
                    progress_cb=self._emit_progress,
                )
                self._finish_apply_worker(plan, result, u1_mods)
            except Exception as exc:
                self.ui_queue.put(("log", f"[Exception] {exc!r}"))
                self.ui_queue.put(("task_done", (False, "应用异常", "操作未完成", f"应用过程中发生异常：\n{exc}")))

        threading.Thread(target=_worker, daemon=True).start()

    def _on_reapply_washed_click(self) -> None:
        if self.busy:
            return
        if self.status_data.get("game_running"):
            messagebox.showwarning("请先关闭游戏", "检测到《边狱公司》正在运行！请先彻底退出游戏再重刷。", parent=self.root)
            return

        self._set_busy(True, "正在按上次皮肤方案一键重刷...")

        def _worker() -> None:
            try:
                plan, result = self.service.reapply_last_profile(progress_cb=self._emit_progress)
                self._finish_apply_worker(plan, result, [])
            except Exception as exc:
                self.ui_queue.put(("log", f"[Exception] {exc!r}"))
                self.ui_queue.put(("task_done", (False, "重刷异常", "重刷未完成", str(exc))))

        threading.Thread(target=_worker, daemon=True).start()

    def _finish_apply_worker(
        self,
        plan: ExecutionPlan,
        result: ApplyResult | None,
        u1_mods: list[str],
    ) -> None:
        if result is None:
            msg = "\n".join(f"• {c.message}" for c in plan.conflicts) or "规划存在拦截冲突，请查看详情日志。"
            self.ui_queue.put(("log", f"[规划拦截] {msg.replace(chr(10), ' | ')}"))
            self.ui_queue.put(("task_done", (False, "规划拦截", "未能开始写入", msg)))
            return
        if not result.success:
            err_text = str(result.error_message or "未知错误")
            rb_note = "已自动原子回滚至原版状态。" if result.rolled_back else "请检查详情日志。"
            self.ui_queue.put(("log", f"[写入失败] {err_text} ({rb_note})"))
            self.ui_queue.put(
                ("task_done", (False, "写入失败", "操作未完成", f"{err_text}\n\n{rb_note}"))
            )
            return

        if not plan.apply_voice:
            voice_summary = "已取消勾选（未修改官服语音）"
        elif plan.requested_voice_wav_count == 0:
            voice_summary = "所选皮肤无配套语音"
        elif (result.voice_stats or result.skipped_unchanged_voices) and not plan.unmatched_voice_wavs:
            v_parts: list[str] = []
            if result.voice_stats:
                ev_total = sum(int(vs.get("replaced_events_count", vs.get("replaced_count", 0))) for vs in result.voice_stats)
                v_parts.append(f"新重编 {len(result.voice_stats)} 个语音库 / {ev_total} 条事件")
            if result.skipped_unchanged_voices:
                v_parts.append(f"极速跳过未改动 {len(result.skipped_unchanged_voices)} 个语音库")
            voice_summary = f"已生效（{'，'.join(v_parts)}）"
        elif (result.voice_stats or result.skipped_unchanged_voices) and plan.unmatched_voice_wavs:
            voice_summary = (
                f"部分生效，另有 {len(plan.unmatched_voice_wavs)} 条语音未命中被跳过（详见下方提示）"
            )
        else:
            voice_summary = (
                f"全部跳过（{len(plan.unmatched_voice_wavs)} 条语音未匹配到纯净原版语音库，"
                "请先一键还原并去 Steam 验证游戏完整性）"
            )

        bundle_skip_note = (
            f"（极速跳过未改动 {len(result.skipped_unchanged_bundles)} 个）"
            if result.skipped_unchanged_bundles
            else "（部分角色含主包 / SD / 连携演出 / 共享特效多个资源包）"
        )
        lines = [
            "已选皮肤应用成功！可以像平时一样启动《边狱公司》了。",
            "",
            f"• 生效皮肤：{len(result.applied_mods)} 套（{', '.join(result.applied_mods)}）",
            f"• 写入资源包：{len(result.bundle_results)} 个{bundle_skip_note}",
            f"• 配套汉化：{len(result.lang_changes)} 处改动（共享 Buff 文案：{'已启用' if plan.apply_shared_locale else '已跳过/最小侵入'}）",
            f"• 官服语音：{voice_summary}",
        ]
        if result.reverted_stale_bundles or result.reverted_stale_langs or result.reverted_stale_voices:
            reverted_parts: list[str] = []
            if result.reverted_stale_bundles:
                reverted_parts.append(f"{len(result.reverted_stale_bundles)} 个 Bundle")
            if result.reverted_stale_langs:
                reverted_parts.append(f"{len(result.reverted_stale_langs)} 个汉化文件")
            if result.reverted_stale_voices:
                reverted_parts.append(f"{len(result.reverted_stale_voices)} 个语音库")
            lines.append(f"• 自动还原未勾选旧文件：{'、'.join(reverted_parts)}")
        if u1_mods:
            lines.extend(
                [
                    "",
                    "【一破立绘提示】",
                    f"以下皮肤仅修改一破立绘（保留原版三破动态）：{'、'.join(u1_mods)}，进入游戏后请在人格界面切回「一破」查看！",
                ]
            )
        if result.warnings:
            lines.extend(["", "【提示】"] + [f"• {w}" for w in result.warnings[:5]])

        self.ui_queue.put(
            (
                "log",
                f"[应用完成] 生效 {len(result.applied_mods)} 套皮肤 / 写入 {len(result.bundle_results)} 个资源包 / "
                f"汉化 {len(result.lang_changes)} 处 / 语音: {voice_summary}",
            )
        )
        for w in result.warnings:
            self.ui_queue.put(("log", f"[应用提示] {w}"))

        self.ui_queue.put(("task_done", (True, "应用完成！可随时关闭本窗口去玩游戏。", "操作完成", "\n".join(lines))))

    def _on_revert_click(self) -> None:
        if self.busy:
            return
        if self.status_data.get("game_running"):
            messagebox.showwarning("请先关闭游戏", "检测到《边狱公司》正在运行！请先退出游戏。", parent=self.root)
            return
        if not messagebox.askyesno(
            "确认一键还原原版",
            "即将把所有修改过的皮肤缓存、汉化条目与官服语音包 100% 字节级还原回官方原版。\n"
            "（档案库中的皮肤素材不会被删除）\n\n是否继续？",
            parent=self.root,
        ):
            return

        self._set_busy(True, "正在按 SHA-256 校验并还原官方原版...")

        def _worker() -> None:
            try:
                res: RevertResult = self.service.revert_all(progress_cb=self._emit_progress)
                if res.success:
                    self.ui_queue.put(
                        (
                            "log",
                            f"[一键还原] 已还原 {len(res.restored_bundles)} 个 Bundle、"
                            f"{len(res.restored_langs)} 个汉化文件、{len(res.restored_voices)} 个语音库"
                            + (f"（提示 {len(res.warnings)} 条）" if res.warnings else "（纯净无告警）"),
                        )
                    )
                    for w in res.warnings:
                        self.ui_queue.put(("log", f"[还原提示] {w}"))
                    msg_lines = [
                        f"已还原 {len(res.restored_bundles)} 个 Bundle、{len(res.restored_langs)} 个汉化文件、{len(res.restored_voices)} 个语音库。"
                    ]
                    if res.warnings:
                        msg_lines.extend(["", "【提示 / 告警】"] + [f"• {w}" for w in res.warnings[:8]])
                        if len(res.warnings) > 8:
                            msg_lines.append(f"• … 其余 {len(res.warnings) - 8} 条请展开下方日志查看。")
                    self.ui_queue.put(
                        (
                            "task_done",
                            (
                                True,
                                "还原完成（存在提示请查看详情）" if res.warnings else "已 100% 还原为官方纯净原版！",
                                "还原完成",
                                "\n".join(msg_lines),
                            ),
                        )
                    )
                else:
                    err_text = str(res.error_message or "请查看详情日志。")
                    self.ui_queue.put(("log", f"[还原报错] {err_text}"))
                    self.ui_queue.put(
                        ("task_done", (False, "还原报错", "还原未完成", err_text))
                    )
            except Exception as exc:
                self.ui_queue.put(("log", f"[还原异常] {exc!r}"))
                self.ui_queue.put(("task_done", (False, "还原异常", "还原未完成", str(exc))))

        threading.Thread(target=_worker, daemon=True).start()

    def _auto_check_updates(self) -> None:
        if self.busy:
            return
        try:
            if not self.service.should_auto_check_updates():
                return
        except Exception:
            return

        def _worker() -> None:
            res = self.service.check_updates(timeout=4.5)
            self.ui_queue.put(("update_checked", (res, False)))

        threading.Thread(target=_worker, daemon=True).start()

    def _on_check_update_click(self) -> None:
        if self.busy:
            return
        if self.latest_update_check and self.latest_update_check.ok and self.latest_update_check.has_update:
            show_update_dialog(
                self.root,
                self.latest_update_check,
                scale=self.scale,
                on_start_incremental=self._start_incremental_update,
            )
            return

        self._set_busy(True, "正在连接 GitHub 及国内镜像检查新版本...")

        def _worker() -> None:
            res = self.service.check_updates(timeout=6.0)
            self.ui_queue.put(("update_checked", (res, True)))

        threading.Thread(target=_worker, daemon=True).start()

    def _handle_update_check_result(self, res: UpdateCheckResult, *, interactive: bool) -> None:
        if interactive:
            self._set_busy(False)
        self.latest_update_check = res
        if res.ok and res.has_update and res.release is not None:
            self.header.set_update_available(res.release.version)
            self._append_log(f"[更新] 发现新版本 v{res.release.version}（当前 v{res.current_version}，源：{res.source_url}）")
            if interactive:
                show_update_dialog(
                    self.root,
                    res,
                    scale=self.scale,
                    on_start_incremental=self._start_incremental_update,
                )
        elif res.ok:
            self.header.set_update_available(None)
            if interactive:
                self.footer.set_status(f"当前已是最新版本 v{res.current_version}。", fg=STATE_CLEAN_FG)
                messagebox.showinfo(
                    "检查更新",
                    f"当前已是最新版本（v{res.current_version}），无需更新。",
                    parent=self.root,
                )
        elif interactive:
            self._append_log(f"[更新检查失败] {res.error_message}")
            self.footer.set_status("检查更新失败（网络或镜像暂时不可达）。", fg=STATE_WARN_FG)
            messagebox.showwarning("检查更新失败", res.error_message, parent=self.root)

    def _start_incremental_update(self, release: UpdateReleaseInfo) -> None:
        if self.busy:
            return
        self._set_busy(True, f"正在增量更新至 v{release.version}...")
        self._append_log(f"[更新] 开始增量更新 v{__version__} -> v{release.version}")

        def _worker() -> None:
            upd_res = self.service.apply_update(
                release,
                progress_cb=lambda msg, cur, tot: self.ui_queue.put(("update_progress", (msg, cur, tot))),
            )
            self.ui_queue.put(("update_applied", upd_res))

        threading.Thread(target=_worker, daemon=True).start()

    def _handle_update_apply_result(self, res: UpdateApplyResult) -> None:
        self._set_busy(False)
        self.footer.set_progress(value=100.0 if res.success else 0.0, indeterminate=False)
        if res.success:
            self._append_log(f"[更新完成] 已原地升级至 v{res.new_version}（源：{res.source_url}）")
            self.header.set_update_available(None)
            self.footer.set_status(f"已更新至 v{res.new_version}，重启管理器即可生效。", fg=STATE_CLEAN_FG)
            if messagebox.askyesno(
                "增量更新完成",
                f"LimbusSkinManager 已安全更新至 v{res.new_version}！\n"
                "你的所有皮肤、设置与 .state 原版备份均完好无损。\n\n"
                "是否立即重启管理器以加载新版本？",
                parent=self.root,
            ):
                try:
                    ws = self.service.get_config().workspace_root
                    restart_manager_gui(ws)
                    self.root.destroy()
                except Exception as exc:
                    messagebox.showwarning(
                        "请手动重启",
                        f"自动拉起新进程失败：{exc}\n请手动关闭窗口后重新打开管理器即可生效。",
                        parent=self.root,
                    )
        else:
            self._append_log(f"[更新失败] {res.error_message}")
            self.footer.set_status("增量更新未完成。", fg=STATE_ERR_FG)
            messagebox.showerror("增量更新未完成", res.error_message, parent=self.root)

    def _on_open_rescue_toolkit(self) -> None:
        if self.busy:
            return
        if self.status_data.get("game_running"):
            messagebox.showwarning("请先关闭游戏", "检测到《边狱公司》正在运行！请先彻底关闭游戏再打开急救箱。", parent=self.root)
            return
        ls = self.status_data.get("lang_status", {}) or {}
        lang_summary = (
            f"已检测 {ls.get('active_lang', '')} ({ls.get('version', 'unknown')})"
            if ls.get("is_detected")
            else "未检测到零协汉化目录"
        )
        show_rescue_toolkit_dialog(
            self.root,
            scale=self.scale,
            core_mods=list(self.status_data.get("core_mods") or []),
            lang_summary=lang_summary,
            on_purge_pids=self._run_purge_personality_cache,
            on_reset_lang=self._run_reset_lang_dir,
        )

    def _run_purge_personality_cache(self, pids: list[int]) -> None:
        self._set_busy(True, "正在精准清理选中角色的 Unity 缓存目录...")

        def _worker() -> None:
            try:
                rep = self.service.purge_personality_cache(pids)
                purged_h = rep["purged_hashes"]
                purged_b = rep["purged_bundles"]
                not_found = rep["not_found_pids"]
                msg_lines = [
                    f"已精准清理 {len(purged_h)} 个缓存目录（覆盖 {len(purged_b)} 个角色资源包）。",
                ]
                if not_found:
                    msg_lines.append(f"未在 catalog_S1.bin 找到编号：{', '.join(str(x) for x in not_found)}")
                msg_lines.extend(
                    [
                        "",
                        "【下一步操作】",
                        "请打开《边狱公司》，在图鉴/编队中看一眼对应角色让游戏重新下载纯净原版，",
                        "退出游戏后回到管理器点击【应用已选皮肤】即可！",
                    ]
                )
                self.ui_queue.put(("log", f"[急救箱·清缓存] PIDs={pids} -> 删除 {len(purged_h)} 个目录 ({', '.join(purged_h[:6])})"))
                self.ui_queue.put(("task_done", (True, "精准缓存清理完成", "清理完成", "\n".join(msg_lines))))
            except Exception as exc:
                self.ui_queue.put(("log", f"[急救箱·清缓存失败] {exc}"))
                self.ui_queue.put(("task_done", (False, "缓存清理失败", "操作未完成", str(exc))))

        threading.Thread(target=_worker, daemon=True).start()

    def _run_reset_lang_dir(self) -> None:
        self._set_busy(True, "正在安全重置零协汉化目录...")

        def _worker() -> None:
            try:
                rep = self.service.reset_lang_directory()
                msg = (
                    f"已安全删除旧汉化目录：{rep['lang_name']}\n"
                    f"（同步清理账本记录 {rep['cleared_ledger_records']} 条）\n\n"
                    "【下一步操作】\n"
                    "请打开【零协汉化工具箱】重新安装一次最新版纯净汉化，\n"
                    "安装完成后回到管理器点击【刷新】并重新【应用已选皮肤】即可！"
                )
                self.ui_queue.put(("log", f"[急救箱·重置汉化] 已移除 {rep['removed_dir']}"))
                self.ui_queue.put(("task_done", (True, "零协汉化目录已重置", "重置完成", msg)))
            except Exception as exc:
                self.ui_queue.put(("log", f"[急救箱·重置汉化失败] {exc}"))
                self.ui_queue.put(("task_done", (False, "重置汉化失败", "操作未完成", str(exc))))

        threading.Thread(target=_worker, daemon=True).start()

    def _on_copy_sanitized_logs(self) -> None:
        raw = self.log_drawer.get_text()
        if not raw:
            messagebox.showinfo("复制脱敏日志", "当前还没有运行日志。", parent=self.root)
            return
        redacted = self.service.sanitize_log_text(raw)
        self.root.clipboard_clear()
        self.root.clipboard_append(redacted)
        self.root.update()
        self.footer.set_status("已将脱敏运行日志复制到剪贴板（用户名与 Steam ID 已隐藏）。", fg=STATE_CLEAN_FG)

    def _on_export_diagnostics(self) -> None:
        if self.busy:
            return
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        out_path = ask_export_diag_path(f"limbus_diag_{stamp}.zip", parent=self.root)
        if out_path is None:
            return
        logs = list(self.session_logs)
        self._set_busy(True, "正在打包脱敏诊断信息...")

        def _worker() -> None:
            try:
                written = self.service.export_diagnostics(out_path, session_logs=logs)
                self.ui_queue.put(("diag_done", (True, f"脱敏诊断包已导出至：{written}")))
            except Exception as exc:
                self.ui_queue.put(("diag_done", (False, f"诊断包导出失败：{exc}")))

        threading.Thread(target=_worker, daemon=True).start()

    def _on_close(self) -> None:
        if self.busy:
            if not messagebox.askyesno(
                "正在写入文件",
                "当前正在执行事务写入，强行关闭可能导致文件不完整。\n确定要立即退出吗？",
                parent=self.root,
            ):
                return
        self.root.destroy()


def run_gui(workspace_root: Path | None = None) -> int:
    enable_windows_dpi_awareness()
    resolved_ws = workspace_root.resolve() if workspace_root is not None else ManagerService().get_config().workspace_root
    temp_risk = detect_temp_launch_risk(resolved_ws)
    if temp_risk:
        root = tk.Tk()
        root.withdraw()
        messagebox.showerror("禁止在临时目录/压缩包内直接运行", temp_risk, parent=root)
        root.destroy()
        return 2
    root = tk.Tk()
    LimbusSkinManagerApp(root, workspace_root=workspace_root)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(run_gui())
