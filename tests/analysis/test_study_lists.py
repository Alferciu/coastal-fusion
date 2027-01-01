"""Population and drawing controls share a view, never a selection."""
from PySide6 import QtCore, QtTest, QtWidgets
import pytest

from coastal_fusion.analysis_contracts import Entity, Scope
from coastal_fusion.study_lists import StudyLegend, StudySelector
from coastal_fusion.study_models import Choice, CurveStyle, Series

Qt = QtCore.Qt
Role = Qt.ItemDataRole


@pytest.fixture
def selector(qtbot):
    widget = StudySelector()
    qtbot.addWidget(widget)
    widget.resize(330, 400)
    widget.show()
    return widget


@pytest.fixture
def legend(qtbot):
    widget = StudyLegend()
    qtbot.addWidget(widget)
    widget.resize(300, 450)
    widget.show()
    return widget


def _choices(n=6):
    return tuple(
        Choice(Entity(Scope("test", condition="base", seed=6200, variant=str(i % 2),
                            execution=f"E{i:06d}"), "track", "TR001"),
               "TR001", f"Águila {i}", "Radar" if i % 2 else "AIS")
        for i in range(n)
    )


def _click(qtbot, widget, row, x=None, modifiers=Qt.KeyboardModifier.NoModifier):
    index = widget.model.index(row)
    widget.view.scrollTo(index)
    rect = widget.view.visualRect(index)
    point = rect.center()
    if x is not None:
        point.setX(rect.left() + x if x >= 0 else rect.right() + x)
    qtbot.mouseClick(widget.view.viewport(), Qt.MouseButton.LeftButton, modifiers, pos=point)


def test_population_qualified_keys_and_bulk_actions(selector):
    items = _choices()
    ids = [item.key for item in items]
    changed = QtTest.QSignalSpy(selector.selectionChanged)
    selector.set_items(items, frozenset({ids[0]}))
    assert selector.selected == {ids[0]}
    assert selector.model.index(0).data() != selector.model.index(1).data()
    selector.group.setCurrentText("Radar")
    selector.search.setText("aguila tr001")
    assert selector.model.rowCount() == 3
    assert selector.model.index(0).data(Role.UserRole) == ids[1]
    assert changed.count() == 0
    selector.mark_results.click()
    assert selector.selected == {ids[0], ids[1], ids[3], ids[5]}
    assert changed.count() == 1
    selector.search.setText("E000003")
    assert selector.model.rowCount() == 1
    assert selector.model.index(0).data(Role.CheckStateRole) == Qt.CheckState.Checked
    selector.clear_results.click()
    assert selector.selected == {ids[0], ids[1], ids[5]}
    assert changed.count() == 2
    selector.search.setText("does not exist")
    assert selector.model.rowCount() == 0
    selector.all_button.click()
    assert selector.selected == frozenset(ids)
    selector.none_button.click()
    assert not selector.selected
    selector.reset_filters()
    assert selector.model.rowCount() == 6 and changed.count() == 4
    selector.set_items((), frozenset(ids))
    assert selector.selected == frozenset()
    assert not selector.all_button.isEnabled() and not selector.none_button.isEnabled()
    assert changed.count() == 4


def test_space_shift_and_model_edits_are_atomic(qtbot, selector):
    items = _choices()
    selector.set_items(items, frozenset())
    changed = QtTest.QSignalSpy(selector.selectionChanged)
    _click(qtbot, selector, 1)
    _click(qtbot, selector, 4, modifiers=Qt.KeyboardModifier.ShiftModifier)
    assert selector.selected == {item.key for item in items[1:5]}
    assert changed.count() == 2
    selector.only.setChecked(True)
    assert selector.model.rowCount() == 4
    selector.view.setCurrentIndex(selector.model.index(1))
    qtbot.keyClick(selector.view, Qt.Key.Key_Space)
    assert selector.model.rowCount() == 3 and items[2].key not in selector.selected
    assert selector.model.setData(selector.model.index(1), Qt.CheckState.Unchecked.value, Role.CheckStateRole)
    assert selector.model.rowCount() == 2 and items[3].key not in selector.selected
    assert changed.count() == 4
    selector.set_language("en_GB")
    assert selector.only.isChecked() and "2 of 6" in selector.counts.text()
    selector.clear_results.click()
    assert not selector.selected and changed.count() == 5


def test_virtualization_and_unseen_checked_keys(qtbot, selector):
    items = _choices(12_001)
    selector.set_items(items)
    selector.view.scrollToBottom()
    QtWidgets.QApplication.processEvents()
    assert selector.view.uniformItemSizes() and selector.model.rowCount() == len(items)
    assert selector.view.verticalScrollBar().maximum() > 0
    assert not selector.view.findChildren(QtWidgets.QCheckBox)
    assert selector.view.indexWidget(selector.model.index(len(items) - 1)) is None
    _click(qtbot, selector, len(items) - 1)
    selector.search.setText("E000000")
    assert len(selector.selected) == 12_000 and items[-1].key not in selector.selected
    assert selector.model.rowCount() == 1
    selector.clear_results.click()
    assert len(selector.selected) == 11_999 and items[0].key not in selector.selected
    selector.set_items(items[:2], selector.selected)
    assert selector.selected == {items[1].key}
    assert selector.search.text() == "E000000"


