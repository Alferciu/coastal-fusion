"""The Analysis workspace projects campaign variants from one SQLite file."""
import hashlib
import math

from coastal_fusion.analysis_comparison import VariantComparison
from coastal_fusion.analysis_panel import AnalysisPane
from coastal_fusion.campaign_capture import capture_campaign
from coastal_fusion.campaign_store import campaign_variants, process_variant
from coastal_fusion.config import ScenarioConfig, SensorConfig
from coastal_fusion.i18n import tr
from coastal_fusion.recording import RecordingStore


def test_campaign_file_selects_variants_and_compares_saved_series(tmp_path, qtbot):
    path = tmp_path / "campaign.sqlite"
    config = ScenarioConfig(duration=4, sensors=[SensorConfig(period=.5, offset=.1)])
    config.vessels[0].birth_time = 1.0
    config.tracking.confirmation_hits = 1
    capture = capture_campaign(config, path, rate=0)
    assert capture["reference_samples"] == 5
    variants = campaign_variants(.52)
    pane = AnalysisPane({})
    qtbot.addWidget(pane)
    pane.show()
    result = process_variant(path, variants[0])
    assert result["status"] == "completed", result
    pane.open_recording(path)
    assert pane.variant_controls.isHidden() and pane.reader.variant == variants[0].id
    pane.close_recording()
    for variant in variants[1:]:
        result = process_variant(path, variant)
        assert result["status"] == "completed", result
    digest = hashlib.sha256(path.read_bytes()).digest()
    pane.open_recording(path)
    assert pane.variant_controls.isVisible()
    assert pane._comparison_dialog is None
    assert pane.variant_selector.count() == 6
    assert {pane.variant_selector.itemData(index) for index in range(6)} == {variant.id for variant in variants}
    assert pane.reader.variant == variants[0].id
    pane.truth_check.setChecked(True)
    assert tr("Recorded reference: {count} positions", count=0) in pane.label.text()
    pane.set_frame(3)
    timestamp = pane.frame(pane.index).time
    reference = pane.frame(pane.index).truth
    pane.compare_variants_button.click()
    dialog = pane._comparison_dialog
    assert dialog.isVisible() and not dialog.isModal()
    qtbot.waitUntil(lambda: pane._comparison_loaded)
    for variant in variants:
        pane.variant_selector.setCurrentIndex(pane.variant_selector.findData(variant.id))
        assert pane.truth_check.isChecked()
        assert pane.reader.variant == variant.id
        assert pane.frame(pane.index).time == timestamp
        assert pane.frame(pane.index).truth == reference
        assert pane.map.snapshot == pane.frame(pane.index)
        qtbot.waitUntil(lambda: pane._history_ready)
    immediate_index = pane.variant_selector.findData("immediate")
    assert pane.variant_selector.itemText(immediate_index) == tr("Immediate")
    pane.track_filter.setText("TR001")
    pane.variant_selector.setCurrentIndex(pane.variant_selector.findData(variants[0].id))
    assert pane.track_filter.text() == ""
    comparison = pane.variant_comparison
    assert set(comparison.curves) == {variant.id for variant in variants}
    for curve in comparison.curves.values():
        x, y = curve.getData()
        assert list(x) == [0, 1, 2, 3, 4]
        assert y[0] == 0
    comparison.metric.setCurrentIndex(4)
    for curve in comparison.curves.values():
        _, y = curve.getData()
        assert math.isnan(y[0])
    comparison.metric.setCurrentIndex(8)
    for curve in comparison.curves.values():
        _, y = curve.getData()
        assert y[0] == 0
    dialog.close()
    assert not dialog.isVisible()
    pane.set_frame(4)
    pane.compare_variants_button.click()
    assert pane._comparison_dialog is dialog and dialog.isVisible()
    assert comparison.table.rowCount() == 6 and comparison.cursor.value() == 4.
    pane.close_recording()
    assert not dialog.isVisible()
    assert hashlib.sha256(path.read_bytes()).digest() == digest

    individual = tmp_path / "individual.sqlite"
    RecordingStore(individual, config.to_dict(), "test").close()
    pane.open_recording(individual)
    assert pane.reader.variant is None
    assert pane.variant_controls.isHidden()
    pane.open_variant_comparison()
    assert not dialog.isVisible()
    pane.close_recording()
    pane.dock_workspace.shutdown()


def test_variant_comparison_distinguishes_empty_missing_and_unreferenced(qtbot):
    pane = VariantComparison()
    qtbot.addWidget(pane)
    variants = [dict(id=variant.id, policy=variant.policy, cycle_period=variant.cycle_period,
                     group_wait=variant.group_wait, status="completed")
                for variant in campaign_variants(.25, (1, 2))]
    pane.configure(variants, order=2)
    immediate = next(variant for variant in variants if variant["policy"] == "immediate")
    pane.set_series([
        (variants[0]["id"], 0, 0, 0, 0, 0, {}, {"publication": True, "reference": True, "confirmed_tracks": 0}),
        (variants[1]["id"], 0, None, None, None, None, {}, {"publication": False, "reference": True, "confirmed_tracks": None}),
        (variants[2]["id"], 0, None, None, None, None, {}, {"publication": True, "reference": False, "confirmed_tracks": 0}),
        (immediate["id"], 0, 0, 0, 0, 0, {}, {"publication": True, "reference": True, "confirmed_tracks": 0}),
    ])
    pane.set_time(0)
    assert pane.table.item(0, 1).text() == tr("Zero confirmed tracks")
    assert pane.table.item(0, 2).text() == tr("Reference available")
    assert pane.table.item(1, 1).text() == tr("Publication missing")
    assert pane.table.item(1, 3).text() == "—"
    assert pane.table.item(2, 2).text() == tr("No reference")
