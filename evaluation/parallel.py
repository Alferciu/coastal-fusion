"""Schedule independent campaign seeds without sharing their output files."""

from concurrent.futures import FIRST_COMPLETED, ProcessPoolExecutor, wait
import ctypes
import multiprocessing
import os
from pathlib import Path
import sys
from time import perf_counter


_MIB = 1024**2
_STARTING_WORKER_BYTES = 768 * _MIB


def _read_text(path):
    try:
        return Path(path).read_text(encoding="ascii")
    except (OSError, UnicodeError):
        return ""


def _physical_cores():
    if sys.platform == "win32":
        # RelationProcessorCore returns one variable-length entry per core.
        query = ctypes.windll.kernel32.GetLogicalProcessorInformationEx
        size = ctypes.c_ulong()
        query(0, None, ctypes.byref(size))
        if not size.value:
            return None
        buffer = ctypes.create_string_buffer(size.value)
        if not query(0, buffer, ctypes.byref(size)):
            return None
        offset = cores = 0
        while offset < size.value:
            length = ctypes.c_ulong.from_buffer(buffer, offset + 4).value
            if length < 8 or offset + length > size.value:
                return None
            offset += length
            cores += 1
        return cores or None
    if sys.platform.startswith("linux"):
        cores = set()
        for cpu in os.sched_getaffinity(0):
            root = Path("/sys/devices/system/cpu") / f"cpu{cpu}" / "topology"
            package = _read_text(root / "physical_package_id").strip()
            core = _read_text(root / "core_id").strip()
            if not package or not core:
                return None
            cores.add((package, core))
        return len(cores) or None
    return None


def _available_memory_bytes():
    if sys.platform == "win32":
        class MemoryStatus(ctypes.Structure):
            _fields_ = [
                ("length", ctypes.c_ulong),
                ("load", ctypes.c_ulong),
                ("total_physical", ctypes.c_ulonglong),
                ("available_physical", ctypes.c_ulonglong),
                ("total_page", ctypes.c_ulonglong),
                ("available_page", ctypes.c_ulonglong),
                ("total_virtual", ctypes.c_ulonglong),
                ("available_virtual", ctypes.c_ulonglong),
                ("available_extended_virtual", ctypes.c_ulonglong),
            ]

        status = MemoryStatus()
        status.length = ctypes.sizeof(status)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
            return int(status.available_physical)
    if sys.platform.startswith("linux"):
        available = next(
            (int(row.split()[1]) * 1024 for row in _read_text("/proc/meminfo").splitlines()
             if row.startswith("MemAvailable:")),
            None,
        )
        limit = _read_text("/sys/fs/cgroup/memory.max").strip()
        current = _read_text("/sys/fs/cgroup/memory.current").strip()
        if limit.isdigit() and current.isdigit():
            quota_available = max(0, int(limit) - int(current))
            available = quota_available if available is None else min(available, quota_available)
        return available
    return None


