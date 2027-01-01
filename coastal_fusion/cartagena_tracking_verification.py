"""Verify the Console's frame and early associations on definitive Cartagena."""

from time import monotonic, sleep

from PySide6 import QtWidgets

from .config import ScenarioConfig
from .recording import RecordingReader


def verify_cartagena_context(window, scenario_path, *, snapshot_path=None):
    """Run the actual Console-first Test mode workflow through the Simulator."""
    scenario = ScenarioConfig.load_scenario(scenario_path)
    if window.editor.origin_confirmed or scenario.duration < 16:
        raise AssertionError("This verification needs an empty Console and at least 16 s of Cartagena input.")
    window.spaces.setCurrentIndex(0)
    window.console_processing.setCurrentIndex(window.console_processing.findData("available"))
    window.console_group_wait.setValue(.25)
    window.console_test_mode.setChecked(True)
    window.activate_reception()
    receiver = window.receiver
    initial_origin = (receiver.public_config["origin_latitude"], receiver.public_config["origin_longitude"])
    scenario_origin = (scenario.origin_latitude, scenario.origin_longitude)
    if initial_origin == scenario_origin or receiver.recording_path is not None:
        raise AssertionError("The Console must initially be waiting without the scenario.")
    visual_samples = []
    try:
        window.editor.set_configuration(scenario)
        window.sim_rate.setCurrentIndex(window.sim_rate.findData(10.))
        window.truth_check.setChecked(True)
        window.start_simulator()
        deadline = monotonic() + 15
        overlay = window.console_map
        for threshold in (1., 8., 16.):
            while (receiver.latest_snapshot is None or receiver.latest_snapshot.time < threshold
                   or window.simulator.display_snapshot()["time"] < threshold):
                if window.simulator.error or monotonic() > deadline:
                    raise TimeoutError(window.simulator.error or "Cartagena never reached its early tracking interval.")
                QtWidgets.QApplication.processEvents()
                sleep(.02)
            window.refresh()
            truth = {point.truth_id: point.state for point in overlay.live_truth or ()}
            if len(truth) != 4 or not overlay.items_by_layer.get("truth"):
                raise AssertionError("Cartagena's live reference is not visible in the Console.")
            if overlay.reference_presented_at < threshold or any(
                    abs(point[0]) > 12000 or abs(point[2]) > 12000 for point in truth.values()):
                raise AssertionError(
                    f"Expected Cartagena reference at or after {threshold:g} s, "
                    f"got {overlay.reference_presented_at!r} s in {overlay._origin()} "
                    f"with positions {truth!r}."
                )
            visual_samples.append({"time": overlay.reference_presented_at, "count": len(truth),
                                   "service_east_m": truth["service"][0]})
        if any(b["service_east_m"] <= a["service_east_m"] for a, b in zip(visual_samples, visual_samples[1:])):
            raise AssertionError("The service vessel did not advance across all reference samples.")
        if snapshot_path is not None and not overlay.grab().save(str(snapshot_path)):
            raise RuntimeError("The Console map verification image could not be saved.")
        window.truth_check.setChecked(False)
        window.refresh()
        if overlay.live_truth or overlay.items_by_layer.get("truth"):
            raise AssertionError("The Console retained the live reference after the option was cleared.")
        capture = receiver.last_recording_path
    finally:
        if window.simulator:
            window.stop_simulator()
        window.stop_reception()

    with RecordingReader(capture) as reader:
        config = reader.configuration
        origin = (config["origin_latitude"], config["origin_longitude"])
        if origin != scenario_origin or len(config["sensors"]) != len(scenario.sensors):
            raise AssertionError("The captured Console frame or source settings differ from Cartagena.")
        if config["data_group_wait"] != .25 or config["temporal_mode"] != "available":
            raise AssertionError("The receiver lost the previously selected processing policy.")
        samples = []
        seen = set()
        for value in reader.iter_publications():
            if value["time"] > 16.:
                break
            seen.update(track["number"] for track in value["tracks"])
            if value["time"] in {1., 2., 10., 16.}:
                samples.append({"time": value["time"],
                                "tracks": [track["number"] for track in value["tracks"]],
                                "confirmed": [track["number"] for track in value["tracks"] if track["confirmed"]]})
        radar = [report for report in reader.reports(50)
                 if report.kind == "radar" and report.observed_at == .5]
        if len(radar) != 3 or any(report.association != "candidate_update" for report in radar):
            raise AssertionError("The first radar scan did not update the existing AIS candidates.")
        if len(seen) != 4 or [len(sample["confirmed"]) for sample in samples] != [0, 0, 3, 3]:
            raise AssertionError("Additional tracks were initiated during the reproduced interval.")
        return {
            "scenario": str(scenario_path), "duration_s": scenario.duration, "seed": scenario.seed,
            "clock": "simulated", "rate": 10., "policy": "available", "group_wait_s": .25,
            "initial_origin": initial_origin, "effective_origin": origin, "sources": len(config["sensors"]),
            "samples": samples, "visual_reference": visual_samples, "reference_hides_when_unchecked": True,
            "first_radar": [{"origin_s": report.observed_at, "receipt_s": report.received_at,
                             "incorporation_s": report.incorporated_at, "decision": report.association,
                             "track": report.track_number} for report in radar],
        }
