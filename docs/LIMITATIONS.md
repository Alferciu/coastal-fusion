# Coastal Fusion limitations

## Scientific and data scope

- The demonstrator uses simulated sources and local TCP. It implements a subset
  of SAPIENT. BSI Flex 335 certification and trials with physical sensors,
  public AIS or external networks are out of scope.
- Radar and AIS provide kinematic data. MMSI is a reported identity, and
  repeated receptions of the same AIS product are retained for inspection.
  EO/IR provides a bearing and a simulated class. Its binary model treats the
  probability of correct classification, reported confidence and losses
  separately. A bearing compatible with multiple tracks remains unassociated.
  [Scientific parameters](SCIENTIFIC_PARAMETERS.md)
- The coverage received in the Surveillance console depends on the source's
  StatusReport. The sector in the Simulator limits detections in the model.
  The project does not model terrain, propagation, occlusion or mechanical
  scanning. Coastal layers provide visual context. ENU and distance
  diagnostics are limited to local geometry and the prepared positions and
  routes. [Local geography](LOCAL_GEOGRAPHY.md)
- AIS maintenance uses the expected reporting interval up to 180 s. Radar uses
  its own sweep counts. Confirmed tracks can continue to publish projected
  positions during prolonged silences. The error depends on the motion after the
  last measure. The demonstrator conveys navigational status where the equipment
  legitimately reports it. [Maintenance across sources](SCIENTIFIC_PARAMETERS.md#maintenance-across-sources) ·
  [SAPIENT subset](SAPIENT_SUBSET.md)
- The initial velocity prior of 8 m/s per component can place fast-target
  observations outside the association gate. The 100 kt experiment uses an
  explicitly wider prior. This also admits more plausible associations,
  including false ones. The recorded tests cover the geometries and reporting
  intervals of the cases tested. [Fast-target test](../tests/tracking/test_fast_target_tracking.py)

## Recordings and interpreting results

- The recording reader requires a `coastal-fusion-recording` SQLite database
  with schema version 3. Track identifiers TR001–TR999 form a finite range
  per session.
- GOSPA is retained only for publications with reference data from the same
  instant. AoI reconstruction uses the recorded origins and incorporations
  over each track's lifetime. The overall mean uses confirmed tracks with
  available data. Origin, delivery, incorporation and publication times are
  read separately. [Recording analysis](ANALYSIS.md)
- The specified delays and losses are reproducible model conditions. The
  logical clock has microsecond resolution. TCP wall-clock times and visual
  animation are logged or displayed separately. The effect on GOSPA depends
  on the configuration, inputs and reception policy.
  [Timing examples](SCIENTIFIC_PARAMETERS.md#incorporation-and-rejection-examples)
- The EO/IR ray preserves the received bearing. Its map length is for display.
  It is guided by a published estimate when there is an association and shown
  as a limited segment otherwise. The visible history may omit earlier reports
  that remain available in SQLite.

## Interface and resources

- Compact files preserve published states. Raw sensor messages, causal
  reconstruction between publications and detailed recording playback
  require a full recording. Series alone cannot supply absent states.
  Keep the manifest and selected full recordings with a mixed batch.
  The compact file size is not a bound on temporary disk consumption.
  [Retention and working space](COMPACT.md)
- A cold index scans the input. A later opening can reuse a validated
  cache. A dense plot may need a wider page, fewer columns or separate
  compositions. A recipe still needs the original sources and compatible
  fonts for a faithful layout. [Figure layout](FIGURE_COMPOSER.md)

- Batch capture requests 10× by default. The experimental clock and reports
  are preserved even if the computer takes longer. Batch throughput depends
  on the workload and available resources. With large recordings,
  reconstructing the full curves can take time. Analysis offers paginated recording tables
  and can be detached as a workspace. [Batch execution](BATCH_RESULTS.md)
- Objects are edited while the Simulator is stopped. Manual operations on
  filter tracks are outside the current scope.
- Some standard dialogs may show system controls in English while the
  application is in Spanish. [Current validation](VALIDATION.md)