def _available_logical_cores():
    available = os.process_cpu_count() or os.cpu_count() or 1
    if sys.platform.startswith("linux"):
        quota = _read_text("/sys/fs/cgroup/cpu.max").split()
        if len(quota) == 2 and all(value.isdigit() for value in quota) and int(quota[1]):
            available = min(available, max(1, int(quota[0]) // int(quota[1])))
    return available


def _cpu_times():
    """Return idle and total ticks for comparing successive resource samples."""
    if sys.platform == "win32":
        idle = ctypes.c_ulonglong()
        system = ctypes.c_ulonglong()
        user = ctypes.c_ulonglong()
        if ctypes.windll.kernel32.GetSystemTimes(
            ctypes.byref(idle), ctypes.byref(system), ctypes.byref(user)
        ):
            return idle.value, system.value + user.value
    if sys.platform.startswith("linux"):
        rows = _read_text("/proc/stat").splitlines()
        if rows and rows[0].startswith("cpu "):
            values = list(map(int, rows[0].split()[1:9]))
            return sum(values[3:5]), sum(values)
    return None


def _peak_worker_bytes():
    if sys.platform == "win32":
        from coastal_fusion.resource_diagnostics import OwnedProcess

        process = None
        try:
            process = OwnedProcess(os.getpid())
            return process.sample().get("peak_rss_bytes")
        except OSError:
            return None
        finally:
            if process is not None:
                process.close()
    if sys.platform.startswith("linux"):
        import resource

        return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * 1024
    return None


def worker_plan(pending_count: int, workers: int | None) -> dict:
    """Pick a conservative starting point and a limit for the queue."""
    if pending_count < 0 or (workers is not None and workers < 1):
        raise ValueError("Worker counts must be positive and pending jobs cannot be negative.")
    logical = os.cpu_count() or 1
    available = _available_logical_cores()
    physical = _physical_cores()
    available_memory = _available_memory_bytes()
    reserve = (
        max(512 * _MIB, min(2 * 1024 * _MIB, available_memory // 5))
        if available_memory is not None else None
    )
    platform_limit = 61 if sys.platform == "win32" else pending_count
    if workers is None:
        cores = min(physical if physical is not None else max(1, available // 2), available)
        cpu_limit = min(max(1, available - (available >= 4)), cores + (available - cores) // 2)
        memory_limit = (
            max(1, (available_memory - reserve) // _STARTING_WORKER_BYTES)
            if available_memory is not None else 2
        )
        maximum = min(pending_count, cpu_limit, memory_limit, platform_limit)
        initial = min(maximum, max(1, cores * 3 // 4))
        # A first task on a small computer need not wait for a separate wave
        # before the scheduler can use the second available slot.
        if maximum == 2:
            initial = 2
    else:
        maximum = initial = min(pending_count, workers, platform_limit)
    return {
        "mode": "automatic" if workers is None else "manual",
        "requested_workers": workers,
        "pending_jobs": pending_count,
        "logical_cores": logical,
        "available_logical_cores": available,
        "physical_cores": physical,
        "available_memory_bytes": available_memory,
        "memory_reserve_bytes": reserve,
        "estimated_worker_bytes": _STARTING_WORKER_BYTES,
        "initial_workers": initial,
        "max_workers": maximum,
    }


def _execute(execute, job):
    result = execute(job)
    return result, os.getpid(), _peak_worker_bytes()


def run_jobs(jobs, execute, plan, on_result, *, stop_requested=None) -> dict:
    """Feed each idle process a seed and report verified worker results as they arrive."""
    started = perf_counter()
    waiting = iter(jobs)
    target = plan["initial_workers"]
    maximum = plan["max_workers"]
    if not 0 <= target <= maximum or bool(target) != bool(jobs):
        raise ValueError("The worker plan does not match the job queue.")
    remaining = len(jobs)
    peak_active = 0
    peak_memory = None
    processes = set()
    history = []
    sample_start = started
    sample_completed = 0
    previous_cpu = _cpu_times()
    previous_rate = None
    increase_pending = False
    tuning = plan["mode"] == "automatic" and maximum > 1

    def finished(job, payload):
        nonlocal remaining, peak_memory
        result, pid, memory = payload
        on_result(job, result)
        processes.add(pid)
        if memory is not None:
            peak_memory = memory if peak_memory is None else max(peak_memory, memory)
        remaining -= 1

    if maximum <= 1:
        for job in waiting:
            if stop_requested and stop_requested():
                raise KeyboardInterrupt
            peak_active = 1
            finished(job, _execute(execute, job))
    else:
        executor = ProcessPoolExecutor(max_workers=maximum, mp_context=multiprocessing.get_context("spawn"))
        active = {}
        try:
            while remaining:
                pause = stop_requested and stop_requested()
                if pause and not active:
                    raise KeyboardInterrupt
                while not pause and len(active) < min(target, remaining):
                    job = next(waiting)
                    active[executor.submit(_execute, execute, job)] = job
                peak_active = max(peak_active, len(active))
                ready, _ = wait(active, return_when=FIRST_COMPLETED)
                for future in ready:
                    job = active.pop(future)
                    finished(job, future.result())
                sample_completed += len(ready)
                if not tuning or remaining <= target:
                    continue
                available = _available_memory_bytes()
                reserve = plan["memory_reserve_bytes"]
                pressured = available is not None and reserve is not None and available < reserve and target > 1
                if sample_completed < target and not pressured:
                    continue
                now = perf_counter()
                elapsed = now - sample_start
                rate = sample_completed / elapsed if elapsed else 0
                cpu = _cpu_times()
                load = None
                if cpu is not None and previous_cpu is not None and cpu[1] > previous_cpu[1]:
                    load = 1 - (cpu[0] - previous_cpu[0]) / (cpu[1] - previous_cpu[1])
                    load = min(1.0, max(0.0, load))
                estimate = max(plan["estimated_worker_bytes"], (peak_memory or 0) * 5 // 4)
                next_target = target
                reason = "hold"
                if pressured:
                    next_target -= 1
                    reason = "memory_pressure"
                    previous_rate = None
                    increase_pending = False
                elif increase_pending and previous_rate is not None and rate < previous_rate * 1.03:
                    next_target -= 1
                    reason = "throughput_did_not_improve"
                    # Keep sampling for memory pressure, and stop increasing
                    # slots after throughput has levelled off.
                    maximum = next_target
                    increase_pending = False
                elif (target < maximum and remaining > target + 1 and (load is None or load < 0.9)
                      and (available is None or reserve is None or available >= reserve + estimate)):
                    next_target += 1
                    reason = "test_additional_worker"
                    previous_rate = rate
                    increase_pending = True
                else:
                    increase_pending = False
                history.append({
                    "workers": target,
                    "next_workers": next_target,
                    "jobs_finished": sample_completed,
                    "jobs_per_minute": 60 * rate,
                    "cpu_load": load,
                    "available_memory_bytes": available,
                    "reason": reason,
                })
                target = next_target
                sample_start, previous_cpu, sample_completed = now, cpu, 0
        except BaseException:
            executor.terminate_workers()
            raise
        else:
            executor.shutdown()

    elapsed = perf_counter() - started
    return {
        "selected_workers": target,
        "peak_workers": peak_active,
        "worker_processes": len(processes),
        "completed_jobs": len(jobs) - remaining,
        "wall_seconds": elapsed,
        "measured_jobs_per_minute": 60 * (len(jobs) - remaining) / elapsed if elapsed else 0,
        "observed_peak_worker_bytes": peak_memory,
        "adaptation": history,
    }
