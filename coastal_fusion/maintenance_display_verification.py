"""Verify the maintenance fields rendered by the track Inspector."""

from dataclasses import replace

from . import i18n
from .analysis_controls import format_time
from .domain import TrackSnapshot
from .element_inspector import maintenance_summary
from .inspector_panel import InspectorPanel


def verify_inspector_maintenance(app):
    """Check the visible values and precise tooltips in both UI languages."""
    previous_language = i18n.language()
    panel = InspectorPanel()
    panel.show()
    deadlines = {'expected_until': 7.999996, 'lost_at': 15.999992, 'drop_at': 24.124992}
    track = TrackSnapshot(
        number='TR001', confirmed=True, status='confirmed', time=0.,
        state=(0., 0., 0., 0.), covariance=(), internal_time=0., last_kinematic_at=0.,
        distinct_hits=3, source_ids=(), position_aoi=0., maintenance=dict(deadlines),
    )
    readings = {}

    def show_at(time):
        publication = replace(track, time=time)
        panel.present_summary(('track', track.number), track.number, (i18n.tr('Updated'), ''), (),
                              technical=maintenance_summary(publication))
        panel.open_technical_details()
        app.processEvents()
        assert panel.technical_dialog.isVisible()
        fields = panel.technical_fields._paths()
        return {key: fields[('maintenance', key)] for key in ('expected_until', 'lost_at', 'next_phase')}

    try:
        for language, fraction, less_than_ms in (('es_ES', '8,125', '<0,001'), ('en_GB', '8.125', '<0.001')):
            i18n.set_language(language, persist=False)
            rows = show_at(0.)
            expected_until, lost_at, drop_at = (deadlines[key] for key in ('expected_until', 'lost_at', 'drop_at'))
            expected = i18n.tr('{phase} · {time} · {seconds} s left', phase=i18n.tr('Prediction'),
                               time=format_time(expected_until), seconds='8')
            actual = rows['next_phase'].text(1)
            assert actual == expected, f'{language}: expected {expected!r}, got {actual!r}'
            assert repr(expected_until) in rows['next_phase'].toolTip(1)
            assert rows['expected_until'].text(1).endswith(i18n.tr('· {seconds} s projected', seconds='8'))
            assert repr(lost_at - expected_until) in rows['expected_until'].toolTip(1)
            assert rows['lost_at'].text(1).endswith(i18n.tr('· {seconds} s projected', seconds=fraction))
            assert repr(drop_at - lost_at) in rows['lost_at'].toolTip(1)
            readings[language] = {
                'next_change': actual, 'next_change_tooltip': rows['next_phase'].toolTip(1),
                'prediction_duration': rows['expected_until'].text(1), 'lost_duration': rows['lost_at'].text(1),
            }

            next_change = show_at(lost_at)['next_phase'].text(1)
            assert next_change == i18n.tr('{phase} · {time} · {seconds} s left', phase=i18n.tr('DROP'),
                                          time=format_time(drop_at), seconds=fraction)
            imminent = show_at(expected_until - .0001)['next_phase'].text(1)
            assert imminent == i18n.tr('{phase} · {time} · {seconds} s left', phase=i18n.tr('Prediction'),
                                       time=format_time(expected_until), seconds=less_than_ms)
            readings[language].update(fractional_next_change=next_change, imminent_next_change=imminent)
        assert track.maintenance == deadlines
    finally:
        if panel.technical_dialog is not None:
            panel.technical_dialog.close()
        panel.close()
        i18n.set_language(previous_language, persist=False)
        app.processEvents()
    return {'passed': True, 'languages': readings}
