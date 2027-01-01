"""Zero-subprocess Win32 process detection and state-transition watcher."""

from __future__ import annotations

import ctypes
import os
from ctypes import wintypes
from dataclasses import dataclass

_TH32CS_SNAPPROCESS = 0x00000002
_INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
_MAX_PATH = 260
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_STILL_ACTIVE = 259


if os.name == "nt":

    class _PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD),
            ("th32DefaultHeapID", ctypes.c_size_t),
            ("th32ModuleID", wintypes.DWORD),
            ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD),
            ("pcPriClassBase", wintypes.LONG),
            ("dwFlags", wintypes.DWORD),
            ("szExeFile", wintypes.WCHAR * _MAX_PATH),
        ]

    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    _kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    _kernel32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PROCESSENTRY32W)]
    _kernel32.Process32FirstW.restype = wintypes.BOOL
    _kernel32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PROCESSENTRY32W)]
    _kernel32.Process32NextW.restype = wintypes.BOOL
    _kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    _kernel32.CloseHandle.restype = wintypes.BOOL
    _kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    _kernel32.OpenProcess.restype = wintypes.HANDLE
    _kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    _kernel32.GetExitCodeProcess.restype = wintypes.BOOL


def _is_pid_still_active(pid: int) -> bool:
    """Confirm a matched PID has not already exited (guards against zombie process shells)."""
    if os.name != "nt" or pid <= 0:
        return False
    handle = _kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
    if not handle:
        # Cannot query due to access rights; fail-safe to True since cntThreads > 0 already passed.
        return True
    try:
        code = wintypes.DWORD(0)
        if _kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
            return int(code.value) == _STILL_ACTIVE
        return True
    finally:
        _kernel32.CloseHandle(handle)


def is_game_running(process_name: str = "LimbusCompany.exe") -> bool:
    """Return True if process_name has an active (non-zombie) running process."""
    if os.name != "nt":
        return False

    target = process_name.strip().lower()
    if not target:
        return False

    snap = _kernel32.CreateToolhelp32Snapshot(_TH32CS_SNAPPROCESS, 0)
    if snap == _INVALID_HANDLE_VALUE or not snap:
        return False

    try:
        entry = _PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(_PROCESSENTRY32W)
        if not _kernel32.Process32FirstW(snap, ctypes.byref(entry)):
            return False
        while True:
            if entry.szExeFile.lower() == target:
                # Ignore Windows kernel zombie process shells (0 threads or already exited)
                if int(entry.cntThreads) > 0 and _is_pid_still_active(int(entry.th32ProcessID)):
                    return True
            if not _kernel32.Process32NextW(snap, ctypes.byref(entry)):
                break
        return False
    finally:
        _kernel32.CloseHandle(snap)


@dataclass(frozen=True)
class ProcessStateChange:
    """Represents a polled state change for the target game process."""

    running: bool
    changed: bool
    became_stopped: bool
    became_running: bool


class ProcessWatcher:
    """Tracks LimbusCompany.exe running transitions across background polls."""

    def __init__(self, process_name: str = "LimbusCompany.exe") -> None:
        self.process_name = process_name
        self._last_running: bool | None = None

    def set_initial(self, running: bool) -> None:
        self._last_running = running

    def poll(self) -> ProcessStateChange:
        current = is_game_running(self.process_name)
        prev = self._last_running
        self._last_running = current
        if prev is None:
            return ProcessStateChange(
                running=current,
                changed=False,
                became_stopped=False,
                became_running=False,
            )
        return ProcessStateChange(
            running=current,
            changed=(current != prev),
            became_stopped=(prev and not current),
            became_running=(not prev and current),
        )
