# Coastal Fusion user guide

Follow the [source setup instructions](../README.en.md#run-from-source)
and open `run_app.bat` from the project folder. The source archive includes
example scenarios, profiles and offline maps.

A standalone source checkout creates `CoastalFusion-data` in the project
folder as needed. Its `configuration/preferences.ini` stores
preferences. New recordings go to `recordings/Individuales` and the default
lot directory is `recordings/Lotes`, both inside the data directory.
Set `COASTAL_FUSION_DATA_DIR` to an absolute writable path before launching
if you need a different data directory. **Delete recording** asks for
confirmation before removing a closed recording and its SQLite sidecars.

An asterisk after the version indicates a modified scenario. It disappears when you save or return to the saved state. F1 opens Help. **Settings → Language** marks the active choice between Spanish and English.

For a step-by-step exercise in Spanish, see [Inicio rápido](INICIO_RAPIDO.md).

## First demonstration

1. Open **Cartagena · evaluación integral** in the **Simulator** selector.
   This bundled example lasts 290 seconds (seed 6017) and includes four vessels
   and four shore stations with radar, AIS and EO/IR. The 915-second integrated
   evaluation uses a separate scenario.
2. In the **Surveillance console**, click **Activate reception**. Normal mode
   uses 1×. To run the simulation faster, first enable **Test mode** in the
   Simulator with both services stopped.
3. In Simulator, click **Start**. The tabs, lists, selections and values remain
   available for inspection during the run. Structural editing is locked.
   **Pause experiment / Continue experiment** in Tools or on the shared toolbar
   uses **F6** and freezes the Simulator and the Console clock. It also works
   in a detached Simulator and during track maintenance after transmissions
   finish or stop. In Test mode, the Simulator speed selector also applies to
   the maintenance tail. Independent reception keeps its real-time clock, and
   Analysis has a separate playback control.
4. Inspect a track in the Console to see its position, sources, reported AIS
   identity, EO/IR classification and their separate ages. **Show simulated
   reality** adds the visual reference. It has no effect on association.
5. When the run finishes, choose **Stop reception** in the Console. Wait for
   the recording to close and GOSPA to finish saving. Open the SQLite file with
   **Analysis → File → Open recording…**. The exercise guide describes each
   phase and how to inspect an EO/IR ambiguity.
   [Cartagena integrated evaluation](EVALUACION_INTEGRAL.md)

## Reception and recording

The Console and Simulator run independent services. Sensors transmit SAPIENT
bytes over local TCP. Tracks are estimated from these reports, independently
of the vessels shown in the Simulator.

With reception fully stopped, select the policy in **Settings → Advanced
Console settings…**.

- **Immediate** incorporates complete, admissible reports without a scheduled
  wait. Reports from one source and observation time are processed jointly
  when their recorded reception instant is the same. No interval is required.
- **By available groups (available)** closes a source and observation-time
  group after the receiver wait measured from its first complete admissible
  report. The default is 0.52 s and a saved Console preference overrides it.
- **By cycles (reference)** collects reports until the next boundary of a
  configurable interval, 5 s by default.

All three publish estimates every second and record the effective policy.
Immediate dispatch still takes processing time. With the local clock, complete
TCP frames from the same observation can arrive at separate instants.

In the Console, `t=` shows the current reception clock. **Last publication**
shows the time of the latest published estimate displayed and changes on the
publication grid. The Inspector shows each track's information ages. Open the
recording in Analysis to consult GOSPA and aggregate position AoI.

- When you click **Activate reception**, normal mode opens a continuous SQLite recording.
  Test mode waits for an execution before creating its file. Until valid
  messages arrive, the application publishes no artificial scientific cycles.
- Stopping only the Simulator leaves reception active. Tracks can enter
  Prediction and LOST, then expire. The Console shows maintenance at the
  selected speed. F6 pauses or resumes it.
- **Stop reception** closes connections and the recording, then freezes the
  clock, counters, predictions and metrics. The file retains the results.
- In normal mode, consecutive executions share the recording until reception
  stops. In test mode, each execution has its own SQLite file. Codes
  TR001–TR999 continue through the session and are never reused within it.
  Activating reception again starts a new session. Interrupted recordings
  are marked as such.

**Settings → Recordings and storage…** in Console and Analysis lists sessions
under the recordings directory. Choose the destination for new individual
recordings while reception is stopped.

**Defined duration** ends at the configured limit. **Continuous** runs until
you click **Stop**. **Repeat scenario** returns to the initial conditions at
the end. Acceleration changes the rate of the clock and preserves the vessel's
physical speed.
[Architecture, sessions and recordings](ARCHITECTURE.md#reception-modes-and-recording-boundaries)

## Prepare a scenario

In the Simulator, use **File** to create, open and save JSON. **Settings**
lets you choose folders within the corresponding libraries. The source
distribution includes example scenarios in `scenarios/Examples/`. You can open external files and save an edited version
in the library. To create a radar profile, copy and edit
the [JSON template](examples/radar_profile.template.json) and load it with
**Open another profile…**. [Format and fields](../profiles/FORMAT.txt)

The application starts with an empty scenario. The first object, or saving an
empty scenario, sets the local reference at the visible map centre. Loading
JSON uses its saved origin. Panning and zooming preserve the objects and the
reference. At least one source must be enabled to run a simulation. Place
sensors on land. The map allows positions at sea and does not model obstacles.

**Add vessel**, **F5** and **Tools → Create vessel…** open the same form while
the Simulator is stopped. Enter the position or choose **Place vessel on map**.
One click uses that position and keeps the speed, course and class from the
form. A speed of zero means the vessel is stopped. Escape cancels without
creating objects. In the same form, choose **Draw initial velocity** to
explicitly create a vessel using a vector. Drag with the middle mouse button,
inspect the preview and confirm with the right button.
The arrow represents the vector time horizon configured in Preferences, which
must be positive. The label shows the course and speed in the selected units.
A zero-length drag means zero speed.
The name, MMSI and equipment from the form are retained. Select the AIS
equipment directly. Hover over each option to see its reporting interval.
To change an existing vector, use **Edit velocity vector** in Vessels.
A route or command scheduled at time zero may take precedence when the
simulation starts. During runs and pauses, object fields stay available for
inspection.

WGS84 is the default input format. For UTM, enter the zone, N/S hemisphere, easting and northing in metres. Enter values in the selected format. Each object has one position editor. The
physical location is preserved across alternative formats. ENU explicitly
identifies its origin and is available as a technical format. The seed is an
integer. Using the same configuration and seed reproduces the products and
preserves the object positions. Noise, losses and delays are available under
**File → Scenario parameters…**.
[SCIENTIFIC_PARAMETERS.md](SCIENTIFIC_PARAMETERS.md) explains the units and effects.

In **Routes**, select a vessel to see its initial speed and course and when it
appears in the scenario. A stationary vessel has no initial course.

For waypoint routes, the table shows each point's coordinates and the speed
of the leg toward it. **Add waypoint**
inserts immediately after the selection, or at the end when nothing is selected.
The new point is selected automatically. **Draw route** can replace or extend
the existing route. In **Successive points** mode, left-click to add points,
right-click or press Enter to confirm, and press Escape to cancel. Freehand
drawing is also available. The action at the last waypoint can stop the vessel,
continue straight or repeat the route.
The initial leg speed comes from the vessel or the route being continued.
If it is zero, choose a positive speed explicitly before confirming. Zero is
never replaced by 0.1 m/s. **Apply speed** works on the full route or the selected
legs. Each leg remains individually editable.
**Clear route** asks for confirmation and removes only the vessel's waypoints.
The vessel itself, other routes and timed manoeuvre programmes are retained.
In **Routes**, add, edit or remove timed manoeuvres for the selected vessel.
Choose the time and the movement command in the form. Undo, redo and saving
use the same scenario controls as waypoint edits. Both tables can be
consulted during the simulation. A course or speed command can take time to reach under
the configured acceleration and turn limits. While preparing the scenario,
the map can show a labelled nominal path calculated with the same motion
model and without process noise. The route visibility control also applies
to this path. The path covers the configured scenario duration and disappears
during playback. A large programme can remain available in the table when
its map preview is omitted. Free movement shows the vessel's initial
parameters without adding a route or waypoints.

Initial and route speeds accept finite non-negative values. A speed limit set
in the scenario applies to controls for that experiment. In
**Vessels → Advanced vessel settings**, set the free-motion noise or enable
**Use receiver timing** for tests with fixed intervals. Set the number of
seconds in **Sensors → Experimental interval (s)** for the AIS receiver.
Class A and B equipment still follow their assigned schedules.

### Undo and redo scenario edits

**Edit → Undo scenario** uses Ctrl+Z in the Simulator. **Redo scenario** uses
Ctrl+Y or Ctrl+Shift+Z. The stack retains up to 100 operations on the prepared
scenario, including changes to sensor position, orientation, aperture and
range, vessel initial speed and vector, and object creation, duplication,
deletion, routes and annotations. A complete drag creates one operation.
Cancelled previews create none.

Undo and redo cancel pending tools and restore the corresponding data and
forms with their existing identifiers. A new edit after undo replaces the redo
branch. Saving marks that state clean. Returning to it with the stack clears
the window's modification indicator. The save destination is retained.

Opening or creating another scenario resets the stack. Running and pausing lock
these actions. TCP reception, filter tracks, metrics, publications and recordings
are outside the scenario history. Ctrl+Z/Y applies only to the focused editable
text field when one has focus. Stopping restores editing and retains the stack
for that scenario.

**Copy objects / Paste objects**, Ctrl+C and Ctrl+V, act on the selected objects
in the prepared scenario. Pasting uses the existing creation workflow, assigns
new identifiers and can be undone as a single action. The object clipboard
belongs to the open scenario and is separate from the text clipboard. Opening
or creating another scenario clears it. Objects are pasted at the copied
coordinates, as with **Duplicate**.
Text shortcuts continue to work in fields, including read-only fields.
Structural paste is blocked during runs and pauses.

## Map and annotations

Use the mouse wheel to zoom, right-drag to pan and Home to fit the objects.
**View → Go to port or area…** fits the atlas to the chosen area and preserves
the objects and origin. The offline atlas covers mainland Spain, Portugal,
the Balearic and Canary Islands, and the documented parts of North Africa.
The level of detail depends on the source. The atlas provides visual context.
Navigation charts and terrain, collision or occlusion models are outside
its scope.
ENU axes and grid are shown only in the technical ENU format and identify
its origin. The standard display retains WGS84 positions. The editor warns
if the difference between the prepared plane and geodetic geometry reaches
the configured kinematic uncertainty. Object locations stay in place.

While editing, coverage outlines are dashed. Selecting an object shades its
coverage. Clicking an empty area clears the selection. Ctrl+click extends
it. **Alt+drag** changes orientation, and the edge handles adjust the aperture
symmetrically. During a run or pause, the outline remains visible and the
editing handles are removed.
Alt+click orients the selected EO/IR sensor. Preferences control the units,
format and map layers. In Console, **L** toggles the legend.
If the map is narrow or short, **L** opens the complete legend and lets you
save the display preference. **A** fits the live map. In Analysis use
**Layers → Legend** and **Fit**. The full credits are in
**Help → Map credits and licences…**.

During a sensor move preview, its symbol, sector, fill and handles share the
same provisional centre. Releasing the button confirms one operation.
Escape cancels the preview. Orientation and aperture remain editable after
the move.

In Console, the usual symbols for sensors and reports retain their shapes and colours.
Radar is blue, AIS turquoise and EO/IR orange. An observation's fill is
independent of its association decision. Check technical details in the
Inspector and tables. A candidate track uses a **hollow green circle** and
a confirmed track a **filled green circle**. Prediction uses a hollow purple
circle with a dashed ring. Its confirmation still appears in the Inspector.
LOST uses a hollow orange circle and DROP uses a temporary grey cross.
Tracks can be confirmed without simultaneous radar, AIS and EO/IR input.

Console preferences distinguish **Observation history** from **Estimated track history**.
The trailing crosses and squares are original received reports. By default,
they remain visible for up to 30 s, with a maximum of 150 per source. EO/IR
also limits its rays to five. Reports fade with time since reception. An
explicitly selected report can be shown outside these limits for inspection.
The thin estimated-history line uses published track states, by default up
to 120 s and 60 states per track.
In **Settings → Presentation preferences… → Trajectory detail**, select a
display interval from 1 to 10 s. The 1 s option draws every published vertex
in the visible window. Higher settings space the vertices according to their
times. The latest position stays visible and the full recorded history is
available in Analysis.
Separate track codes and executions stay disconnected, and each track history
ends at deletion. These layers leave SQLite unchanged.
Stopping reception freezes the logical clock and the report window. Temporary
DROP marks use their separate display lifetime as described below.
In Analysis, configure the separate recording layers and their durations
under **Layers** and **Trails**.
When an accelerated run ends while reception is active, the report window uses
the rest of its display lifetime even if the logical clock has already closed.
Pausing freezes it. Stopping reception keeps the current display time.
The scientific clock and explicit historical queries are unaffected.

True positions are a separate evaluation layer. While the local Simulator
and Console are active, this layer can use the Simulator's full display
samples at a logical step of 0.1 s. It freezes when paused. It leaves the
reports, cycles and GOSPA/AoI unchanged and keeps truth separate from filter
inputs. The view is limited to existing samples within each execution and
before stopping. Analysis shows the recorded reference positions for the
selected time.

Create labelled points, lines, polygons and circles under
**Tools → Annotations** in Console or in the Simulator's **Annotations** tab.
Left-click adds points. A short right-click or Enter confirms. Escape
cancels. For a circle, set the centre and move the pointer to set its radius.
Annotations are visual drawings and have no effect on messages, inhibition
areas or tracking commands. Press M to measure distance and bearing. The
middle button starts the measurement and the right button confirms it.
Delete removes the selection when no drawing is in progress.

<a id="fuentes-e-inspector-presentación-actual"></a>

## Sources and Inspector

**State** shows whether the source is connected. The green indicator gets
brighter on receipt of a report. Red indicates a disconnection. Silence
between reports leaves the connection state unchanged. Selection preserves
the indicator colour. The accepted, pending or rejected SAPIENT registration
is available separately.

**Last message** covers control and observation traffic. **Last report**
identifies the most recent admitted observation report, including one that
remains unassociated. The times show physical reception in local time, or
**Relative** when a calendar reference is unavailable. The tooltip displays
a brief age, and double-clicking the row shows the full times and registration.
AoI measures age from when the information originated in simulated time.

**Technical error** shows the latest rejection due to format, registration
or admission. It clears with the next valid message. Missing detections
and rejected associations appear in the tracking reports. Click a header
to sort, and use **Restore first-appearance order** to restore the original
order. Selection follows the source identifier when it changes rows.

Disconnected sources leave the main table after 60 real seconds. Find them
in **View → Historical sources**, which opens a dedicated window.
**View → Received sensor coverage** draws only the geometry provided by received
SAPIENT StatusReport messages. It preserves the separation from private
Simulator settings and leaves associations unchanged.

The local Simulator's source menu can suspend or resume reports. The command
takes effect at the next simulation step. While paused, it waits until you
continue. The connection can remain open and reports already sent can still
arrive.

Radar and AIS update kinematics. EO/IR associates a bearing and adds a
classification. Its ray conveys direction only and leaves position and identity
ages unchanged. A score of 0.90 is reported confidence. Reception rate and
verified certainty are separate concepts.
The Inspector **Summary** shows the track identifier and phase, its estimated
position and movement, observation age, uncertainty and contributing sources.
MMSI, AIS equipment class and EO/IR classification appear when reported.
**Reports** lists recent associated reports. Select one to read its original
SAPIENT payload and units, processing times and any derived values in separate
sections. Other receivers of the same AIS product retain their provenance.
Duplicates do not refresh attribute ages. EO/IR provides a direction.
**Technical details…** opens the internal state and per-source maintenance
information separately.

Double-click a track, its label or its counter to open the associated reports
up to the inspected time. You can filter by source and decision, with 200
reports per page. Open a row to see the complete fields. Analysis keeps the
playback time when the report view opens.

Each radar uses its own observation period. The default thresholds are three
sweeps for the end of Updated, four for the start of LOST and
five for the inclusive expiry deadline. Each radar's count starts at the
origin of its last incorporated observation. AIS with known cadence stays
Updated through one expected interval and enters LOST at the third. LOST allows
complete reception for up to another expected interval, with a default maximum
of 10 s. With a cadence of 30 s, LOST starts at age 90 s and the reception
deadline is age 100 s. The scenario's **Technical settings** expose the radar
sweep counts, maximum AIS LOST window and DROP marker duration. Help on the
state indicates the recorded temporal boundary of the current phase and its
controlling sources.
The final support deadline lists its own controllers, which can differ in a
mixed track. Select a DROP marker to inspect the deletion time.

Updated describes the source's expected reporting window. A position can
already be projected within that window, especially during normal slow AIS
silences. For Prediction and LOST, the map adds the age of the last
incorporated kinematic observation to the track label. The Inspector shows
the exact age, the projection indicator and the horizontal major-axis
standard deviation for the publication being viewed. This uncertainty
describes the filter estimate. An observed error requires independent truth.
Reports show **Observation**, **Reception** and **Incorporation**, with the
exact seconds available from their value tooltips. On an AIS report or track,
**AIS class** identifies the communicated equipment when a report supplies it.
The MMSI, navigation status and EO/IR classification describe separate attributes.

Prediction and LOST both continue to publish the moving projected position.
A compatible and admissible position fully received before or at the deadline
can recover a LOST track under the same identifier, including when a processing
cycle or group incorporates it later. After deletion, an admissible position can
start another track. Published confirmed positions count in GOSPA throughout
Prediction and LOST. The historical DROP mark stays at the last published
position for 5 s by default, independently of the sensor cadence.
In Console, the DROP marker can disappear after the experiment clock stops.
This affects display only, leaving predictions and metrics unchanged. Pausing
with F6 preserves the remaining display lifetime until you continue. In
Analysis, playback time controls the marker and the historical event remains
available for inspection.
Recent reports also reach the end of their display lifetime when a run ends
or is stopped. Pausing freezes that lifetime. The recordings retain the reports
and Analysis still supports selecting them from history.

## Analysis and windows

Use **View → Workspace windows** to detach or reattach Simulator and Analysis.
Closing a detached workspace returns it to its tab. In Console, drag the title
of a dockable panel to rearrange it. **View → Panels** restores hidden panels.

In **Analysis → Open recording…**, select a closed SQLite file. The slider
and **Play** use recorded publications. **Tables** opens the recording data.
Use **+ Chart** to add plots or open **Map and scenario → Analysis map**.
Select the policy and click **Apply** before selecting the map layers and
entities. **← Charts** returns to the plots. Use the chart header menu to
configure, duplicate, move or remove a recording chart. Drag the divider to
change panel height. Use **Settings → Toggle side panel** to restore the
editor. [Guide to plots, cursors and tables](ANALYSIS.md).

For a new campaign open **Tools → Experimental campaign…**. Choose a scenario and a new
writable folder. Enter seeds and conditions. With compact retention, enter a seed in
**Full seeds (all conditions)** to keep its SQLite recordings across the plan. Press
**Check plan** and read the counts before **Start batch**. Pausing waits for active captures.
Keep the entire batch directory to resume. The Windows package includes the runner.

Use **Analysis → Open campaign… → Aggregate results…** and select
`campaign-summary.json` with its neighbouring `series.csv` to compare policies
across seeds. **Retained states…** reads a manifest and uses only runs with
saved states. Use **Compare captures…** for selected SQLite or CFC files,
or **Open compact capture…** for one CFC. A compact capture has no raw
reports. Open the full SQLite through **Open recording…** for report
timelines and maps.

**Series** adjusts visibility and emphasis. **Data selection** changes
the population used in the statistics once you apply it. Use **Compose and
export…** to prepare a figure, then **Save configuration…** to retain its JSON.
Keep the original data with it. **Open saved figure…** checks those sources.
Press **F1** and search with **Ctrl+F** for weighting, uncertainty or cutoff
sensitivity.

For command-line use, follow [Run a batch from source](BATCH_RESULTS.md#run-a-batch-from-source).
Repeat `--condition` to evaluate several input conditions for one scenario
and seed list. The evaluator schedules the condition and seed pairs
automatically and writes one consolidated batch. Use `--workers N` to set a
shared manual limit or `--resume-batch DIRECTORY` to continue an interrupted
batch from its verified checkpoints. Press **F1** and open **Batch execution**
for runnable examples.
[Batch results guide](BATCH_RESULTS.md)

### Fast-target demonstration

`scenarios/Examples/fast_target_demonstration.json` keeps a vessel at 100 kt
within coverage and sets a less certain initial velocity assumption.
`initial_velocity_std` is 25.7222 m/s in this file. The general setting
remains 8 m/s and the Mahalanobis gate stays the same. Track confirmation
still depends on geometry, losses and report intervals. MMSI does not govern
association. A broader initial assumption may also admit more plausible
matches. The [fast-target test](../tests/tracking/test_fast_target_tracking.py)
covers the reference case and its limits.

Export creates CSV files, configuration, metadata and events from a consistent
snapshot of the recording. The original SQLite file can be opened directly.
The storage manager removes files only when the user explicitly requests it.
