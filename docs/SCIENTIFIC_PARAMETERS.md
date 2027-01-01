# Coastal Fusion scientific parameters

This document describes the model used by the application. The configured errors
and probabilities are simulation assumptions. Equipment profiles distinguish
these assumptions from documented specifications.

## Ground-truth motion and tracking model

`VesselConfig.process_noise` applies to **each vessel**. For free motion, it is
passed as the diffusion coefficient `q` to `ConstantVelocity` in Stone Soup 1.9.1,
independently on the east and north axes. It is neither a position error in
metres nor a standard deviation of speed. Stone Soup uses the following
increment covariance for each axis.

```text
Q(dt) = q × [[dt³/3, dt²/2], [dt²/2, dt]]
```

With positions in metres and times in seconds, the units of `q` are m²/s³.
The position and velocity increments are jointly Gaussian with zero mean and
the position–velocity correlation given by this matrix. The two axes are
independent. The default for each vessel is zero. It can be changed in
**Vessels → Advanced vessel settings → Free-motion noise (m²/s³)**. Legs
between route points and controlled motion are computed geometrically and do
not use this free-motion noise. Routes receive no arbitrary noise.

`TrackingConfig.process_noise`, which defaults to 0.08, is a separate parameter
that sets the process uncertainty of the predictor for all tracks. It leaves
the simulated ground truth unchanged. The algorithm receives measurements
and public sensor context without access to the vessels' true states.

The seed and private identifiers select reproducible realisations of the
ground-truth motion. Those identifiers are withheld from the algorithm.
Deterministic keys separate the random streams for motion, measurement,
classification, losses and delay. Changing the losses does not redraw
measurements or classes in the remaining reports. Changing the seed does not
move the initial positions entered by the user. Motion without noise can be
identical under different seeds. With nonzero noise, the realisations differ.
The integration step is part of the realisation configuration and is
independent of the drawing frequency.

## Measurements and coverage

| Source | Product delivered to the algorithm | Error parameters |
|---|---|---|
| Radar | Horizontal bearing and range | Standard deviations `bearing_std_deg` in degrees and `range_std_m` in metres. Independent Gaussian noise in the two components. |
| AIS | Reported horizontal position and, where applicable, declared MMSI | `position_std_m`, Gaussian standard deviation in metres on each axis. A reported identity remains unverified. |
| EO/IR | Horizontal bearing and classification | `bearing_std_deg`, Gaussian angular standard deviation. Classification accuracy and reported confidence are separate parameters. |

Standard deviations are squared to construct covariances. Angles are converted
to radians in the Stone Soup models. EO/IR transmits a single azimuth and
carries no range, elevation or Cartesian object position. A larger angular
standard deviation increases the spread of bearings. The algorithm uses this
uncertainty to check angular compatibility. A bearing can remain ambiguous
when several tracks satisfy that check.

Range, orientation and field of view determine whether a target is
geometrically eligible. Availability, losses, delay, validation and
association still affect targets within coverage. The model omits obstruction,
propagation, target resolution and image detection.

## EO/IR classification accuracy, confidence and contribution

`classification_accuracy` is the probability of reporting the true class
within the binary `Large ship` / `Small boat` model. At 1, all generated reports
retain the true class. At a lower value, an independent random decision can
report the other class. The model uses a simulated classification probability
and does not learn from images or measure the performance of a commercial
camera. Only the generator consults the true class.

`classification_confidence` is the score **sent in each report**. It can be
0.90 for a correct or an incorrect report. No calibration equates it with
`classification_accuracy`. Report reception rates are independent of the score.
With a 97% loss rate, the surviving reports retain the configured score.

The codec preserves this score in the official classification field. When a
bearing is uniquely associated with a confirmed track, the tracker stores the
latest class, confidence, origin time and source. The Console and SQLite
snapshots show that attribute. The score neither weights the kinematics nor
makes the class certain. The current model does not combine classifications
probabilistically. A classification leaves the ages of position and AIS
identity unchanged and does not extend kinematic track lifetime.

