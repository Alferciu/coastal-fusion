"""Fixed physical reception instants remain distinct from the simulation clock."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import math

import pytest

from coastal_fusion.i18n import tr
from coastal_fusion.presentation_units import reception_instant
from tests.desktop.test_product_workflow import window


def test_local_reception_has_a_fixed_clock_and_exact_calendar_detail():
    stamp = datetime(2026, 11, 15, 20, 36, 27, 123456, tzinfo=timezone.utc).timestamp()
    visible, detail = reception_instant(stamp, 240.125, local_timezone=timezone(timedelta(hours=1)))
    assert visible == '21:36:27.123'
    assert '2026-11-15T21:36:27.123456+01:00' in detail
    assert repr(stamp) in detail and '240.125' in detail


@pytest.mark.parametrize('wall', [None, math.nan, math.inf, 'invalid', True, 1e30])
def test_missing_or_invalid_physical_epoch_stays_explicitly_relative(wall):
    visible, detail = reception_instant(wall, 39.100055)
    assert visible == tr('Relative')+' 39.100 s'
    assert '39.100055' in detail and '2026' not in detail


def test_no_timestamp_is_not_a_zero_or_a_calendar_instant():
    assert reception_instant(None, None) == (tr('No data'), tr('No data'))


def test_table_values_do_not_age_but_the_tooltips_do(window):
    row = dict(source_id='test-radar', name='Radar', kind='radar', registered=True, connected=True,
        last_received_at=30., last_received_wall=1794774987.123456,
        last_detection_received_at=25., last_detection_received_wall=1794774982.123456,
        age_wall_seconds=1., observation_age_wall_seconds=6.)
    original = deepcopy(row)
    window._fill_sources_table(window.sources_table, [row])
    before = [window.sources_table.item(0, index).text() for index in (3, 4)]
    row['age_wall_seconds'], row['observation_age_wall_seconds'] = 11., 16.
    window._fill_sources_table(window.sources_table, [row])
    assert [window.sources_table.item(0, index).text() for index in (3, 4)] == before
    assert '16,0 s' in window.sources_table.item(0, 4).toolTip()
    assert 'Unix:' not in window.sources_table.item(0, 4).toolTip()
    assert row['last_detection_received_at'] == original['last_detection_received_at']
    assert row['last_detection_received_wall'] == original['last_detection_received_wall']


def test_age_alone_does_not_fabricate_a_reception_timestamp(window):
    window._fill_sources_table(window.sources_table, [dict(source_id='radar', kind='radar', observation_age_wall_seconds=7.)])
    assert window.sources_table.item(0, 4).text() == tr('No data')
    assert '7,0 s' in window.sources_table.item(0, 4).toolTip()
