# Integrated evaluation in Cartagena

This page describes the **290-second bundled example**. For the 915-second
research scenario and seeds 6200–6299, use the [reproduction guide](REPRODUCIBILIDAD.md).

Load **Cartagena · evaluación integral** (`cartagena_evaluacion_integral.json`)
in the Simulator. Choose a processing policy before activating reception.
A [batch](BATCH_RESULTS.md) lets several policies process the same reports.
All times below use the simulation clock and include both endpoints.

**How to read the example.** The measurements, identifiers and statistics below
come from two recordings of this scenario. The first is labelled **Available groups**
in the recording. It processed the camera report at 86 s on receipt. The second
used **By cycles** with a 5 s period. The default **By available groups** policy
waits 0.52 s after the first admissible report of each group. To investigate
processing on receipt, select **Immediate**. Inspect the associations and
track lifetimes in each run before drawing conclusions from the comparison.

The scenario lasts 290 s and uses seed 6017. Radar produces observations every
4 s and the directional camera every 7 s. Two AIS receivers receive the same
message from each vessel with their own delays and losses. AIS reporting
frequency depends on the equipment class, speed and manoeuvres. The Class A
launch supplies positions more often than the anchored merchant vessel.
The scenario specifies movement and observation conditions. The tracker
assigns tracks when it processes the reports. The table summarises a reference
run for this configuration and seed.

| Time | What to check | Observed result |
|---|---|---|
| 0–44 s | Initiation, convoy and anchored merchant vessel | All four references remain unassigned through 4 s. By 5 s, each has a track under both policies. |
| 45–105 s | Crossing and separation | The launch and the fishing vessel approach within 60.02 m at the 81 s publication. The camera produces ambiguous observations with origin times from 51 to 100 s. The launch accelerates at 95 s and the fishing vessel changes course and speed at 99 s. |
| 106–127 s | Partial outage and prediction | Radar stops from 108 to 122 s while AIS and EO/IR continue. At 116 s the fishing vessel is more than 100 m from its previous prediction. One missed target and one track without an associated reference appear. |
| 128–165 s | Duplicates and delayed deliveries | **AIS del dique oeste** delays reports with origin times from 128 to 146 s. A report with origin 128 s arrives at 135.214518 s and both policies reject it as out of sequence. The fishing vessel's reference matches a track again at 129 s under available groups and at 130 s under cycles. |
| 166–206 s | Complete silence and track expiry | No detections arrive between 165.008618 and 208.229667 s. The launch turns during the outage. From 178 to 189 s its track falls outside the spatial threshold, producing one false track and one missed target. At 190 s the remaining tracks expire. GOSPA is 141.42 m with four missed targets. |
| 207–233 s | Reacquisition after DROP | The launch has a confirmed track again at 211 s under available groups and at 215 s under cycles. All four references have assignments again at 218 s and 220 s, respectively. |
| 234–290 s | Recovery with the same identifier | Reports for the auxiliary vessel stop at 235 s and resume at 251 s. Its track is in prediction at 239 s and LOST at 244 s. Both policies recover TR007 with a radar observation from 252.5 s. The recovered track is published at 253 s under available groups and at 255 s under cycles. |

## Reading the results

- **Age of Information.** For TR003 under available groups, incorporating an
  AIS report between 10 and 11 s gives position and identity ages of 1 s.
  Incorporating radar between 12 and 13 s reduces position age from 2 to 0.5 s
  while identity age rises from 2 to 3 s. Incorporating EO/IR between 16 and
  17 s reduces classification age from 7 to 1 s while position and identity
  ages rise.
- **Verification.** Each policy recorded 291 evaluated publications and
  received 545 SAPIENT messages. The content, timing and per-source reception
  order matched. GOSPA was recalculated from the confirmed positions and
  references at each publication. Available groups and cycles recorded 73 and
  74 AIS duplicates, 15 and 7 out-of-sequence rejections, and 75 and 81
  ambiguous EO/IR decisions, respectively. Mean GOSPA was 49.81 and 53.44 m
  for this scenario and seed.

