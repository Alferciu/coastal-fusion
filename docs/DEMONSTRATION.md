# Cartagena demonstration as an experimental reference

The source distribution includes this example. The
[integrated evaluation exercise](EVALUACION_INTEGRAL.md) provides a longer
example with additional observation and association cases.

The six-vessel example is the editable JSON scenario
`scenarios/Examples/cartagena_demonstration.json`. It lasts 180 seconds, uses
seed 42 and includes three fixed sensors. Positions use local ENU with WGS84
origin 37.580000, -0.983000.

The simulated sensor sites are radar at 37.588800, -0.962000, AIS at
37.604000, -0.981500, and EO/IR at 37.591500, -0.995000. They were checked
against the detailed IGN/SCNE coastline and harbour lines in the offline atlas.
They are on land and represent hypothetical sites. The atlas supplies visual
context only. It is neither a nautical chart nor a certified navigability mask.
The model omits terrain, buildings and line of sight.

## Open and run

1. In Simulator, choose `cartagena_demonstration.json` from **Examples**.
2. Check the six vessels and the radar, AIS and EO/IR sensors. The sensor ranges
   are 8 km. Radar and EO/IR produce observations every five seconds. AIS follows
   each vessel's configured equipment.
3. For a faster run, enable **Test mode** before activating reception in the
   **Surveillance console**. Start the Simulator at 1× or select 10× in Test mode.
4. Inspect the tracks, their sources, AIS identities, EO/IR classifications and
   AoI. The simulated reality display adds a reference for evaluation. Track
   updates use sensor reports.
5. Let the 180-second run finish. In normal mode stop reception to close the
   recording. In Test mode wait for maintenance to finish. Open the closed SQLite file in **Analysis**.
   Replay the intervals below and inspect the reports and metrics.

## Scenario contents

| Vessel | AIS equipment | Movement or condition |
|---|---|---|
| Entrada a Cartagena | Class A | Approaches the harbour entrance at 6 m/s. Radar reports stop at 45 s and resume at 75 s. AIS and EO/IR remain available. |
| Salida de Cartagena | Class A | Passes through the entrance in the opposite direction at 5 m/s along a separate route. |
| Cruce hacia el este | Class B SO | Crosses the area at 5 m/s. |
| Cruce hacia el norte | Class B CS | Crosses the same area at 5 m/s with a small time separation. |
| Giro de noventa grados | No AIS | Travels west before turning north at 5 m/s. Radar and EO/IR can still observe it. |
| Ausencia y recuperación | Class B SO | Travels at 5 m/s. All three sources are interrupted from 70 s until 110 s. Each resumes on its own schedule. |

The speeds correspond to approximately 9.7–11.7 knots. Routes and change
times are reproducible. The turn follows the geometry of the route without a
hydrodynamic manoeuvre model. Vessel identities are simulated test values.

The two larger vessels use Class A as a representative choice for the
simulated merchant traffic. The smaller vessels exercise Class B SO, Class B CS
and a non-cooperative case. Equipment is editable and independent of the
displayed vessel class. These choices imply no legal requirement. At these
speeds and on a steady course, Class A reports every 10 s and Class B equipment
every 30 s. The simulator omits AIS static and voyage messages. For Class A, the project
encodes navigation status in SAPIENT additional information. Class B position
messages omit it. See the [AIS profile](SAPIENT_SUBSET.md).

## What to check

- Candidates form at the start. Measurements from different instants confirm
  tracks. AIS also supplies identity, and EO/IR supplies a class when the
  direction matches a unique track.
- Between 45 and 75 s, the inbound vessel stops producing radar reports. AIS and
  EO/IR observations continue. Check the position origin times in the Inspector.
- For *Ausencia y recuperación*, inspect the prediction at 95 and 105 s.
  In the tested example the track survives the interruption. Its position
  updates at 110 s and its AIS identity refreshes at 120 s.
- In Analysis, compare each report's incorporation and observation times and
  inspect the resulting AoI and GOSPA.

EO/IR classification accuracy is set to 1 to isolate association. The reported
confidence of 0.9 is an attribute of the report.

[AIS intervals, TCP and replay checks at 1× and 10×](../tests/simulation/test_ais_schedule_and_oracle.py) ·
[Integrated evaluation exercise](EVALUACION_INTEGRAL.md)
