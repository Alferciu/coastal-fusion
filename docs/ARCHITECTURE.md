# Coastal Fusion architecture

## Entry points and resources

`main.py` delegates to `coastal_fusion.cli`. The desktop entry point creates
one `ProductWindow` with three workspaces for surveillance, simulation and analysis. The command-line receiver and simulator use the same `ReceptionService`
and `SimulatorService` as the desktop. A reproducible command-line run also uses
these services over real local TCP.

Scenarios, sensor profiles and offline maps are located relative to the application.
Changing the working directory leaves those resources available.

The default data folder is `CoastalFusion-data` beside the launcher. Settings
are stored under `configuration`. Individual recordings go to
`recordings/Individuales` and batches go to `recordings/Lotes`.
Set `COASTAL_FUSION_DATA_DIR` to an absolute writable path before startup
to choose another location.

For source checkouts that share recordings, an optional local file named
`.coastal-workspace` can contain the single name of an existing sibling
directory. This puts recordings under `recordings` and settings under
`Configuracion` in that directory. The environment variable takes precedence.
Standalone builds ignore this file. Keep the file outside version control.

Explicit file and batch paths from the command line can point outside the
installation. Relative explicit output paths start at the working directory.
The [batch runner](BATCH_RESULTS.md) captures each scenario, condition and seed
once on the same TCP transport, and replays its tape through the same tracking
coordinator for all requested variants.

### Campaign scheduling and recovery

The source evaluator runs one scenario per invocation and can evaluate
several input conditions against the same seed list. It assigns condition and
seed pairs from a shared queue to separate processes. Each worker completes the
capture and variants for one pair with its own local TCP endpoints. The default
schedule considers the available CPU and memory, the pending work and measured
throughput. `--workers N` sets a shared manual limit across all conditions.

The coordinator retains the execution plan and verified checkpoints in the
batch folder. `--resume-batch DIRECTORY` validates those checkpoints and
schedules the remaining condition and seed pairs. After verification, the
coordinator writes the series in a fixed order by scenario, condition ID,
numeric seed, variant and publication time. The variant order is Immediate,
By available groups and cycles in ascending period. The coordinator commits
the summary and exports tables and figures alongside the retained recordings.
Analysis uses the same condition and variant order for serial, parallel and
resumed batches.

The controlled scenarios in `tests/fixtures/scientific` provide repeatable inputs
for scientific tests. The desktop examples are in `scenarios/Examples`.

## Tools for experiments and maintenance

| Task | Entry point |
|---|---|
| Build and check the Windows bundle | `scripts/build_windows.ps1` and `scripts/audit_windows_package.py` |
| Capture, evaluate and resume batches from source | `evaluation/evaluate.py` |
| Re-export saved batch results | `main.py analyze-batch` |
| Prepare distribution notices and runtime files | `scripts/stage_windows_release.py` and `scripts/stage_msvc_runtime.py` |
| Regenerate official Protocol Buffers bindings | `scripts/generate_protos.py` |
| Rebuild offline map data against the preserved inputs | `scripts/build_offline_atlas.py` and `scripts/build_lisbon_map_supplement.py` |
| Reproduce recorded scientific comparisons | `scripts/compare_tcp_science.py` and `scripts/compare_recording_science.py` |
| Measure sustained receiver load and Analysis playback | `scripts/profile_sustained.py`, `scripts/compare_sustained_performance.py` and `scripts/profile_recording_analysis.py` |

### Comparing local and TCP results

Run the following commands from the project root using an environment with the
project dependencies. Choose new output folders for each comparison.

```console
python scripts/compare_tcp_science.py tests/fixtures/scientific/01_radar.json --output build/tcp-reference
python scripts/compare_recording_science.py --reference build/tcp-reference --output build/recording-check --run
```

The first command accepts one or more scenario files. It checks TCP results
against the local calculation and saves the recordings. The second repeats
the cases and compares the evidence. Omit `--run` to inspect its plan.
Use `--offline-only` on the first command for local checks alone. This mode
produces no SQLite recordings for the second command.

### Measuring desktop performance on Windows

Use the same environment and avoid other loads during a comparison.
The following tools use Qt directly from the source tree. Add `--visible`
to either profiler to display its window. Use a fresh output folder for each run.