def test_visibility_emphasis_edit_and_hover_are_independent(qtbot, legend):
    series = tuple(Series(str(i), f"TR{i:03}", "s", (1.,), (0.,), group=str(i % 2)) for i in range(12))
    changed = QtTest.QSignalSpy(legend.visualChanged)
    edited = QtTest.QSignalSpy(legend.editRequested)
    hovered = QtTest.QSignalSpy(legend.hovered)
    legend.set_items(series, {"1": CurveStyle(color="#ff1234")})
    legend.set_visual(frozenset({"3"}), frozenset({"1"}))
    legend.set_hovered("2")
    legend.set_cursor(1.)
    assert not changed.count() and not hovered.count()
    _click(qtbot, legend, 1, 13)
    assert changed.at(0) == [frozenset({"3", "1"}), frozenset({"1"})]
    _click(qtbot, legend, 0)
    assert changed.at(1) == [frozenset({"3", "1"}), frozenset({"1", "0"})]
    _click(qtbot, legend, 0, -10)
    assert edited.at(0) == ["0"] and changed.count() == 2
    qtbot.keyClick(legend.view, Qt.Key.Key_F2)
    qtbot.keyClick(legend.view, Qt.Key.Key_Return)
    assert edited.at(1) == ["0"] and changed.at(2)[1] == {"1"}
    legend.only.setChecked(True)
    assert legend.model.rowCount() == 1
    assert legend.model.index(0).data(Role.CheckStateRole) == Qt.CheckState.Unchecked
    legend.search.setText("TR001")
    legend.set_language("en")
    assert legend.only.text() == "Highlights only"
    legend.clear_highlight.click()
    assert legend.hidden == {"3", "1"} and not legend.highlighted
    assert legend.model.rowCount() == 0
    legend.reset.click()
    assert changed.at(4) == [frozenset(), frozenset()] and changed.count() == 5
    assert legend.model.rowCount() == 12
    assert legend.overrides == {"1": CurveStyle(color="#ff1234")}
    qtbot.mouseMove(legend.view.viewport(), legend.view.visualRect(legend.model.index(0)).center())
    assert hovered.at(hovered.count() - 1) == ["0"]
    QtWidgets.QApplication.sendEvent(legend.view.viewport(), QtCore.QEvent(QtCore.QEvent.Type.Leave))
    assert hovered.at(hovered.count() - 1) == [""]


def test_exact_cursor_missing_sample_and_gap_are_distinct(legend):
    data = Series("a", "TR002", "s", (1., 1., 2.), (3., 0., None), details=("old", "new", "gap"))
    band = Series("b", "P10–P90", "s", (1., 2.), (), kind="band", low=(1.5, None), high=(2.5, 3.))
    event = Series("expiry", "Expiry", "", (), (), "event")
    legend.set_items((data, band, event), {})
    legend.set_cursor(1.)
    assert "0,0 s\nnew" in legend.model.index(0).data(Role.ToolTipRole)
    assert "1,5 – 2,5 s" in legend.model.index(1).data(Role.ToolTipRole)
    assert "Sin muestra" not in legend.model.index(2).data(Role.ToolTipRole)
    legend.set_cursor(1.000000000001)
    assert "Sin muestra" in legend.model.index(0).data(Role.ToolTipRole)
    legend.set_language("en_GB")
    legend.set_cursor(2.)
    assert "Missing value" in legend.model.index(0).data(Role.ToolTipRole)
    assert "Missing value" in legend.model.index(1).data(Role.ToolTipRole)
    legend.set_cursor(None)
    assert "Missing value" not in legend.model.index(0).data(Role.ToolTipRole)


def test_units_in_the_side_legend_match_the_chart_even_at_extremes(legend):
    data = Series("a", "TR002", "s", (1., 2.), (1.5, 1e308))
    legend.set_items((data,), {})
    legend.age_unit = "ms"
    legend.set_cursor(1.)
    assert legend._detail(data) == "1500,0 ms"
    legend.set_cursor(2.)
    assert "inf" not in legend._detail(data)
    assert data.y == (1.5, 1e308)


def test_interval_summary_is_constant_without_interpolating_observations(legend):
    guide = Series("guide", "Media del intervalo", "m", (1., 3.), (2., 2.), "mean", interval=True)
    samples = Series("raw", "GOSPA", "m", (1., 3.), (2., 2.))
    legend.set_items((guide, samples), {})
    legend.set_cursor(2.)
    assert "2,0 m" in legend.model.index(0).data(Role.ToolTipRole)
    assert "Sin muestra" in legend.model.index(1).data(Role.ToolTipRole)
    legend.set_cursor(3.1)
    assert "Sin muestra" in legend.model.index(0).data(Role.ToolTipRole)
