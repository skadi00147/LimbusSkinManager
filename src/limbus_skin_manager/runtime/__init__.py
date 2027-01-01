"""Runtime helpers for process watching and sanitized diagnostic export."""

from .diagnostics import (
    append_persistent_log,
    detect_temp_launch_risk,
    export_diagnostic_zip,
    read_persistent_log,
    sanitize_obj,
    sanitize_text,
)
from .process_watch import ProcessStateChange, ProcessWatcher, is_game_running
from .updater import (
    DEFAULT_GITHUB_REPO,
    UpdateApplyResult,
    UpdateCheckResult,
    UpdateReleaseInfo,
    apply_incremental_update,
    check_for_updates,
    restart_manager_gui,
)

__all__ = [
    "DEFAULT_GITHUB_REPO",
    "ProcessStateChange",
    "ProcessWatcher",
    "UpdateApplyResult",
    "UpdateCheckResult",
    "UpdateReleaseInfo",
    "append_persistent_log",
    "apply_incremental_update",
    "check_for_updates",
    "detect_temp_launch_risk",
    "export_diagnostic_zip",
    "is_game_running",
    "read_persistent_log",
    "restart_manager_gui",
    "sanitize_obj",
    "sanitize_text",
]
