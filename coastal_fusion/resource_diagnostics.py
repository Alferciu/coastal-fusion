"""Windows counters restricted to explicitly owned diagnostic process IDs.

No process command lines, user files or system-wide CPU/disk activity are read.
The process/thread/TCP tables are filtered immediately to the supplied PID tree.
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes
import socket
import struct

kernel = ctypes.WinDLL("kernel32", use_last_error=True)
psapi = ctypes.WinDLL("psapi", use_last_error=True)
iphlpapi = ctypes.WinDLL("iphlpapi", use_last_error=True)
kernel.OpenProcess.restype = wintypes.HANDLE
kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
kernel.CloseHandle.argtypes = [wintypes.HANDLE]
kernel.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
kernel.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
kernel.GetProcessTimes.argtypes = [wintypes.HANDLE]+[ctypes.POINTER(wintypes.FILETIME)]*4
kernel.GetProcessHandleCount.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]


class MemoryCounters(ctypes.Structure):
    _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD)] + [
        (name, ctypes.c_size_t) for name in ("PeakWorkingSetSize", "WorkingSetSize", "QuotaPeakPagedPoolUsage", "QuotaPagedPoolUsage",
        "QuotaPeakNonPagedPoolUsage", "QuotaNonPagedPoolUsage", "PagefileUsage", "PeakPagefileUsage")]


class IoCounters(ctypes.Structure):
    _fields_ = [(name, ctypes.c_ulonglong) for name in ("ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
                  "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]


class ProcessEntry(ctypes.Structure):
    _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ProcessID", wintypes.DWORD),
                ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
                ("th32ParentProcessID", wintypes.DWORD), ("pcPriClassBase", wintypes.LONG), ("dwFlags", wintypes.DWORD),
                ("szExeFile", wintypes.WCHAR*260)]


class ThreadEntry(ctypes.Structure):
    _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ThreadID", wintypes.DWORD),
                ("th32OwnerProcessID", wintypes.DWORD), ("tpBasePri", wintypes.LONG), ("tpDeltaPri", wintypes.LONG), ("dwFlags", wintypes.DWORD)]


class Tcp4Row(ctypes.Structure):
    _fields_ = [(name, wintypes.DWORD) for name in ("state", "local_address", "local_port", "remote_address", "remote_port", "pid")]


class Tcp6Row(ctypes.Structure):
    _fields_ = [("local_address", ctypes.c_ubyte*16), ("local_scope", wintypes.DWORD), ("local_port", wintypes.DWORD),
                ("remote_address", ctypes.c_ubyte*16), ("remote_scope", wintypes.DWORD), ("remote_port", wintypes.DWORD),
                ("state", wintypes.DWORD), ("pid", wintypes.DWORD)]


psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(MemoryCounters), wintypes.DWORD]
kernel.GetProcessIoCounters.argtypes = [wintypes.HANDLE, ctypes.POINTER(IoCounters)]
kernel.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(ProcessEntry)]
kernel.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(ProcessEntry)]
kernel.Thread32First.argtypes = [wintypes.HANDLE, ctypes.POINTER(ThreadEntry)]
kernel.Thread32Next.argtypes = [wintypes.HANDLE, ctypes.POINTER(ThreadEntry)]


def _ticks(value):
    return (value.dwHighDateTime << 32) | value.dwLowDateTime


class OwnedProcess:
    def __init__(self, pid):
        self.pid = int(pid)
        self.handle = kernel.OpenProcess(0x1000 | 0x0400 | 0x0010 | 0x100000, False, self.pid)
        if not self.handle:
            raise ctypes.WinError()
        self.creation = None
        self.last = None

    def sample(self):
        if self.handle is None:
            return {"pid": self.pid, "alive": False}
        creation, exit_time, user, system = [wintypes.FILETIME() for _ in range(4)]
        if not kernel.GetProcessTimes(self.handle, ctypes.byref(creation), ctypes.byref(exit_time), ctypes.byref(system), ctypes.byref(user)):
            raise ctypes.WinError()
        self.creation = _ticks(creation)
        alive = kernel.WaitForSingleObject(self.handle, 0) == 258
        result = {"pid": self.pid, "alive": alive, "creation_ticks": self.creation,
                  "cpu_seconds": (_ticks(user)+_ticks(system))/10_000_000}
        io = IoCounters()
        if kernel.GetProcessIoCounters(self.handle, ctypes.byref(io)):
            result["io"] = {name: int(getattr(io, name)) for name, _ in io._fields_}
        if alive:
            memory = MemoryCounters()
            memory.cb = ctypes.sizeof(memory)
            if not psapi.GetProcessMemoryInfo(self.handle, ctypes.byref(memory), memory.cb):
                raise ctypes.WinError()
            handles = wintypes.DWORD()
            if not kernel.GetProcessHandleCount(self.handle, ctypes.byref(handles)):
                raise ctypes.WinError()
            result.update(rss_bytes=int(memory.WorkingSetSize), peak_rss_bytes=int(memory.PeakWorkingSetSize),
                          pagefile_bytes=int(memory.PagefileUsage), handle_count=handles.value)
        else:
            result.update(rss_bytes=0, handle_count=0, exit_ticks=_ticks(exit_time))
            # A diagnostic handle must not itself retain the dead process object.
            kernel.CloseHandle(self.handle)
            self.handle = None
        self.last = result
        return result

    def close(self):
        if self.handle is not None:
            kernel.CloseHandle(self.handle)
            self.handle = None


def owned_children(owned_pids):
    snapshot = kernel.CreateToolhelp32Snapshot(2, 0)
    if snapshot == wintypes.HANDLE(-1).value:
        raise ctypes.WinError()
    records = []
    try:
        entry = ProcessEntry()
        entry.dwSize = ctypes.sizeof(entry)
        more = kernel.Process32FirstW(snapshot, ctypes.byref(entry))
        while more:
            records.append((int(entry.th32ProcessID), int(entry.th32ParentProcessID)))
            more = kernel.Process32NextW(snapshot, ctypes.byref(entry))
    finally:
        kernel.CloseHandle(snapshot)
    result = set(owned_pids)
    changed = True
    while changed:
        changed = False
        for pid, parent in records:
            if parent in result and pid not in result:
                result.add(pid)
                changed = True
    return result


def owned_threads(owned_pids):
    result = {pid: [] for pid in owned_pids}
    snapshot = kernel.CreateToolhelp32Snapshot(4, 0)
    if snapshot == wintypes.HANDLE(-1).value:
        raise ctypes.WinError()
    try:
        entry = ThreadEntry()
        entry.dwSize = ctypes.sizeof(entry)
        more = kernel.Thread32First(snapshot, ctypes.byref(entry))
        while more:
            if entry.th32OwnerProcessID in result:
                result[entry.th32OwnerProcessID].append(int(entry.th32ThreadID))
            more = kernel.Thread32Next(snapshot, ctypes.byref(entry))
    finally:
        kernel.CloseHandle(snapshot)
    return result


def owned_tcp(owned_pids, known_endpoints):
    own, time_wait = [], []
    for family, row_type in ((socket.AF_INET, Tcp4Row), (socket.AF_INET6, Tcp6Row)):
        size = wintypes.ULONG()
        status = iphlpapi.GetExtendedTcpTable(None, ctypes.byref(size), False, family, 5, 0)
        if status not in (0, 122):
            raise OSError(status, "Cannot query the TCP ownership table.")
        buffer = ctypes.create_string_buffer(max(4, size.value))
        status = iphlpapi.GetExtendedTcpTable(buffer, ctypes.byref(size), False, family, 5, 0)
        if status:
            raise OSError(status, "Cannot query the TCP ownership table.")
        count = wintypes.DWORD.from_buffer(buffer).value
        for index in range(count):
            row = row_type.from_buffer_copy(buffer, 4+index*ctypes.sizeof(row_type))
            if row.pid not in owned_pids and not (row.pid == 0 and row.state == 11 and known_endpoints):
                continue
            if family == socket.AF_INET:
                local = socket.inet_ntoa(struct.pack("<I", row.local_address))
                remote = socket.inet_ntoa(struct.pack("<I", row.remote_address))
            else:
                local, remote = socket.inet_ntop(family, bytes(row.local_address)), socket.inet_ntop(family, bytes(row.remote_address))
            endpoint = (family, local, socket.ntohs(row.local_port & 0xffff), remote, socket.ntohs(row.remote_port & 0xffff))
            if row.pid in owned_pids:
                known_endpoints.add(endpoint)
                own.append({"pid": row.pid, "state": row.state, "endpoint": list(endpoint)})
            elif endpoint in known_endpoints:
                time_wait.append({"pid": 0, "state": 11, "endpoint": list(endpoint)})
    return {"owned_sockets": own, "kernel_time_wait_for_previous_endpoints": time_wait}
