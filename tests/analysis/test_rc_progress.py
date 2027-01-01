"""Apply must never add a progress row to an existing plot."""
from threading import Event

import pytest
from PySide6 import QtCore as C, QtWidgets as W

from coastal_fusion import rc_campaign
from tests.analysis.test_rc_campaign import workspace, settled
from tests.analysis.test_rc_study import page
from tests.analysis.test_study_interactions import _idle


@pytest.fixture
def hold(monkeypatch):
    """Keep the worker at a known checkpoint while Qt delivers progress."""
    release = Event()

    def install(owner, name):
        compute = getattr(owner, name)

        def delayed(control, *args, **kwargs):
            if not kwargs.get("catalogue"):
                control.checkpoint(231, 924, "rows")
                if not release.wait(10):
                    raise TimeoutError("Test did not release its query")
                control.checkpoint()
            return compute(control, *args, **kwargs)

        monkeypatch.setattr(owner, name, delayed)

    yield install, release
    release.set()


def geometry(page):
    page.grab()

    def shape(w):
        return w.isVisible(), w.mapTo(page, C.QPoint()), w.size()

    result = []
    for p in page.panels:
        result.extend((shape(p), shape(p.header)))
        if hasattr(p, "chart"):
            result.extend((shape(p.keys), shape(p.chart), p.chart.plot_rect(), p.chart.time_range))
        else:
            result.append(shape(p.legend))
            result.extend((shape(c), c.area.getRect()) for c in p.charts)
    if hasattr(page, "keys"):
        result.append(shape(page.keys))
    return result


def assert_busy(qtbot, page, sidebar, before):
    bar = page.progress_bar
    qtbot.waitUntil(lambda: bar.isVisible() and bar.value() == 250, timeout=3000)
    assert sidebar.isAncestorOf(bar) and "231/924" in bar.format()
    assert [w for w in page.findChildren(W.QProgressBar) if w.isVisible()] == [bar]
    assert not any("231/924" in w.text() for w in page.findChildren(W.QLabel) if w.isVisible())
    assert geometry(page) == before


@pytest.mark.parametrize("index", [0, 1])
def test_recording_progress_keeps_previous_chart_and_linked_geometry(page, qtbot, hold, index):
    current = page.panels[index]
    page.activate(current)
    _idle(qtbot, page)
    page.editor.title.setText("Revisión")
    previous = current.data
    before = geometry(page)
    install, release = hold
    install(page.jobs.session, "query")
    qtbot.mouseClick(page.apply_btn, C.Qt.LeftButton)
    assert_busy(qtbot, page, page.left, before)
    assert current.data is previous and not current.message.isVisible() and not current.stop.isVisible()
    assert page.discard.isEnabled() and not page.apply_btn.isEnabled()
    # Editing or reactivating a busy panel must not reset its known progress.
    page.changed(page.editor)
    assert page.progress_bar.value() == 250 and page.progress_bar.maximum() == 1000
    if index == 0:
        job = page.jobs.pending[current]
        qtbot.mouseClick(page.discard, C.Qt.LeftButton)
        assert job.control.cancelled
    release.set()
    _idle(qtbot, page)
    assert not page.progress_bar.isVisible() and page.apply_btn.isEnabled()
    if index == 0:
        assert current.data is previous and not current.spec.title
    else:
        assert current.spec.title == "Revisión"
    assert geometry(page) == before


@pytest.mark.parametrize("cancel", [True, False])
def test_campaign_progress_stays_in_sidebar(workspace, qapp, qtbot, hold, cancel):
    page = workspace
    page.add("aoi_time")
    qtbot.mouseClick(page.apply, C.Qt.LeftButton)
    settled(page, qapp)
    assert len(page.panels) == 2
    previous, footer = page.prepared, page.status.value
    before = geometry(page)
    install, release = hold
    install(rc_campaign, "_compute")
    qtbot.mouseClick(page.apply, C.Qt.LeftButton)
    assert_busy(qtbot, page, page.sidebar, before)
    assert page.prepared is previous and page.status.value == footer
    assert page.cancel.isEnabled() and not page.apply.isEnabled()
    if cancel:
        job = page.jobs.pending[page]
        qtbot.mouseClick(page.cancel, C.Qt.LeftButton)
        assert job.control.cancelled
    release.set()
    settled(page, qapp)
    assert not page.progress_bar.isVisible() and page.apply.isEnabled()
    assert (page.prepared is previous) == cancel
    assert geometry(page) == before


@pytest.mark.parametrize("family", ["events", "sensitivity", "contributors"])
def test_failed_apply_does_not_insert_error_or_progress_row(page, qtbot, hold, monkeypatch, family):
    page.add_metric(family)
    _idle(qtbot, page)
    qtbot.mouseClick(page.apply_btn, C.Qt.LeftButton)
    _idle(qtbot, page)
    panel = page.current
    assert panel.spec.query.metric == family
    original = panel.data
    before = geometry(page)

    def failed(control, *args, **kwargs):
        raise ValueError("Invalid input")

    install, release = hold
    monkeypatch.setattr(page.jobs.session, "query", failed)
    install(page.jobs.session, "query")
    qtbot.mouseClick(page.apply_btn, C.Qt.LeftButton)
    assert_busy(qtbot, page, page.left, before)
    release.set()
    _idle(qtbot, page)
    assert panel.data is original and page.feedback.value == panel.status != ""
    assert not panel.message.isVisible() and not page.progress_bar.isVisible()
    assert page.apply_btn.isEnabled() and geometry(page) == before