### Cost of a missed target or false track

The scenario uses `p = 2` and `c = 100 m`. The evaluator uses the Euclidean
distance between confirmed track positions and reference positions at the same
instant and in the same east–north plane. Stone Soup 1.9.1's `GOSPAMetric`
fixes `α = 2`. With these parameters, each unmatched reference and each
confirmed track without a matching reference contributes
`cᵖ/α = 100²/2 = 5,000 m²` to its component. Total GOSPA is the square root
of the sum of the three costs. Component costs use m² and the total uses m.
[GOSPA formulation, Proposition 1](https://arxiv.org/abs/1601.05585)

| Publication | Localisation (m²) | Missed targets (m²) | False tracks (m²) | Total GOSPA (m) |
|---|---:|---:|---:|---:|
| 178 s | 853.85 | 5,000 | 5,000 | 104.18 |
| 190 s | 0 | 20,000 | 0 | 141.42 |

The values match in both recordings. At 178 s, a track's projected position
exceeds the allowed assignment distance. One reference is missed and one
track is unmatched. At 190 s, all four references remain unassigned after
the tracks expire.

### EO/IR ambiguity at the crossing

At **86.000000 s**, **EO/IR de la bocana** measured a bearing of **164.538212°**
from true north and reported the class `Small boat`. Report
`01KDVDQXZG7XS9VXGX82NBZQ2W` was sent at **86.150000 s** and arrived at
**86.891315 s**. The first policy processed it at arrival and cycles processed
it at **90.000000 s**. The reported camera position was E = −1,059.809 m and
N = 1,276.437 m. The SAPIENT report contains azimuth and classification. The
range field is absent.

Association projects the confirmed tracks to the observation origin at
**86 s under both policies**. All four tracks were within the camera's
declared coverage, with heading 155°, aperture 85° and nominal range 6,200 m.
The next check uses a unitless Mahalanobis distance strictly less than 3,
accounting for angular uncertainty in the track and the camera, whose nominal
standard deviation is 0.65°. The vessel names in the table are identified by
the reported MMSI stored on each track. The association algorithm uses
geometry and uncertainty.

| Vessel | Available groups | Cycles | Estimated azimuth | Mahalanobis distance | Compatible |
|---|---|---|---:|---:|---|
| Lancha de servicio | TR003 | TR001 | 164.604514° | 0.099558 | Yes |
| Pesquero de través | TR001 | TR004 | 165.432643° | 1.329593 | Yes |
| Auxiliar en convoy | TR002 | TR003 | 167.174906° | 3.882025 | Outside the gate |
| Mercante fondeado | TR004 | TR002 | 157.433949° | 10.575007 | Outside the gate |

The system recorded **Ambiguous** and left the report unassociated. Both
compatible tracks kept their classification from origin time 37 s. At
**93.000000 s**, the camera recorded another bearing, **163.113175°**, in
report `01KDVDR4T8AFAJY3J135XA14WY`. Only the launch was compatible, with a
distance of 0.700563 compared with 3.642976 for the fishing vessel. The
launch's classification was updated when the report was processed at
**93.671968 s** under available groups and **95.000000 s** under cycles. The
classification kept 93 s as its origin. The earlier report remained recorded
as ambiguous.

To examine this event in a new run, open the SQLite recording in
**Analysis**. In the report table, locate EO/IR observations at 86 s and
93 s, then compare their association decisions and the publications
following incorporation. The identifiers in the table are local to the
recordings used for this example.

The possible associations were checked by replaying the recorded SAPIENT bytes in
incorporation order and reconstructing the sensor contexts from their
messages. For each policy, the replay matched the decisions for the 174
reports incorporated through 95 s and the states, covariances and
classification origin times of the 96 publications in that interval. The
report rows and map timestamps were checked in Analysis using copies of both
recordings.
