# Coastal Fusion

**Maritime simulation, multisensor tracking and experimental analysis for Windows x64**

[Español](README.md) · [Quick start](docs/QUICK_START.md) · [Gallery](docs/GALLERY.md) · [Documentation](docs/README.md) · [Reproducing the study (ES)](docs/REPRODUCIBILIDAD.md)

A radar measures the position of a vessel. An AIS receiver reports its identity. A camera observes a bearing and estimates the vessel class. Each report arrives with a different delay. **What position and supporting information can the system publish at each instant?**

Coastal Fusion lets you explore this question in a controlled environment. It simulates sources, receives their reports over TCP, builds tracks and compares each publication with an independent simulated reference.

![Coastal Fusion composer showing the trail of support vessel TR002, an EO/IR observation and the age of two attributes](docs/images/composer.png)

*The EO/IR report observed at 58 s is incorporated at 59.266 s. The reconstructed curve changes then and the next published point appears at 60 s.* [Open the exported figure](docs/images/age.png)

## First result

**Windows x64.** Download the source code for [v0.6.6](https://github.com/Alferciu/coastal-fusion/releases/tag/v0.6.6) and extract it to a writable folder. Follow the [source setup instructions](#run-from-source). Once the dependencies are installed, open `run_app.bat`. The included scenarios, profiles and maps work offline.

Presentation settings offer **WGS84**, **local ENU** and **UTM**.

1. Open **Simulator** and choose **Cartagena · evaluación integral**, the 290 s example.
2. Activate reception in **Surveillance console**. Return to the simulator and start the run.
3. Select a track and open **Reports** in the Inspector. Compare observation, reception and incorporation times.
4. Open the closed recording in **Analysis**. The [user guide](docs/USER_GUIDE.md) and [walkthrough](docs/QUICK_START.md) cover GOSPA and AoI, combined maps and charts, and editable figures. Press **F1** for offline help in English or Spanish.

### Explore recorded data

The [release page](https://github.com/Alferciu/coastal-fusion/releases/tag/v0.6.6) provides two optional example ZIP files and their checksums in `SHA256SUMS.txt`. Verify each ZIP’s SHA-256, extract it and open its English or Spanish guide.

| File | First step in Analysis |
|---|---|
| `CoastalFusion-0.6.6-Cartagena-6200.zip` | Choose **Open recording…** and select the SQLite file. At 60 s inspect TR002 with **By available groups**. The walkthrough includes the crossing at 81 s. |
| `CoastalFusion-0.6.6-examples-cfc.zip` | Choose **Open campaign… → Compare captures…** and select both CFC files. Compare GOSPA and AoI for baseline seeds 6201 and 6202. |

All three examples use the 915 s scenario. See the [experimental protocol](docs/REPRODUCIBILIDAD.md) to repeat the complete study.

### Run from source

Use Windows x64 with 64-bit Python 3.14, local TCP loopback and writable storage for recordings. The reference environment uses CPython 3.14.5. Run these PowerShell commands from the repository root.

```powershell
py -3.14 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt -c constraints-windows.txt
.\.venv\Scripts\python.exe -m pip check
.\run_app.bat
```

## From scenario to figure

| Workspace | What you can investigate |
|---|---|
| [Simulator](docs/DEMONSTRATION.md) | Edit routes, sensors and observation conditions on offline maps. Generate radar, AIS and EO/IR reports with configurable losses and delays. |
| [Surveillance console](docs/USER_GUIDE.md) | Follow candidate and confirmed tracks. Inspect the observations that contributed, rejected reports and the time since each attribute was last updated. |
| [Analysis](docs/STUDY_WORKSPACE.md) | Replay SQLite recordings, inspect compact CFC states or compare campaign series. Link maps and plots, save editable JSON recipes and export PDF, SVG, PNG and CSV. |

The simulator sends a [subset of SAPIENT](docs/SAPIENT_SUBSET.md) using Protocol Buffers over local TCP. The receiver validates messages, applies a timing policy and coordinates association, estimation and track management. The simulated reference is reserved for evaluation. [Architecture and data flow](docs/ARCHITECTURE.md)

The project implements the scenario models, source and tracker integration, timing policies, causal recording, campaign comparisons and figure composer. It uses **Stone Soup** for tracking, **NumPy and SciPy** for numerical operations, **PySide6/Qt and pyqtgraph** for the interface and **Matplotlib** for figures. SAPIENT schemas, libraries and geographic data carry [their own credits and terms](docs/ATTRIBUTIONS.md).

## Reading an experiment

- **Timing policy.** Immediate processing, grouping available reports and periodic cycles change when an observation enters the tracker. Within each campaign condition and seed, all variants use the same input.
- **GOSPA** measures set error in metres under the study configuration. It accounts for localisation, missed objects and false tracks. With `p = 2`, costs in m² are added before taking the square root.
- **Age of Information (AoI)** measures seconds since the origin of the latest incorporated data for an attribute. Position age can grow while predictions continue. Always check the number of tracks contributing to the mean.

![Mean GOSPA over time in the baseline condition for 0.52 s groups and 1 s cycles across 100 seeds](docs/images/campaign.png)

The Cartagena study uses a [915 s scenario](docs/reproduction/cartagena_evaluacion_definitiva.json), five conditions, seeds 6200–6299 and six variants. In the baseline condition, the mean paired GOSPA difference **1 s cycle minus 0.52 s groups** was **−0.594 m** (95% CI −0.614 to −0.573 m, 100 pairs). This comparison describes that particular scenario and metric.

[Paired results](docs/images/paired.png) · [From seed 6200 to the complete study (ES)](docs/REPRODUCIBILIDAD.md) · [Population and weighting](docs/EXPERIMENTS.md)

## Tests and build

Install the development tools in the same environment. This example checks help, scenarios and maps. The [validation guide](docs/VALIDATION.md) explains how to run the full test suite.

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt -c constraints-windows.txt
.\.venv\Scripts\python.exe -m pytest -q tests/desktop/test_help_topics.py tests/editor/test_scenario_catalog.py tests/maps/test_offline_atlas.py
```

You can also [build a Windows executable locally](docs/VALIDATION.md#local-windows-build) with PyInstaller.

## Repository map

| Path | Contents |
|---|---|
| [main.py](main.py) · [coastal_fusion/](coastal_fusion/) | Desktop and CLI entry points, simulation, reception, tracking and analysis |
| [proto/](proto/) · [sapient_msg/](sapient_msg/) | Third-party schemas and generated Python modules |
| [scenarios/Examples/](scenarios/Examples/) · [profiles/](profiles/) · [assets/](assets/) | Scenarios, sensor profiles, offline maps and notices |
| [evaluation/](evaluation/) · [docs/reproduction/](docs/reproduction/) | Evaluator, study scenario and reproduction arguments |
| [tests/](tests/) · [validation/](validation/) · [scripts/](scripts/) | Tests, controlled cases, build and verification tools |
| [docs/](docs/README.md) · [Release notes](CHANGELOG.md) | Guides and version information |

## Scope and authorship

**Álvaro Fernández Ciudad** · [Alferciu](https://github.com/Alferciu). An academic, experimental demonstrator using simulated inputs. It has no certification for operational surveillance, navigation or collision avoidance. Interoperability is limited to the tested profile. See [limitations](docs/LIMITATIONS.md).

## License and commercial use

**Publicly viewable source (source available).** The [noncommercial license](LICENSE) permits noncommercial personal, teaching and academic research use, replication of experiments and free sharing of improvements with attribution under the same terms. The [Spanish text](LICENSE.es.md) prevails. See the [authorship notice](NOTICE).

Commercial exploitation, including product integration, corporate R&D and commercial services, requires prior written permission. To request it, open a [project issue](https://github.com/Alferciu/coastal-fusion/issues) addressed to **Alferciu** with a general description of the intended use. Omit private or confidential information.

[Third-party software, standards and resources](THIRD_PARTY_NOTICES.md) retain their own terms. See [attributions](docs/ATTRIBUTIONS.md) and [map credits](assets/maps/NOTICE.txt). The academic dissertation has independent terms.