A track inside the sector may retain an old class if the camera observes a
bearing compatible with more than one track. The
[integrated evaluation](EVALUACION_INTEGRAL.md#eoir-ambiguity-at-the-crossing)
illustrates this ambiguity with a recorded example.

## Ages by source and attribute

`position_aoi` continues to describe the single fused kinematic state. Analysis
adds radar and AIS position ages without independent filters. It queries the
reports that actually updated the kinematics and takes the latest valid origin
for each track and source type. This origin becomes available at incorporation.
Identity and classification keep their own origins. When there is no
contribution, age is undefined.

At each publication, an attribute mean uses confirmed tracks with a valid
origin for that attribute. Counts can differ across attributes and instants.
An age of zero is a valid observation. An unavailable age has no value.
A batch series stores the published means and availability. A compact capture
also preserves individual ages at publication times. To reconstruct age
changes between publications, use a complete recording with the necessary
incorporation history. See [retention profiles](COMPACT.md).

For EO/IR, check `simulation_configuration` and the generated message to
identify the accuracy and confidence of the actual run.

## Losses and separate timing fields

The following times use the experimental logical clock. The producer uses local
seconds since the scenario's UTC epoch. The receiver maps these to session time
using the recorded offset of each execution. In detections, the SAPIENT
`timestamp` preserves the **observation time**.

| Condition | Effect in the application |
|---|---|
| Source loss (`loss_probability`) or a report-free window | The Simulator records `dropped_generation` and the report is never sent or received. This is a missed observation opportunity and does not count as a TCP error. |
| Channel loss (`channel_loss_probability`) | The send time is reached, but the report is suppressed before it is passed to TCP and recorded as `dropped_channel`. This models loss at the application level without dropping TCP packets. |
| Send hold (`send_delay`) | `enviado = observado + send_delay`. The observation origin is unchanged. |
| Delivery delay (`delay`) | Availability at the receiver is scheduled after sending. Observation time and confidence are unchanged. |
| Variation (`delay_jitter`) | A uniform offset between `-jitter` and `+jitter` is added to the delay, with the result bounded at zero. Products in the same batch share the draw if they have the same source and origin time. Other sources use their own streams. |
| Source FIFO | A later report cannot overtake a report sent earlier on the same connection. Effective delay can exceed the requested delay. |
| Waiting until fusion | Immediate applies the observations available at the receipt instant. By cycles waits for the next eligible boundary. By available groups uses the receiver's closing window for that source and origin and preserves the order of pending origins. All policies preserve the observation origin. |

Delay windows replace the base delay during their interval. Variation is
applied afterwards. For each report, the application retains the origin,
scheduled sending time, actual sending time, reception, decision and, when
applicable, incorporation. Configured losses can be inspected in the
Simulator logs. The receiver counts only messages it received.

`scheduled_send_at = observed_at + send_delay` describes the producer's
schedule. `requested_delay` is the channel delay requested for the batch after
accounting for the variation and window. `sent_at` is the logical sending time
and `received_at` is logical delivery after the message has been read in full.
`effective_delay = received_at - sent_at` can include FIFO waiting. Waiting
before sending is separate. Incorporation takes place at the processing time.
Producer events can contain scheduling fields that are not transmitted and
therefore are absent from the receiver report. `received_wall_at` separately
records the physical clock. Immediate uses the full recorded timestamp from the
local receipt clock without quantising to form cohorts. The viewer formats
timestamps for readability and preserves the recorded values.

With a 5 s period, zero offset and zero delays, origin, sending, reception
and incorporation can properly coincide. The application introduces no
artificial millisecond differences. The bundled `cartagena_retardos_experimentales.json`
example uses 0.12 s before sending + 0.35 s of channel delay for radar,
0.08 + 0.65 s for AIS and 0.16 + 0.45 s for EO/IR. Channel jitter is ±0.05 s.
These are experimental assumptions. A 5 s processing cycle can dominate
their effect even when the publication period is 1 s.

In coordinated execution, TCP byte delivery is synchronised with the steps
of the logical clock. The elapsed wall time for a read or repaint, or time
spent on a slow PC, is excluded from `delay`. Each source preserves FIFO
ordering. Total wall-clock duration can vary while the experiment stays the same.

### Incorporation and rejection examples

All policies reject an origin earlier than the latest processed origin.
The `rejected_out_of_sequence` record preserves reception and the reason.
The following times illustrate **5 s cycle processing**.

- With the internal reference at 10, a radar measurement with origin 12
  arrives at 14 and is incorporated at 15. The state is updated at 12 and
  projected to 15 for publication. Its position AoI is 3 s.
- If AIS with origin 13 is incorporated at 15 and radar with origin 11
  arrives at 16, the cycle at 20 rejects the radar measurement because it
  precedes the processed origin 13. If the outputs at 15 and 20 had only
  contained predictions and the latest processed origin were 10, a measurement
  with origin 12 received at 22 could be incorporated at 25 with an AoI of
  13 s. The prior publications are retained.
- When an AIS position with origin 17 and an EO/IR class with origin 19 are
  incorporated at 20, the position AoI is 3 s and the class AoI is 1 s.
  Identity age depends on its own origin. An EO/IR detection without a class
  retains the prior attribute if it is available.
- With radar at 0 and no later origins, an EO/IR report observed at 1 and
  received at 7 is incorporated in the cycle at 10 because origin 1 remains
  admissible. At that publication the class AoI is 9 and the position AoI is 10,
  as the position still has origin 0.
- With radar/AIS every five seconds, an EO/IR report observed at 0 and
  received at 6 is handled at 10. Origin 5 has already been processed, so
  the EO/IR report is rejected as out of sequence before its bearing is
  checked. Raising confidence or forcing association would not resolve this
  timing conflict.

Under the available-groups policy, each source and observation time defines
a group. Its wait begins at the first admissible, completely received report
for that group. The default is 0.52 s. The processing cycle or group
wait and the publication period are separate parameters. [Architecture](ARCHITECTURE.md#clocks-cycles-and-causality)
describes how the receiver waits for the batch members and protects compatible
tracks against premature expiry.

When the origin is admissible, the report can remain `unassociated` if there
is no compatible confirmed track or `ambiguous` if there are several. Those
reasons are distinct from timing rejections and remain in the decision logs.
The general status `incorporated` indicates that the report passed to
processing. The association column distinguishes `attribute_update`,
`ambiguous` and `unassociated`. Only `attribute_update` with a class refreshes
that attribute.

## AIS equipment and reporting interval

The AIS equipment choice is independent of the vessel's symbol or visual
class. The choice implies no legal carriage requirement.

- **Use receiver timing** is an experimental option in the vessel's
  advanced settings. Each receiver generates products for that vessel at its
  `period`, starting at its `offset`. The effective interval is the AIS
  receiver's **Experimental interval (s)** in **Sensors**. It does not adapt to
  speed or manoeuvring. Multiple receivers may use different periods, which
  must be recorded in the configuration.
- For **Class A**, **Class B SO** and **Class B CS**, the Simulator applies
  `AisCadence` based on equipment and speed and, where appropriate, navigation
  status and course changes. At ten knots and a steady course, the nominal
  intervals are 10, 30 and 30 seconds, respectively. The transmitter's interval
  takes precedence over the receiver's fixed period.
- **No AIS** disables AIS products from that vessel. Radar or EO/IR can
  still observe it.

The nominal model is documented in `ais_schedule.py` against ITU-R M.1371-6
(Annex 1, Tables 1/2; Annex 2, A2-4.3.1; Annex 6, A6-3.5.2). It models
position products without simulating the radio channel, MAC access, congestion
or static and voyage-related messages. It retains the implemented course
history and hysteresis. The receiver uses the same nominal cadence table with
public AIS measurements and qualified radar estimates. Its expected interval
can differ from the actual simulated transmission interval when data is missing
or noisy. M.1371-6, Annex 7, Table 46 defines navigation status in messages 1/2/3.
Class B message 18 (Table 68) omits it. A speed of zero alone cannot establish
navigation status. The [SAPIENT subset](SAPIENT_SUBSET.md) describes the official
velocity fields and the demonstrator metadata used to communicate AIS equipment.

## Maintenance across sources

The origin `u` is the instantaneous observation time used by the filter.
The send instant can follow `u`. An arrival is complete when the receiver has
the full report. The observation-to-arrival delay includes the pre-send hold,
delivery and resulting FIFO wait. Incorporation can follow arrival by a bounded
cycle or group wait. A maintenance check compares the current logical time with
the deadline and never resets an observation origin.

For a radar with observation period `P`, the default accumulated thresholds
are `E = u + 3P`, `L = u + 4P`, `D = u + 5P`. At `P = 5 s`, the
thresholds are 15, 20 and 25 s. A valid report processed at the third opportunity
can preserve the Updated label after two missed opportunities. The three
thresholds can be configured as increasing integers. Radar without a usable
period falls back to the time-based rule, with default phases of 6, 11 and 25 s.
The DROP marker stays outside tracking and evaluation. Its lifetime defaults
to 5 s, configurable from 1 to 10 s independently of sensor cadence.

For AIS, let `I` be the expected interval or the publicly configured fixed
experimental interval, and let `J = min(I, 180)`. The maintenance phases are

```
E = u + J
L = u + 3 * J
D = L + min(W, J)
```

The multiplier `k` is three. The LOST phase is the complete-reception grace
period. `W` is the existing maximum AIS LOST window (`tracking.ais_lost_max_seconds`),
configurable from 0.1 to 10 s in **Technical settings** with a default of 10 s.
With indeterminate cadence, the fallback is `E = u + 6`, `D = u + 30` and
`L = D - min(W, (D - E) / 2)`. With the default `W`, the ages are 6, 20 and 30 s.

| Expected interval | Updated through | LOST from | Complete-reception deadline |
| ---: | ---: | ---: | ---: |
| 2 s | 2 s | 6 s | 8 s |
| 5 s | 5 s | 15 s | 20 s |
| 30 s | 30 s | 90 s | 100 s |
| 180 s | 180 s | 540 s | 550 s |

The table gives ages since `u` with the default `W`. The longest known-cadence
deadline is 550 s. Experimental intervals above 180 s can still be generated at
their configured rate. Their maintenance calculation uses 180 s.

`E` is the last instant labelled Updated, `L` is the first instant labelled LOST
and `D` is the inclusive receipt deadline. Prediction covers `E < t < L`.
Admissible reports are processed before a publication is labelled. A track
uses the latest support deadline for each phase. Updated can still describe
a projected position with an ageing observation. Repeated measures,
projection and identity-only or EO/IR updates leave kinematic lifetimes
unchanged. An unknown speed stays unknown.

With `J = 30 s`, two consecutive missed reports place the next nominal
observation at age 90 s. A compatible and admissible position fully received by
age 100 s can preserve the track, including at the boundary. The receiver can
protect the track during the finite wait for incorporation under either
processing policy. While the report is pending, the estimate and AoI still
use the last incorporated observation. After expiry, an admissible position can
start a new identifier. Recorded deadlines and states are retained on playback.

LOST positions continue to be projected and published and contribute to GOSPA
when they are confirmed and a reference is available at the same instant.
The sweep counts, AIS multiplier and maximum LOST duration are design
heuristics. A longer grace can preserve continuity through more delayed reports
and may also prolong publication of stale estimates.

With sufficient independent radar evidence, the receiver can revise an existing
AIS expectation once per origin while that support is valid. The revision keeps
the original AIS age. A revision that shortens the deadline can be applied
through the second expected opportunity of the proposed cadence. Later admissible
positions renew their own source support. Cadence inference affects maintenance
and leaves the EKF measurement vector unchanged.

## GOSPA time reference

Confirmed and reference positions are compared at the same publication time,
in metres on the same ENU plane. The evaluator converts session time
to local execution time to query its simulated world, then timestamps the
resulting positions with the publication's session time. When reading the
recording, Analysis requires an exact time match in `evaluations`.
With reception active, outputs after the producer's known interval can continue
predicting and have no GOSPA value because future ground truth is unavailable.
This differs from empty sets with a valid reference.

## Interpreting a new evaluation

Recorded GOSPA and AoI series retain the producer's definitions.
Changing the subset, cutoff, order or allocation in a study produces a
separate [derived evaluation](POSTHOC_ANALYSIS.md). At order two the
component costs are in square metres. Sum the costs before taking the
square root to obtain metres. Component costs for omission and false
tracks require the decomposable case (α = 2). A low localisation term
on its own is insufficient when few pairs match. Compare support,
unassigned objects and unassigned estimates as well.

For a worked study with paired comparisons, cutoff sensitivity and object
selection, see [Reproducing the Cartagena study](REPRODUCIBILIDAD.md).

## Reproducible checks

`tests/simulation/test_sensor_science.py` checks covariance and noise separation,
reproducible realisations, 1 024 bearing samples with a 1:10 standard-deviation
ratio, accuracy 1 for both classes, a binomial sample with accuracy 0.65,
independence of confidence and losses, distinct timestamps, admissible and
out-of-sequence EO/IR reports with a six-second delay, bearing ambiguity without
ground-truth resolution, and all five AIS options.

The tests exercise SAPIENT bytes over local TCP sockets, independent services,
reading the configuration that actually ran, and SQLite attributes.
[Sensor checks](../tests/simulation/test_sensor_science.py) ·
[Verification from source](VALIDATION.md)