```console
python scripts/profile_sustained.py --seconds 60 --rate 10 --output artifacts/load
python scripts/profile_recording_analysis.py --recording artifacts/example.sqlite --output artifacts/browsing
python scripts/compare_sustained_performance.py --baseline-source artifacts/reference
```

The first command records six local streams. The second requires a closed
SQLite recording under the project root. Replace `artifacts/example.sqlite`
with its path. The third requires a reference source tree inside the project
directory. It prints a plan for measuring both source trees at 1× and 10×.
Add `--run` to start the four five-minute measurements in sequence.

### Preparing offline maps

Map preparation uses cached source pages in `artifacts/map-sources/iberia`
and `artifacts/map-sources/canaries`. The Lisbon supplement reads
`artifacts/map-sources/lisbon_osm_infrastructure.json`. The raw inputs
are separate from the bundled maps. Only `--download` permits fetching missing
inputs. Compare their hashes with the [geographical inventory](LOCAL_GEOGRAPHY.md#offline-cartography)
before using updated data. To keep the bundled maps intact, direct the output
to a separate folder.

```console
python scripts/build_offline_atlas.py --output build/maps/iberia.sqlite
python scripts/build_lisbon_map_supplement.py --output build/maps
```

The [validation guide](VALIDATION.md) describes the project checks.

## Principal data flow

```text
ScenarioConfig -> SimulatorService -> ControlledWorld + source models
                                     |
                      official SAPIENT Protocol Buffers
                                     |
                          framed loopback TCP bytes
                                     |
ReceptionService -> protocol validation -> temporal processing policy
                                     |
                      shared MultiTargetTracker
                                     |
                   public snapshots + report decisions
                         /                       \
                  desktop Console           SQLite schema 3
                                                  |
                                            RecordingReader
                                                  |
                                         Analysis and exports

Simulator reference -> SimulationEvaluator -> separate evaluation rows
```

Only the evaluator receives the simulated reference. The tracker receives
decoded products and registered source context. Source identities, physical
measurements and communicated AIS identity remain distinct. Displaying simulated vessels and issuing commands in the Simulator leave
the tracking state unchanged until the tracker processes the resulting observations.

## Direct reception and replay

The desktop, headless TCP commands and `replay` feed the same causal receiver
and coordinator. The desktop uses one configured policy. Complete TCP frames
are assigned the local receipt time in normal mode. In Test mode, the
transport confirms all complete reads for the open simulated instant before
releasing that instant. Simultaneous input is applied in source UUID order,
preserving TCP order within each source. Frames received at a deadline enter
the receiver before that instant's processing and publication.

The recorded input consists of received frame bytes, their applied order and
receipt times, clock boundaries and effective public receiver configuration.
It is stored as an optional input tape in the existing SQLite format. Replay
reads the tape sequentially into a fresh receiver. Transport counts stay in
the clock handshake. Manifests, supplementary sending times and simulated
reference are absent from this path. Publications use a separate one-second
grid under all three policies. See the [validation guide](VALIDATION.md#direct-reception-and-replay).

## Modules and responsibilities

| Component | Responsibility |
|---|---|
| `config.py`, `domain.py` | Validated configuration and observation/report/snapshot contracts. Draft scenarios can be empty; execution requires enabled sources. |
| `simulation.py`, `ais_schedule.py` | Private vessel motion, controlled events, source sampling, measurement errors and AIS cadence. |
| `simulator.py` | Incremental producer, event ordering, source availability, transport connection/reconnection and execution controls. |
| `protocol.py`, `transport.py` | Official SAPIENT message construction/adaptation, supported-field validation, persistent TCP, message length prefixes and complete-frame reads. |
| `session_protocol.py` | Local coordination of clock steps, producer boundaries and completion; never a replacement for source message bytes. |
| `reception.py`, `temporal.py` | Independent reception, registration, validation, immediate dispatch or scheduling by cycles or available groups, recording lifecycle and bounded display views. |
| `fusion_cycle.py`, `tracking.py`, `tracking_components.py` | Shared tracking executor, association, estimation, candidates, confirmation, attributes and expiry. |
| `track_identity.py` | Canonical `TR001`–`TR999` allocation without reuse within one active reception session. |
| `engine.py` | Deterministic scientific reference runner using the shared fusion cycle; supports equivalence checks rather than a parallel interactive desktop path. |
| `evaluation.py`, `simulation_evaluation.py` | GOSPA and independent reference attachment at corresponding output times. |
| `campaign_capture.py`, `campaign_store.py`, `batch_export.py`, `batch_statistics.py`, `batch_plots.py` | Common capture and independent reference, variant processing, series export, tables and figures. |
| `evaluation/parallel.py`, `evaluation/batch_worker.py`, `evaluation/batch_checkpoint.py` | Process scheduling, per-seed execution and verification, resume and final consolidation. |
| `recording.py`, `recording_manager.py` | Current SQLite writer/reader, independent evaluation writes, indexed queries, coherent exports and explicit storage management. |
| `product_window.py`, `workspace_windows.py` | Fixed top navigation, desktop orchestration and movement of the same workspaces between the central container and secondary windows. |
| `scenario_editor.py`, `configuration_panel.py`, `vessel_creation_dialog.py`, `editor_controls.py` | Scenario preparation, coordinate input, routes, annotations, advanced scientific parameters and prepared-simulator creation, read-only consultation while running. |
| `analysis_panel.py`, `analysis_workspace.py`, `analysis_controls.py`, `analysis_queries.py` | Read-only stored playback, cancellable SQLite query worker, bounded paged tables, plot controls and analysis panel layout. |
| `aoi_history.py` | Recorded publication markers and separately reconstructed ageing from the recorded attribute origins and lifecycle boundaries. No filter rerun. |
| `scenario_origin.py` | Explicit WGS84 origin selection and a documented local-plane distortion diagnostic. |
| `sapient_measurement.py` | Original protobuf components and units for inspection, separate from decoded ENU/radian values. |
| `map_view.py`, `offline_atlas.py`, `annotation_tools.py` | Viewport interaction, drawing, selection and offline geographical queries. |
| `presentation.py`, `presentation_units.py`, `geographic_formats.py` | Display interpretation, units and coordinate formats without changing scientific state. |
| `element_inspector.py`, `provenance.py`, `identity.py` | Typed inspection, communicated attribute lineage and stable presentation identifiers. |

## Clocks, cycles and causality

Source products preserve separate observation-origin, send, complete-reception,
incorporation and publication times. Experimental delay belongs to the scenario
clock. Operating-system scheduling and socket read duration do not silently
become additional configured delay in coordinated tests.

Console publishes once per second in all three policies. In **By cycles**,
the processing interval is configurable and defaults to five seconds. At each
boundary, received observations are grouped by origin, then by source kind
(radar, AIS, EO/IR) and source identifier. Within each group, report identifiers
provide a stable order.

In **By available groups**, a source/origin group closes on the receiver's
configured window from its first complete, admissible report. An earlier
open group can hold back later groups.
Only admissible pending kinematic measures compatible with a specific track
can protect that track from premature expiry while waiting. Neither the
expiry protection nor publication renews information age.

In **Immediate**, the coordinator sends the admissible reports already available
at a receipt instant to the shared tracking executor. The executor processes
source/origin cohorts so simultaneous observations can participate in global
assignment. It can still receive another report of the same origin when the
processed frontier has stayed there. With the local clock, frames are stamped
at complete TCP reception without coarsening timestamps to create cohorts.
With the simulated clock, the transport can release several complete frames at
the same logical instant. Transport accounting stays outside the coordinator's
decisions. A zero scheduled wait is a logical property of the policy.

All policies reject reports whose origin precedes the last processed origin.
The original report and its decision remain recorded and earlier publications
stay intact. Identical AIS broadcasts at the same origin and with the same
content are deduplicated. The processing policy is selected before opening
reception and is saved with the recording. See the [timing examples](SCIENTIFIC_PARAMETERS.md#incorporation-and-rejection-examples) and the
[reception tests](../tests/reception/).

Filter states evolve at admitted observation origins. A published position is a
prediction to the publication time and does not advance the internal update
origin. Each accepted radar or AIS position renews its own support from its
observation origin. An AIS identity-only update or EO/IR classification leaves
kinematic support unchanged. Position, identity and class keep separate AoI origins.

## Tracking and source contributions

Stone Soup supplies `MultiTargetTracker`, constant-velocity transition and
measurement models, extended Kalman prediction/update, Mahalanobis distance,
`GNNWith2DAssignment`, track initiation/deletion and GOSPA. Product code
coordinates all three temporal policies, compatible pending inputs, confirmation,
attribute provenance, stable identifiers and causal publications.

Radar contributes bearing/range; AIS contributes communicated position and
identity. Both may update the kinematic estimate. EO/IR contributes direction and
classification through a unique compatible confirmed-track association. Ambiguous
directional matches remain unassociated. The algorithm never resolves them using
the simulator's private vessel identifier.

Candidates obtain position from received observations and uncertain initial
velocity. Distinct observation origins support confirmation. For each phase,
the track uses the latest corresponding deadline among its independent supports.
Each radar uses its own observation period with cumulative thresholds of 3, 4
and 5 sweeps by default. AIS with known cadence stays Updated for one expected
interval, with Prediction lasting until the third expected interval. The
terminal LOST phase gives a grace period for complete reception. It lasts at
most one expected interval and is capped by the existing maximum of 10 s by
default. With an expected interval of 180 s, the default expiry age is 550 s.
See [maintenance across sources](SCIENTIFIC_PARAMETERS.md#maintenance-across-sources).
A compatible position received on or before the deadline can recover a LOST
track, including after a finite wait for incorporation. Prediction and LOST
both project the estimate to each publication time, using the same predictor.
GOSPA uses those confirmed positions. Deletion ends the identifier and its
publications. The map can briefly display the deletion event
as a DROP marker at the last published position. That marker is historical.

## Reception modes and recording boundaries

The default normal mode runs at 1×. Activating reception opens one continuous
SQLite capture even without a producer. Starting, pausing, stopping or repeating
the simulator does not split that file. The receiver continues to coast when
source observations stop. Stopping reception closes the ports and capture;
logical time, counters and publications freeze, without hidden tracking after
closure. An empty listener publishes no scientific cycles before its first valid
SAPIENT message. Reactivation starts a new session and allocator.
Stopping Reception joins its workers. Source availability is independent of the
selected truth-motion model.

Test mode permits accelerated producer pacing. Activation prepares a session in
memory; each producer execution opens its own SQLite capture, whose local capture
time begins at zero. The session track allocator survives consecutive executions
until reception stops. End-of-execution handling records a finite prediction tail
through expiry. Console can show that maintenance advancing at the selected
rate and F6 also pauses this phase. GOSPA is available only at recorded
instants with simulator reference. The safety budget of 10,000 tail
publications bounds capture completion. An excessive tail is recorded as
interrupted with its reason.

Normal reception uses continuous session time even when producer local time
restarts. Internal execution markers and offsets establish world boundaries,
source reconnections and reference correspondence. They are not a second playback
timeline or a user-facing execution selector. Boundaries terminate old-world
candidates, pending observations and association context; proximity and MMSI do
not join a new private world to the old one.

Simulator execution modes are finite duration, continuous and repeat. GUI rates
are 1×/2×/5×/10× with acceleration restricted to test mode; headless scientific
tests may use unpaced rate 0 against test reception. Pacing does not change
physical vessel speed. Paused controls are recorded causal events and take effect
after resumption, not direct mutations of estimated tracks.
The shared Pause/Continue experiment action freezes the coordinated producer and
receiver clock in both modes. It remains accessible from Console and detached
Simulator. Stopping the producer is different: reception can coast to expiry.
Analysis playback has its own independent pause.

## Persistence, evaluation and analysis

The full recording format is `coastal-fusion-recording`, SQLite
`schema_version=3`. The reader checks both identifiers before opening the recording. Track identifiers are canonical and finite.

The receiver owns public reports, raw frames, decisions, publications, source
status and metadata. `EvaluationWriter` adds reference and GOSPA through its own
connection; public tracker snapshots retain no truth and no privately computed
GOSPA. The read-only reader can join these rows for analysis.

GOSPA compares confirmed published positions with reference at the same time,
in a common local spatial frame and units. Candidates and display-only DROP are
excluded; surviving predictions remain estimates. No GOSPA value is invented
where no corresponding reference exists. AoI uses each attribute's latest
incorporated origin and is not reset by display prediction or another attribute.

SQLite is the complete history. Runtime source/report/frame views, filter history,
viewport caches and snapshot lineage are bounded; a 256-report snapshot lineage
does not truncate the independently stored report table. GUI refresh can skip
presentation samples while scientific events and publications remain recorded.
Display samples are detached and cannot change subsequent simulation inputs.

Analysis opens the SQLite read-only and seeks stored publications. Published
AoI markers remain unchanged; separate lines reconstruct ageing and discrete
updates using recorded origins and exact expiry/context boundaries. A historical
selector is independent of cursor membership. Its reports,
events and continuity tables query the complete capture independently of the
playback cursor. Continuity summarizes incorporated reports and first/last times;
it is not continuous-observation evidence or identity validation.
One cancellable read-only query thread fetches pages and reconstructs the history;
its own connection is interrupted and joined at close. Scientific output is never
modified by browsing, filtering or changing display units.

Export reads one SQLite transaction and emits CSV reports/metrics/tracks/reference,
configuration and metadata JSON and events JSONL.
The exported files complement the original database. Personal recordings remain
available until the user explicitly deletes them.

### Analysis workspaces and figure export

The [unified workspace](STUDY_WORKSPACE.md) enters through
[rc_analysis.py](../coastal_fusion/rc_analysis.py). The recording page
combines playback with [study queries](../coastal_fusion/rc_study.py)
and the [map](../coastal_fusion/rc_map.py). The [campaign page](../coastal_fusion/rc_campaign.py)
can read aggregate series or retained publication states. A compact CFC
preserves the latter. It cannot supply the receiver's full message history.
See the [retention matrix](COMPACT.md).

[Campaign data preparation](../coastal_fusion/rc_campaign_data.py) uses the
chosen conditions, policies, seeds and paired reference. [Statistical
contracts](ANALYSIS_CONTRACT.md) specify the populations. Hiding or highlighting
a rendered series leaves the calculation selection unchanged. The
[composer](../coastal_fusion/rc_figure.py) arranges charts and maps and
saves an editable configuration linked to its inputs. Keep those data
files with the [recipe](FIGURE_FORMATS.md).

## Desktop interaction and ownership

The Console displays the receiver state. The Simulator manages the scenario
editor and controls the simulated world. Analysis manages its reader and playback
cursor. Secondary windows reuse the existing widgets and services. Inspector selection is typed so a sensor, report, track or simulated
vessel is interpreted in its corresponding context.

Initial scenario edits are blocked while simulation runs or is paused; tabs,
lists and read-only fields remain available for consultation. Vessel creation
through the prepared form or its vector preview is restricted to the stopped
Simulator. Prepared routes and scheduled experimental conditions remain
available during an experiment. `AnnotationDraft` supplies one drawing implementation for
scenario annotations and Console-only visual overlays; neither becomes a sensor
report. Right-button pan consumes its release. Scene navigation does not alter
physical coordinates or the ENU origin.
A new scenario fixes its origin at the visible map centre when preparing its
first object or saving while empty. Existing files retain the stored origin.
Ordinary maps use geographical positions. The optional technical ENU axes and
grid identify the local origin.

## Offline geographical context

`OfflineAtlas` reads packaged geographical resources only. The principal indexed
SQLite contains IGN/SCNE Spanish coast, shoreline structures and port areas plus
DGT Portuguese coastline under CC BY 4.0. Coarse land fill uses public-domain
Natural Earth. Actual Lisbon pier/breakwater geometry is a separate ODbL dataset
with source identifiers, license, attribution and reproducible query metadata.

Four precomputed drawing levels, RTree viewport queries, segment clipping, an
eight-view cache and feature/vertex budgets bound rendering work. Simplification
tolerances are drawing parameters, not claims of survey accuracy. The map batches
lines by layer rather than creating a widget for each geographical fragment.

Atlas WGS84 coordinates pass through the existing exact horizontal ENU conversion.
Pan/zoom and coastal-area navigation do not rebase the scientific origin. A local
tangent plane is suitable for local scenes; peninsula overview has projection
distortion. Coastline is context, not a land/water classifier, collision detector,
occlusion engine or navigational chart. Missing detail is not fabricated.

Attribution is visible on the map. **Help → Credits and licences** presents
the full source details. See [the data inventory](LOCAL_GEOGRAPHY.md#offline-cartography)
and [the packaged notice](../assets/maps/NOTICE.txt).
