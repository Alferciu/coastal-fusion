# Windows setup, verification and packaging

[Overview](../README.en.md) · [Test cases](../tests/) · [Scientific parameters](SCIENTIFIC_PARAMETERS.md) · [Study protocol (ES)](REPRODUCIBILIDAD.md) · [Notices](ATTRIBUTIONS.md)

## Choose an environment

The reference build uses CPython 3.14.5 x64 on Windows. Use PowerShell from the checkout root and a writable local folder. A desktop session is needed for interactive checks. Simulation and reception communicate over TCP loopback. Reading the packaged atlas requires no map download. The Python launcher below targets 64-bit Python 3.14 on the reference system.

```powershell
py -3.14 -m venv .venv
$python = ".\.venv\Scripts\python.exe"
& $python -c "import sys,struct; print(sys.version,struct.calcsize('P')*8)"
& $python -m pip install -r requirements.txt -c constraints-windows.txt
& $python -m pip check
& $python main.py --version
& $python main.py --help
```

Start the GUI with `.\run_app.bat` or `& $python main.py`. See the [walkthrough](QUICK_START.md) for a first recording. The [runtime requirements](../requirements.txt) include the tracker, geodesy, plotting, Qt and Protocol Buffers. Generated [SAPIENT bindings](../sapient_msg/) and the atlas are already present. Regenerating them is a separate maintenance task.

The [constraints](../constraints-windows.txt) pin versions when a package is required. They also list optional packages present on the reference system. The [development requirements](../requirements-dev.txt) include the runtime plus pytest, pytest-qt, grpcio-tools, PyInstaller and its hook package. For offline installation, supply `--no-index --find-links <wheel-directory>` to pip with matching Windows wheels for all dependencies.

## Tests

```powershell
& $python -m pip install -r requirements-dev.txt -c constraints-windows.txt
& $python -m pip check
& $python -m pytest -q tests/desktop/test_help_topics.py tests/editor/test_scenario_catalog.py tests/maps/test_offline_atlas.py
```

Use a fresh shell with default application paths. The path tests check how the launcher picks a data folder. Setting `COASTAL_FUSION_DATA_DIR` or `COASTAL_FUSION_CACHE_DIR` externally can change those expectations.

Run `& $python -m pytest -q` for the full suite. This includes local TCP sessions, controlled simulation, recording, scientific fixtures and desktop integration. Some checks require Windows focus, native shortcuts and access to the operating system's TCP ownership table. An offscreen Qt run covers only part of the display behaviour.

| Question | Where to check |
|---|---|
| Did the correct observations enter tracking? | [Receiver](../tests/reception/) · [Tracking](../tests/tracking/) · [AIS schedule and oracle](../tests/simulation/test_ais_schedule_and_oracle.py) |
| Are the coordinate system and reference layers consistent? | [Map tests](../tests/maps/) · [Geography](LOCAL_GEOGRAPHY.md) |
| Are partial populations, map views and paired comparisons preserved? | [Analysis](../tests/analysis/) · [Analysis contracts](ANALYSIS_CONTRACT.md) |
| Do launch, storage and packaging respect existing installations? | [Desktop tests](../tests/desktop/) · [Distribution checks](../tests/release/) |

For an end-to-end manual check, run the [six-vessel demonstration](DEMONSTRATION.md). Check a trace during a radar gap, compare the report times in the Inspector, close the recording and reopen it in Analysis. Confirm the positions at the same instant, inspect GOSPA components and distinguish published AoI markers from reconstruction. Save a figure configuration and reopen it with the original input available. For an experimental check, compare the paired differences, sign and sample size against the [study controls](REPRODUCIBILIDAD.md).

## Direct reception and replay

Enable reception, start the simulator and inspect the contribution of the
individual reports. In normal mode stop reception to close the capture. In
Test mode allow the post-emission maintenance interval to finish. Wait for
evaluation to complete and inspect the recorded reference in Analysis.
Hiding the reference in the Console only changes its display.

For a separate causal check, use a closed live recording with its original
input sequence. Set `$capture` to that file and run
`& $python -B main.py replay $capture`. The command checks report decisions,
incorporation, expiry and publications through the receiver. Ordinary
Analysis playback reads the results already stored in the recording.
See [how the receiver handles time](ARCHITECTURE.md).

## Local Windows build

To build an executable with PyInstaller, use a clean checkout and install the
development requirements described above. Run the following commands in order
and stop if any command fails. The output folder is `build/candidate/v0.6.6/`.
You can run Coastal Fusion from source without building an executable.

```powershell
& $python -B scripts/version_support.py --project-root . --provenance
& $python -B scripts/audit_windows_package.py --capture
.\scripts\build_windows.ps1
& $python -B scripts/audit_windows_package.py
```

The [build script](../scripts/build_windows.ps1) reads [the specification](../CoastalFusion.spec), the [resource inventory](../packaging-data.json) and the project version. The [package check](../scripts/audit_windows_package.py) compares the output with the inputs recorded before compilation. File bytes, including text line endings, affect the digest. A new compilation may produce different hashes.

### Distribution requirements

The project licence covers the original contributions. For any binary distribution,
consult the [third-party notices](../THIRD_PARTY_NOTICES.md) and [component licences](ATTRIBUTIONS.md).
Keep the executable, `_internal`, `build-info.json` and `THIRD_PARTY_NOTICES.txt` together.
Keep diagnostic logs, settings and personal recordings outside the distribution.

### Check a local build

Open a fresh PowerShell session in the output folder. The following diagnostic
opens the included examples, switches help languages and checks a mixed retention
plan without running a campaign. Use a new output directory.

```powershell
$p = Start-Process -FilePath '.\CoastalFusion.exe' -ArgumentList 'verify-analysis --output check-01' -Wait -PassThru
$p.ExitCode
Get-Content .\check-01\result.json -Raw | ConvertFrom-Json | Select-Object passed,software,frozen,platform,scale
```

Expect exit code 0, `passed` and `frozen` true, and software version 0.6.6. Optional inputs are `--recording` for a closed SQLite file with ages, `--batch` for a campaign summary with its series, `--compact` for a retained capture and repeated `--recipe` arguments for editable figures with accessible sources. The diagnostic exports and reopens those figures under the new directory. Check for local paths in logs and screenshots before sharing them.

Check the file signatures, imports and notices before distributing a binary. A successful build verifies technical compatibility only. The [third-party conditions](ATTRIBUTIONS.md) apply separately.
