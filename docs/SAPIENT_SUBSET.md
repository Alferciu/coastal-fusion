# SAPIENT subset in the coastal demonstrator

The demonstrator serialises Protocol Buffers messages using the local
`BSI_Flex_335_v2.0` schemas. It exchanges radar, AIS and EO/IR observations
between sensor nodes and a receiver. The use of these schemas and the checks
described here do not constitute certification or a claim of full BSI Flex 335
conformance.

## Schemas, provenance and licence

The 17 schemas in `proto/sapient_msg/` consist of `proto_options.proto` and
16 files in `bsi_flex_335_v2_0/`. The project preserves a copy from the official
[Dstl SAPIENT-Proto-Files](https://github.com/dstl/SAPIENT-Proto-Files)
repository. The README for that copy refers to the
[BSI Flex 335 specification page](https://knowledge.bsigroup.com/products/sapient-network-of-autonomous-sensors-and-effectors-interface-control-document-specification/standard).
The 17 files match the Dstl revision
[`244a741c13bcee628f84944aef91e4a66854bd7d`](https://github.com/dstl/SAPIENT-Proto-Files/commit/244a741c13bcee628f84944aef91e4a66854bd7d)
of 4 June 2024, including the original line endings.

`proto/schema_manifest.json` records the official commit and tree, the date
and method of verification, local paths relative to `proto/`, upstream paths,
sizes, SHA256 and Git blob SHA1 hashes, and raw URLs pinned to the commit.
This verifies provenance against that specific official revision only.

The original `.proto` headers attribute Crown Copyright 2024 to Dstl. The
project preserves these headers, the upstream README and
`proto/sapient_msg/LICENCE.txt`. The licence file identifies Crown owned
Copyright 2023 and licenses the Protocol Buffers files under the
[Apache License 2.0](https://www.apache.org/licenses/LICENSE-2.0) unless
otherwise indicated. The licence for those files and the rights to the BSI
specification are distinct. Consult the original texts for their terms.

## Implemented messages

Each message is carried inside a `SapientMessage` with a `timestamp`,
a UUID in `node_id` and exactly one payload. The codec emits four payload types.

| Message | Payload and purpose |
| --- | --- |
| `Registration` | Node type and `radar`, `ais` or `eoir` subtype, ICD version, name, detection capability, status interval, coordinate references, default mode and simulated node data. Declares independent detections and any classes, identity or ENU velocity the node can report. |
| `RegistrationAck` | Explicit acceptance flag, including `false`. The sender is the receiver's stable UUID and `destination_id` is the sensor node. |
| `StatusReport` | Report ULID, normal system operating status, new information, active mode, node position and field of view with orientation from true north, range and horizontal aperture. |
| `DetectionReport` | Report ULID, object ULID and measurement, with AIS MMSI and optional ENU velocity or an EO/IR classification when applicable. |

The mandatory task structure in `Registration.ModeDefinition` contains the
region and coordinate references. It declares `concurrent_tasks = 0` and
advertises no commands. Tasks, effectors, alerts, fusion hierarchies and the
full set of SAPIENT messages and behaviours fall outside the implemented subset.

Each sensor advertises `TRACKING_TYPE_NONE`. Its `object_id` values represent
independent detections. In each emitted `DetectionReport`, `object_id`
deliberately equals `report_id`. Each observation receives its own ULID, with
no persistent object identity carried across reports. AIS places the MMSI in
`DetectionReport.id`, leaving the ULID `object_id` intact. The AIS detection
definition declares `id` with `MMSI` units in category `DETECTION`, as `id` is
a native detection field (BSI Flex 335, Tables 36 and 69). Node UUIDs are stable.
ULIDs are reproduced using the event's UTC milliseconds, taken from observation
time for detections, and 80 bits of SHA256 derived from the node, domain and
sequence. Detection reports use the `detection` domain and status reports use
`status`. The sequence distinguishes observations from the same source.

## Spatial references and 2D geometry

Horizontal state uses east and north coordinates in a local ENU plane. The
origin's latitude, longitude and height are public configuration. The codec
retains that origin and the time epoch. Vessel states, identities and ground
truth positions stay outside the codec.

| Source | Measurement in the internal interface | SAPIENT representation |
| --- | --- | --- |
| Radar | Angle in radians, measured anticlockwise from east, and range from the sensor in metres. | `RangeBearing.azimuth = (90 - degrees(bearing)) mod 360`, `range` in metres, `DEGREES_M` and `TRUE` datum. |
| AIS | Horizontal east and north position. | `Location.x` contains longitude, `y` latitude and `z` ellipsoidal height, using `LAT_LNG_DEG_M` and `WGS84_E` datum. When present, `id` contains exactly nine MMSI digits. |
| EO/IR | One horizontal angle in radians using the same internal convention as radar. | `RangeBearing` with azimuth, `DEGREES_M` and `TRUE` datum. Range and elevation are omitted. The message contains no Cartesian position for the object. |

The AIS conversion uses `pymap3d.enu2geodetic` with local `up = 0`. It retains
the resulting ellipsoidal height so `geodetic2enu` can reverse the transformation
without losing the horizontal position in the plane. That `z` completes a
coordinate transformation. It does not represent an independent AIS height
measurement. If an external message omits `z`, the decoder uses the public
height of the origin, with the resulting horizontal approximation.

`StatusReport` communicates the sensor position in WGS84 and its orientation
through `field_of_view.range_bearing.azimuth`. Detection azimuths are already
relative to true north, so the receiver uses them without adding the sensor
orientation.

EO/IR declares and reports the strings `Large ship` and `Small boat`. A report
contains at most one class and, when available, its confidence between 0 and 1.
An azimuth-only report can associate with a confirmed track without providing a
class. In that case the track retains its previous classification, confidence
and observation time. The association does not count as an attribute update
or refresh the age of the kinematic information. The two classes implement a
limited classification model. A complete taxonomy, probabilistic calibration
and optical identification of individual vessels are outside its scope.

## Clocks and temporal provenance

For detections, `SapientMessage.timestamp` preserves the observation instant,
computed from the configured UTC epoch plus `Observation.observed_at`. A
delayed transmission still carries that instant. Control messages use the
timestamp of the control event that generated them.

The Simulator can log planned transmission and delivery times for diagnostics.
Active reception timestamps complete frames using its local clock or the current
Test mode instant. SAPIENT conveys the observation origin. With no transmitted
sending time, the receiver validates observation ≤ complete reception within
one microsecond. The engine stamps incorporation when it processes the report.

In Test mode, the transport confirms the expected number of complete reads to
seal a clock step. Counts stay out of tracking. Normal mode receives SAPIENT
using the local clock. The simulated event engine drives the test clock
independently of transfer duration and the operating system's wall clock.

## Registration and receiver context

`SourceRegistry` receives a separate codec and a public inventory of expected
sources. The standalone reception service can add an unknown UUID when that
source successfully registers. Before accepting a detection, it must have
received and validated a real `Registration` followed by a `StatusReport` from
that source. Registering again invalidates the previous status until a new
status arrives. The status mode must be declared in the registration.

The receiver updates position, orientation, aperture and range from the
received `StatusReport`. It obtains the type and name from the registration.
The type must match the public inventory. Nominal uncertainties for angle,
range and position come from that known inventory. The tracker does not receive
the realised measurement error or a ground truth identifier. The decoded
`Observation` data-transfer object holds the measurement, protocol IDs, times and
metadata declared by the sensor.

Independent sources use the SAPIENT port alone with any of the three processing policies.
With available groups, the receiver closes each source/origin group after the
configured `data_group_wait` from its first complete and admissible report.
A report received at the deadline can join that group. Later reports are
decided against the closed group and processed frontier. The standalone
`receive` command configures the same policy with `--group-wait`.

## Implemented validation

Protocol Buffers serialisation alone does not enforce the custom options in
`proto_options.proto`. `SapientCodec` checks them recursively when constructing
or parsing a message.

- Every `is_mandatory` field must be present and each mandatory `oneof` must
  have a selection. Mandatory lists need elements and mandatory strings need
  text. Numeric zero and Boolean `false` are valid field values and are
  distinguished from absent optional fields.
- UUIDs must be canonical. ULIDs must have 26 Crockford characters and a valid
  range. Present enum values must be defined and may not be `UNSPECIFIED`.
- Floating-point values must be finite and timestamps must be within the
  Protocol Buffers range.
- Checks cover the four implemented payloads, the supported ICD version and
  sensor types, positive intervals, consistent coordinate references and datum,
  detection definitions, the AIS MMSI declaration and both EO/IR classes.
- Status must contain a valid position, mode and field of view. Latitude and
  longitude must lie within their bounds, azimuth in `[0, 360)`, and aperture
  in `(0, 360]`. Detection ranges must be non-negative and field-of-view ranges
  positive. Confidence values must lie in `[0, 1]`.
- Decoding checks that geometry matches the source type. The receiver also
  checks registration, status and temporal order.

`parse` raises `ValueError` for empty or malformed payloads or payloads larger
than 4 MiB. These checks cover the structure and semantics used by the
demonstrator. They do not test every requirement in the specification, general
interoperability with external implementations, physical sensor accuracy or
the authenticity of a declared identity.

## Transport and technical limits

### AIS equipment and ground velocity

For nominal AIS products, `DetectionReport.enu_velocity` carries the east and
north components derived from the communicated speed and course over ground.
The active source mode declares ENU, WGS84 and metres per second. The
simulated product quantises speed to 0.1 knot and course to 0.1 degree before
converting to ENU. Unavailable or saturated speed omits the optional velocity
field. The demonstrator supplies 0.05 m/s per axis in the official optional
error fields and interprets those errors as standard deviations for cadence
inference. An absent error does not imply zero uncertainty. Velocity is kept
outside the position measurement vector used by the Kalman filter.

An AIS receiver can derive equipment class from the received AIS message type
and confirm SO or CS from the Class B unit flag in message 18. The dynamic
Class A messages 1, 2 and 3 include navigation status. Message 18 has no
navigation status. These definitions are in
[ITU-R M.1371-6, Annex 7, Tables 46 and 68](https://www.itu.int/rec/R-REC-M.1371-6-202602-I/en).
The demonstrator forwarder supplies these attributes when present.

BSI Flex 335 provides a discretionary `SapientMessage.additional_information`
string in the message wrapper
([Table 1 and Annex A.1](https://www.bsigroup.com/siteassets/pdf/en/insights-and-media/insights/brochures/bsi-flex-335.pdf#page=19)).
AIS equipment and navigation status have no standard SAPIENT representation
in this subset. The wrapper is a standard field. The protocol below is a
Coastal Fusion convention declared separately by each AIS source:

- The source includes `category = "coastal-fusion"`,
  `type = "ais-report-profile"` and `value = "1"` in
  `Registration.capabilities` (BSI Flex 335, Table 19).
- The wrapper for a detection can carry the prefix
  `coastal-fusion/ais-report-profile/1 ` followed by a JSON object. A nominal
  example is `{"mode":"nominal","equipment_class":"A","navigation_status":"at_anchor"}`.
  The equipment class can be `A`, `B_SO` or `B_CS`. Navigation status is
  optional and only applies to Class A.
- The explicit experimental fixed mode uses, for example,
  `{"mode":"fixed","period_seconds":30.0}`. Its period describes the fixed
  test profile. The official detection payload remains position-only.
- The receiver accepts the convention only after a matching registration.
  It validates the fields in the context of that report and stores the accepted
  metadata alongside the original SAPIENT payload. Missing or unsupported
  profiles leave the corresponding attributes unknown. Independent sources
  may send only the official position and velocity fields.

This approach uses the purpose of the discretionary wrapper field and keeps
`object_info` and `track_info` within their specified vocabulary (BSI Flex 335,
§6.2.5.20, Table 37). A source using the wrapper convention does not need the
Simulador's local clock-control channel. The receiver uses its finite fallback
when the available evidence cannot establish a usable cadence. The simulated
world, the exact future transmission times and the future link behaviour stay
at the producer.

### Radar observation period

A radar can declare a typical time between observation opportunities in the
active mode's `DetectionDefinition.detection_performance` list
([BSI Flex 335, §6.2.5.23 and Table 40](https://www.bsigroup.com/siteassets/pdf/en/insights-and-media/insights/brochures/bsi-flex-335.pdf#page=53)).
Coastal Fusion uses the project-specific `type = "coastal-fusion.observation_period"`,
`units = "s"` and a decimal string in `unit_value`. The receiver first checks
for an unambiguous valid value in the active mode and then uses an explicitly
configured public period, when available. `StatusDefinition.status_interval`
is the interval between status messages, separate from the detection period
(§6.2.5.5, Table 21).

### Repeated AIS receptions

When several AIS receivers observe a transmission at the same instant with
the same configured position uncertainty, the simulator shares the reported
GNSS product. Each receiver retains its own UUID, messages, losses and delays.
After deserialisation, the coordinator compares the origin time, reported
position and MMSI. It records identical copies as
`duplicate` and applies the measurement once. Receptions and their timestamps
remain in the records.

Deduplication uses the MMSI as part of the product comparison. Track association
does not use the MMSI as a key or consult ground truth identifiers. Products
with different origin times or contents follow normal processing. This rule
implements the simulated model and does not guarantee detection of every
duplicate on an external AIS network.

`LocalTcpNetwork` maintains one persistent local TCP connection per source,
with concurrent readers and ACKs from receiver to sensor. Each message has a
four-byte little-endian `uint32` length prefix. The receiver handles partial
reads and consecutive messages, rejecting lengths of zero or greater than
4 MiB before reading the body. A premature closure, reader error or transfer
lasting more than the technical limit of 10 seconds causes an explicit run
failure. Shutdown releases sockets and waits for the threads.

Connections use loopback only. Network discovery, remote transport, operational
retries, authentication and encryption are outside the transport's scope.
The 10-second limit protects the transport without adding experimental latency
or changing the simulation clocks.

## Reproducible regeneration

Run `scripts/generate_protos.py` with the project environment's Python from
any directory. From the repository root in PowerShell, use the following command.

```powershell
.\.venv\Scripts\python.exe -B scripts/generate_protos.py
```

The helper checks the paths, sizes and SHA256 hashes of the 17 schemas against
the manifest. It finds Google's `_proto` directory in the installed
`grpcio-tools` package, runs `grpc_tools.protoc` with absolute paths and the
same interpreter, and writes all 17 generated modules to `sapient_msg/`.
It then checks the schemas again and tests importing `SapientMessage` in a new
interpreter. The operation uses the installed dependencies and local schemas,
leaving the manifest intact. It performs no downloads or installations. The
generated output is kept as written by the generator.
To reproduce the exact generated bytes, keep the compiler and runtime versions
pinned by the project.

The tests in `tests/reception/test_protocol.py` and
`tests/reception/test_transport.py` cover the four messages, explicit `false`
and zero values, recursive validation, semantic and temporal errors, angle
conventions, AIS conversion, absent EO/IR range, context provenance,
determinism, fragmentation, concurrent real TCP connections, ACKs, reader
errors and resource release.
