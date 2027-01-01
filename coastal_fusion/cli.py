"""Current desktop and headless entry points using the shared TCP services."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if args[:1] == ["campaign"]:
        from evaluation.launcher import launch

        return launch(args[1:])
    from . import __version__
    from .project_paths import (BATCH_EXPORT_DIRECTORY, configure_runtime, individual_recordings_directory,
                                recordings_directory, require_within)
    from .temporal import DEFAULT_DATA_GROUP_WAIT
    parser = argparse.ArgumentParser(description="Coastal multisensor SAPIENT demonstrator")
    parser.add_argument("--version", action="version", version=__version__)
    commands = parser.add_subparsers(dest="command")
    commands.add_parser("campaign", help="Configure, check or resume a campaign (campaign --help)")
    data_port, control_port = (50176, 50177) if "-" in __version__ else (50000, 50001)
    run = commands.add_parser("run", help="Run one reproducible local TCP experiment and save SQLite")
    run.add_argument("configuration", type=Path)
    run.add_argument("--output", type=Path)
    receive = commands.add_parser("receive", help="Receive independent SAPIENT sources without Qt")
    receive.add_argument("--configuration", type=Path, help="Local receiver configuration and public source context")
    receive.add_argument("--host", default="127.0.0.1")
    receive.add_argument("--port", type=int, default=data_port)
    receive.add_argument("--control-port", type=int, default=control_port)
    receive.add_argument("--test-mode", action="store_true", help="Record each accelerated experiment in its own file")
    receive.add_argument("--seconds", type=float, default=0, help="Wall-time limit; zero listens until interrupted")
    receive.add_argument("--output", type=Path)
    for follower in (run, receive):
        follower.add_argument("--policy", choices=("immediate", "available", "reference"),
                              help="Processing immediately, by available groups (available), or by cycles (reference)")
        follower.add_argument("--cycle", type=float, metavar="SECONDS", help="Processing period for cycles")
        follower.add_argument("--group-wait", type=float, metavar="SECONDS",
                              help="Available-group wait from the first complete, valid report. "
                                   f"Default without a configured wait: {DEFAULT_DATA_GROUP_WAIT:g} s.")
    simulate = commands.add_parser("simulate", help="Run independent local TCP sources against a receiver")
    simulate.add_argument("configuration", type=Path)
    simulate.add_argument("--host", default="127.0.0.1")
    simulate.add_argument("--port", type=int, default=data_port)
    simulate.add_argument("--control-port", type=int, default=control_port)
    simulate.add_argument("--test-mode", action="store_true", help="Use the simulated clock, including at a rate of 1")
    mode = simulate.add_mutually_exclusive_group()
    mode.add_argument("--continuous", action="store_true")
    mode.add_argument("--repeat", action="store_true")
    simulate.add_argument("--rate", type=float, default=1, help="Rates other than 1 enable the simulated clock; 0 is unpaced")
    simulate.add_argument("--seconds", type=float, default=0, help="Optional wall-time limit")
    simulate.add_argument("--output", type=Path)
    verify = commands.add_parser("verify-current", help="Check desktop workflows locally")
    verify.add_argument("--output", type=Path, required=True)
    storage = commands.add_parser("verify-storage", help="Verify the desktop file workflow inside the workspace")
    storage.add_argument("--output", type=Path, required=True)
    diagnose = commands.add_parser("verify-analysis", help="Check desktop analysis with existing local sources")
    diagnose.add_argument("--output", type=Path, required=True, help="New, empty evidence location")
    diagnose.add_argument("--recording", type=Path)
    diagnose.add_argument("--batch", type=Path)
    diagnose.add_argument("--compact", type=Path)
    diagnose.add_argument("--recipe", type=Path, action="append", default=[])
    replay = commands.add_parser("replay", help="Replay a closed causal capture and compare its live results")
    replay.add_argument("recording", type=Path)
    replay.add_argument("--output", type=Path, help="Keep the replay in a new SQLite file")
    replay.add_argument("--summary", type=Path, help="Write the comparison to a new JSON file")
    batch = commands.add_parser("analyze-batch", help="Export tables and figures from a recorded statistical batch")
    batch.add_argument("directory", type=Path, help="Batch directory containing series.csv and campaign-summary.json")
    batch.add_argument("--output", type=Path,
                       help=f"Custom export directory. Defaults to {BATCH_EXPORT_DIRECTORY} inside the batch.")
    batch.add_argument("--time-window", nargs=2, type=float, metavar=("START", "END"),
                       help="Restrict the illustrative time-series figure to these publication times in seconds.")
    arguments = parser.parse_args(argv)
    output = None
    try:
        if arguments.command == "verify-analysis":
            # Keep diagnostics completely separate from the user's saved settings.
            import os
            location = arguments.output.resolve()
            location.mkdir(parents=True, exist_ok=False)
            output = location
            os.environ["COASTAL_FUSION_DATA_DIR"] = str(output / "data")
            os.environ["COASTAL_FUSION_CACHE_DIR"] = str(output / "data" / "indexes")
            configure_runtime()
            from .distribution_check import verify_analysis
            return verify_analysis(arguments, output)
        if arguments.command == "replay":
            from .causal_replay import compare_capture
            scratch = recordings_directory()
            destination = arguments.output.resolve() if arguments.output else None
            summary_path = arguments.summary.resolve() if arguments.summary else None
            if summary_path is not None and (summary_path.exists() or summary_path == destination):
                raise ValueError("Replay summary must be a new file distinct from the replay output.")
            scratch.mkdir(parents=True, exist_ok=True)
            try:
                summary = compare_capture(arguments.recording.resolve(), destination, scratch_directory=scratch)
            except Exception as error:
                summary = {"identical": False, "error": str(error)}
            result = json.dumps(summary, indent=2)
            if summary_path is not None:
                summary_path.parent.mkdir(parents=True, exist_ok=True)
                with summary_path.open("x", encoding="utf-8") as file:
                    file.write(result + "\n")
            print(result)
            return 0 if summary["identical"] else 1
        configure_runtime()
        if arguments.command == "analyze-batch":
            from .batch_statistics import analyze_batch, export_batch
            directory = arguments.directory.resolve()
            series = require_within("series.csv", directory)
            summary_path = require_within("campaign-summary.json", directory)
            destination = (arguments.output.resolve() if arguments.output is not None
                           else require_within(BATCH_EXPORT_DIRECTORY, directory))
            reuse = destination.is_dir() and arguments.output is None
            if destination.exists() and not reuse:
                raise ValueError("Choose a new directory for the batch tables and figures.")
            if reuse and arguments.time_window is not None:
                raise ValueError("Specify a new --output directory to export a different time window.")
            result = analyze_batch(series, summary_path)
            if not reuse:
                export_batch(result, destination, time_window=arguments.time_window)
            print(json.dumps({"output": str(destination), "reused": reuse, "passed": True}, indent=2))
            return 0
        if arguments.command is not None:
            path = arguments.output if arguments.output is not None else individual_recordings_directory()
            output = arguments.output = path.resolve()
        if arguments.command in {None, "verify-current", "verify-storage"}:
            from .i18n import configure_qt_settings
            configure_qt_settings()
        if arguments.command is None:
            from .product_window import launch_product_gui
            return launch_product_gui()
        if arguments.command in {"verify-current", "verify-storage"}:
            if arguments.command == "verify-storage":
                from .storage_verification import verify_storage as verify_desktop
            else:
                from .current_verification import verify_current as verify_desktop
            summary = verify_desktop(arguments.output)
            print(json.dumps(summary, indent=2))
            return 0 if summary["passed"] else 1
        from .service_cli import receive_command, run_command, simulate_command
        action = {"receive": receive_command, "simulate": simulate_command, "run": run_command}[arguments.command]
        return action(arguments)
    except Exception as error:
        if getattr(sys, "frozen", False) and output is not None:
            output.mkdir(parents=True, exist_ok=True)
            import traceback
            require_within("error.txt", output).write_text(traceback.format_exc(), encoding="utf-8")
        elif getattr(sys, "frozen", False) and arguments.command is None:
            from ctypes import windll
            windll.user32.MessageBoxW(None, str(error), "Coastal Fusion", 0x10)
        else:
            print(f"Operation failed: {error}", file=sys.stderr)
        return 1
