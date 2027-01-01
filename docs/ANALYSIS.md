# Reviewing a recording in Analysis

Analysis opens a SQLite file and displays the publications it already contains.
Playback runs no new simulation, association or track update. It can run at a
different speed while preserving the recorded results.

## Open and navigate

1. Choose **Analysis → Open recording…** and select a closed SQLite file.
   If GOSPA and joint position age are available, Analysis initially displays
   both. Otherwise choose a chart supported by the recording.
2. Use **Play**, pause, or move the slider. The playback clock is independent
   of the Simulator. Point at a curve for a temporary readout. Clicking stops
   playback and seeks to the latest publication at or before that time,
   falling back to the first publication if necessary. Leaving the chart
   returns to the player cursor. A position between data points may have no sample.
3. Choose **+ Chart** to add a plot or **⋯ → Configure** to edit one. Select
   policies, data and a time interval. Both ends are inclusive. **Add** or
   **Apply** confirms the query. Existing data remain visible during calculation.
   The sidebar shows progress and allows cancellation.
4. Zoom with the wheel, pan horizontally by dragging and double-click to reset
   the view. **Settings → Link time axes** synchronises compatible views.
   **⋯ → Show whole recording** includes the tail after a simulation ends.
   Changing the view preserves the calculation interval.
5. The source selector switches between open studies. Use **Settings → Toggle
   side panel** to recover a hidden editor. Narrow windows abbreviate buttons,
   for instance **Recording…** and **Options**. Save any figure configuration
   you need before closing a source.

Open an archive that is no longer being written. If a SQLite write-ahead log
(`-wal`) is present, keep it with the database. Analysis uses temporary
storage for the pair and leaves the originals in place. Allow enough space
for both files and the temporary SQLite index. A pending rollback journal
blocks the load. Finish the write with the original application before
trying again. If a source changes, reopen it to read the new revision.

See the [analysis data contract](ANALYSIS_CONTRACT.md) for source
capabilities, population definitions and compatibility checks.

## Campaign recordings

Choose the source according to the data you need.

| Question | Command | Source |
|---|---|---|
| Which reports led to this estimate? | **Open recording…** | Full SQLite with report history |
| What states were published? | **Open compact capture…** | One CFC in campaign view, without the original message stream |
| How do the saved series compare over all seeds? | **Open campaign… → Aggregate results…** | Select one or more `campaign-summary.json` files. Each needs its neighbouring `series.csv` |
| How would other cutoff distances change the assignment? | **Open campaign… → Retained states…** | Select one manifest. Only captures with individual SQLite or CFC states can contribute |
| Can I compare particular runs? | **Open campaign… → Compare captures…** | Select compatible SQLite or CFC files once each |

Keep each [batch](BATCH_RESULTS.md) intact. A Console recording typically has one
policy. For a recording containing several variants, choose policies under
**Data selection**. Check the variant displayed in **Tables** separately.
Track numbers are local to each run. To follow the same simulated vessel
across policies, choose a reference object. Campaign charts have no player.
Clicking a campaign curve pins its readout.

Under **+ Chart → GOSPA → Paired differences**, choose a **Reference policy**,
**Compared policies**, conditions and seeds. Each contrast subtracts the
reference from the evaluated policy on common valid instants of the same
capture. The calculation averages within a pair, then gives equal weight
to valid seed pairs for each condition. Negative values favour the evaluated
policy. Review support and exclusions under **⋯ → Chart information**. A
95% Student interval for the mean requires at least two valid independent
pairs. P10–P90 describes dispersion across seeds.

## GOSPA

The curve compares the published set of confirmed positions with the true
positions at the same instant and in the same spatial reference. It includes
predictions for as long as the track is published. Candidates and historical
DROP marks are excluded. GOSPA requires a recording with a reference.

When a live recording closes, the Console evaluates it in the background
after the publications and the reference have been saved. Analysis loads the
stored GOSPA and its components. When a recording has a reference but
no saved evaluation, Analysis computes the matched values in memory using the
recorded parameters. Instants without a matching reference remain gaps.

