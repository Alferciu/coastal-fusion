"""Bearing-only explanation never invents a SAPIENT range or changes the data."""
import math

from PySide6 import QtWidgets

from coastal_fusion.domain import Snapshot, MetricPoint
from coastal_fusion.i18n import tr
from coastal_fusion.sapient_measurement import original_sapient_measurement
from tests.recording_factory import write_current_recording
from tests.desktop.test_product_workflow import window
from tests.desktop.test_original_measurement_inspector import message_record


def test_eoir_inspector_preserves_zero_azimuth_and_explains_absent_range(window):
    report, message = message_record('eoir', (math.pi/2,), classification='Small boat', classification_confidence=.9)
    before = (message.SerializeToString(), report.values, report.message_text)
    window._present_inspector_report(window._report_entry(report, {}, 10.), ('report', report.report_id))
    detail = window.properties.report_detail
    fields = detail.original_fields.fields
    assert fields['azimuth'][1].text() == '0.0 deg'
    assert 'range' not in fields
    assert detail.findChild(QtWidgets.QPlainTextEdit) is None
    detail.raw_button.click()
    assert detail.raw_dialog.findChild(QtWidgets.QPlainTextEdit).toPlainText() == report.message_text
    detail.raw_dialog.close()
    assert (message.SerializeToString(), report.values, report.message_text) == before
    assert original_sapient_measurement(report)['components'] == (('azimuth', 0., 'deg'),)


def test_received_eoir_internal_bearing_has_its_actual_unit_and_reference(window, tmp_path):
    report, message = message_record('eoir', (.37,), classification='Small boat')
    frame = Snapshot(8.7, (), (), MetricPoint(8.7, None, None, None, None, None, 0, 0), 8.7)
    path = write_current_recording(tmp_path/'eoir-inspector.sqlite', window.editor.configuration, [frame], [report])
    before = report.values
    window.analysis.open_recording(path)
    window.spaces.setCurrentIndex(2)
    window._inspect_from_space(2, window._select_report, report.report_id)
    detail = window.properties.report_detail
    field, bearing = detail.converted_fields.fields['decoded_bearing']
    assert field.text() == tr('Bearing from east') and bearing.text() == '0.37 rad'
    assert detail.raw_message == report.message_text
    assert not message.detection_report.range_bearing.HasField('range')
    assert report.values == before
