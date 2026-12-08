import ctypes
import os
import signal
import sys
from ctypes import wintypes
from subprocess import Popen
from typing import Any


class _BasicLimits(ctypes.Structure):
    _fields_ = [
        ("process_time", ctypes.c_longlong),
        ("job_time", ctypes.c_longlong),
        ("flags", wintypes.DWORD),
        ("min_working_set", ctypes.c_size_t),
        ("max_working_set", ctypes.c_size_t),
        ("active_process_limit", wintypes.DWORD),
        ("affinity", ctypes.c_size_t),
        ("priority_class", wintypes.DWORD),
        ("scheduling_class", wintypes.DWORD),
    ]


class _ExtendedLimits(ctypes.Structure):
    _fields_ = [
        ("basic", _BasicLimits),
        ("io_counters", ctypes.c_ulonglong * 6),
        ("process_memory", ctypes.c_size_t),
        ("job_memory", ctypes.c_size_t),
        ("peak_process_memory", ctypes.c_size_t),
        ("peak_job_memory", ctypes.c_size_t),
    ]


def _win_function(api, name, args, result):
    function = getattr(api, name)
    function.argtypes = args
    function.restype = result
    return function


class ProcessGroup:
    """Group termination for trusted programs. This is not a security sandbox."""

    close_handle: Any

    def __init__(self, process: Popen[bytes]) -> None:
        self.process = process
        self.job: Any = None
        if os.name == "nt":
            self._assign_windows_job()

    def _assign_windows_job(self) -> None:
        if sys.platform != "win32":
            raise OSError("Windows process groups require Windows.")
        api = ctypes.WinDLL("kernel32", use_last_error=True)
        handle, dword, boolean = wintypes.HANDLE, wintypes.DWORD, wintypes.BOOL
        create = _win_function(api, "CreateJobObjectW", [ctypes.c_void_p, wintypes.LPCWSTR], handle)
        configure = _win_function(
            api,
            "SetInformationJobObject",
            [handle, ctypes.c_int, ctypes.c_void_p, dword],
            boolean,
        )
        open_process = _win_function(api, "OpenProcess", [dword, boolean, dword], handle)
        assign = _win_function(api, "AssignProcessToJobObject", [handle, handle], boolean)
        self.close_handle = _win_function(api, "CloseHandle", [handle], boolean)
        job = create(None, None)
        if not job:
            raise OSError("Could not create runner process group.")
        limits = _ExtendedLimits()
        limits.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        process_handle = None
        try:
            if not configure(job, 9, ctypes.byref(limits), ctypes.sizeof(limits)):
                raise OSError("Could not configure runner process group.")
            process_handle = open_process(0x0101, False, self.process.pid)
            if not process_handle or not assign(job, process_handle):
                raise OSError("Could not attach the runner to its process group.")
            self.job = job
        finally:
            if process_handle:
                self.close_handle(process_handle)
            if not self.job:
                self.close_handle(job)

    def kill(self) -> None:
        if self.job is not None:
            self.close_handle(self.job)
            self.job = None
        elif sys.platform != "win32" and os.name == "posix":
            try:
                os.killpg(self.process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