GOSPA is displayed in metres. The localisation, missed-object and false-track
costs are expressed in metres raised to the order `p`. With `p = 2`, the unit
is m². These are costs before taking the root. Adding them is a different
operation from adding three GOSPA distances. The metric can change with the
positions and the number of estimated objects.

### Inspect GOSPA publications

Use **+ Chart → GOSPA → GOSPA over time** for the total, and **GOSPA
components** for the costs. With order 2, α = 2 and a 100 m cutoff, an
unmatched reference costs 5,000 m² and an unmatched estimate costs another
5,000 m². A separation at or beyond the cutoff does not qualify as a match.

**Object analysis → Contribution to error** keeps the original assignment.
For **GOSPA by object selection**, tick the objects to **keep**. At each
publication the omitted references and their originally matched estimates are
removed. Residual false tracks stay in the set. Assignment is solved again.
Use **GOSPA by cutoff distance** for a sensitivity analysis at fixed order
and α. Both operations require reference and estimated positions. Neither
changes the original tracking.

## The four AoI curves and combined position

Open **+ Chart → Age of information (AoI) → AoI over time**. Choose **Joint
position** for the latest incorporated kinematic observation or **Multiple
attributes** to compare ages. The available attributes include the following.

- **Radar position** is time since the last radar observation actually
  incorporated into the track's kinematic estimate.
- **AIS position** is time since the last AIS position actually incorporated into
  the track's kinematic estimate.
- **AIS identity** is time since the observation that supplied the identity
  currently stored. An EO/IR classification leaves this age unchanged.
- **EO/IR class** is time since the observation that supplied the last associated
  classification. Radar and AIS positions leave this age unchanged.

**By estimated track** follows a track code within its run. Select states
explicitly to include candidates. **By reference object** follows its
assigned track at each publication. A present object without a match has
no age. **Original publication** uses the stored mean for the original
population. Hiding or highlighting curves under **Series** preserves the
calculation. To change it, edit **Data selection** and apply again.

The mean is calculated separately for each attribute across the confirmed tracks
that have it, including predicted and LOST tracks until deletion. Each attribute
has its own denominator. A missing attribute appears as a gap or ‘—’, with no
zero value assigned. If no track has the attribute, there is no mean. A deleted
track retains its earlier history and stops contributing values at deletion.
A mean can therefore fall when an attribute is updated or when the set of
contributing tracks changes.

The points represent ages at each publication. For identity and class, these
are the original values stored in the snapshots. For radar and AIS positions,
the values are calculated from the reports actually incorporated, using their
origins and incorporation cycles. A read-only query preserves the recording as stored.
For individual series by estimated track, enable **Reconstruct between
publications** if the recording supports it. The option starts off.
For multiple tracks in one run, the reconstructed evolution is the
contributing mean per attribute. Between two known changes,
age increases as elapsed time since the observation. Incorporation of a
different origin creates a step at that instant, with both the old and the
new values shown. The line skips a gradual decrease between publications.
Reception alone or rejection leaves the age origin unchanged. An admissible
late observation may update it using the original observation time.
Recorded deletions and context resets cut the corresponding curve. A track
curve stops at DROP, and drawing uses the stored data without running the
filter.

For example, an origin at 8.250 s and incorporation at 9.000 s produce a
publication point of 750 ms and a reconstructed age of 760 ms at 9.010 s.
Reception at 8.700 s leaves the origin unchanged. If several reports update
the same attribute within one cycle, the reconstruction uses that cycle's
published result without adding intermediate zero-duration updates.

### AoI time cursor and stable readout

Hover over a curve and compare publication instants in the readout.
Enable **Show contributors** to distinguish an update from a change in
population. For an eligible population, availability is the fraction with a
valid age. Object coverage is the fraction with a match, regardless of age.
Neither fraction has a value when the denominator is zero. Reconstruction
points have no additional statistical weight.

## Two separate map histories

Open **+ Chart → Map and scenario → Analysis map**. Choose the policy and
click **Apply** first. Then set **Layers**, **Tracks** and **Objects** and
apply again. A policy change resets entity selection. Click a symbol or its
label to inspect it. Click again to cycle through overlapping symbols.

- **Estimated history** connects published track states. **Reference history**
  follows the recorded simulated vessel. Set **Trails → Duration** and
  **Interval**. **Nominal routes** uses the saved plan without motion
  noise. Positions alone cannot supply that plan.
- Radar and AIS observations and EO/IR bearings are sensor reports within
  the chosen reception window. **GOSPA matches and distances** displays
  evaluation pairs. Choosing one present confirmed track and one present
  object can also show a distance when the two are unmatched. Filtering the
  scene preserves the original assignment.

Use **← Charts** to leave the map.

## Tables

Choose **Tables** to inspect the recording. Verify the table variant and
time when comparing plots.

- **Metrics** shows published quantities for the selected time.
- **Reports** shows reception, incorporation, track and decision reason. An
  out-of-sequence report that was received is recorded as a rejection.
  Channel losses are counted separately. An ambiguous EO/IR direction leaves
  classification unchanged.
- **Events** shows recording, source and tracking events. **Simulated reference**
  identifies the evaluation states, which are separate from sensor
  reports. The filter separates all events, simulated references and other
  events while preserving the SQLite data.
- **Continuity** summarises incorporated reports, observation
  interval, incorporation interval and expiry time by track code. The summary alone cannot
  establish that the same real vessel always keeps its track.

Reports, Events and Continuity query the full recording in pages of 200
records, numbered from 1, with previous and next controls and totals for pages
and records. Queries use a read-only SQLite connection in a dedicated worker.
Paging loads only the displayed records, and changing the Events page leaves
the continuity calculation alone. Closing the recording cancels the worker
and closes both read connections.

The Reports filter accepts a historical track and distinguishes **Associated**,
**Without association**, **Rejected**, **Pending**, **Duplicates** and
**Processed**. A processed report may still leave a track unchanged.
The arrow in the track field lists the recorded codes. A report that has no
track keeps that field empty.

Source names come from the recorded public context and the accepted SAPIENT
registration when it is available. An event with no source is identified as
a system event. Long cells are visually shortened. The tooltip, Ctrl+C,
context menu and double-click viewer retain their full values. The viewer
contains the recorded JSON with its original times and measurements.
Receiver reports use session time. Recorded `source_report` events preserve
local Simulator times and may lack a common `time` field. Missing times are
left unset. The `reference` event stores `time=session_time` and the
corresponding `local_time`. The difference comes from the offset between
execution and session. The physical reception time `received_wall_at` is
separate from these logical times.
The recording is identified once by its name, recording date, sources,
publications, duration and logical interval. Its date is separate from the
elapsed time in the experiment.

Reports, events and continuity can cover the full recording independently
of the map cursor. **Settings → Export tables…** creates output from
the selected recording using the original tracking results.

## From playback to a study

Use the [recording workspace](STUDY_WORKSPACE.md) to compare tracks
and align time panels. Selection changes the population. Hiding or highlighting
a curve only affects its appearance. Inspect support counts when comparing ages
and use the [post hoc tools](POSTHOC_ANALYSIS.md) to vary an evaluation parameter
without changing the original results. Select **Compose and export…** in the [composer workflow](FIGURE_COMPOSER.md)
to lay out plots or maps independently of the desktop theme.

Use [Campaign analysis](CAMPAIGN_ANALYSIS.md) for a collection of runs.
The [retention guide](COMPACT.md) lists the differences between a series,
compact states and a full recording. Keep original sources with saved recipes.

## Reproducible checks

The [Analysis tests](../tests/analysis/) cover curve inspection, selection by
time and histories from a SQLite recording. The
[recorded demonstration test](../tests/analysis/test_demonstration_playback.py)
uses the Simulator and receiver over SAPIENT/TCP. The
[source-age oracles](../tests/tracking/test_source_age_oracles.py)
calculate age from observation and incorporation times.
