"""Presentation tests with controlled samples. No simulation or playback."""
from dataclasses import replace
import math

import pytest

from coastal_fusion.study_format import clock_time, format_time, format_value
from coastal_fusion.study_models import PanelData, PlotStyle, Population, Scope, Series, StudySpec
from coastal_fusion.study_summary import detailed_readings, measurement, sample_at
from coastal_fusion.study_window import StudyWindow


@pytest.mark.parametrize("value,unit,es,en", [
    (148.9328603559361, "m", "148,93 m", "148.93 m"),
    (5000., "m²", "5.000,00 m²", "5,000.00 m²"),
    (82.5, "s", "82,50 s", "82.50 s"),
    (.9825, "fraction", "98,25 %", "98.25 %"),
    (5., "count", "5", "5"),
    (-0., "m", "0,00 m", "0.00 m"),
    (.0000001, "m", "<0,01 m", "<0.01 m"),
    (-.0000001, "m", ">−0,01 m", ">−0.01 m"),
    (None, "s", "—", "—"),
    (math.nan, "fraction", "—", "—"),
])
def test_local_readings(value, unit, es, en):
    assert format_value(value, unit, "es_ES") == es
    assert format_value(value, unit, "en_GB") == en


def test_times_and_precise_values():
    assert format_time(911.) == "911 s" and clock_time(911.) == "15:11"
    assert format_time(256.966994) == "256,966994 s"
    assert clock_time(257.486994, "en") == "04:17.486994"
    assert format_time(1e-6) != format_time(0.)
    assert format_value(1e308, "s", age_unit="ms") == "1,00E+311 ms"
    assert format_value(1e-320, "s", age_unit="h") == "<0,01 h"
    assert format_value(.01, "fraction", decimals=0) == "1 %"
    assert format_value(0., "count") == "0"
    assert format_value(.5, "count") == "0,50"
    v = math.nextafter(0.1, 1)
    s = Series("r", "p", "fraction", (0.,), (v,))
    assert measurement(s, 0, PlotStyle(), "en", raw=True) == f"{v} fraction"
    assert measurement(s, 0, PlotStyle(decimals=3), "es") == "10,000 %"
    assert s.y == (v,)


@pytest.fixture
def study(qtbot):
    win = StudyWindow(language="es")
    scope = Scope("test", seed=17, variant="cycles-2")
    win.scopes = (scope,)
    win.resize(1640, 980)
    win.show()
    try:
        g = win.add(StudySpec("gospa", frozenset([scope]), mode="individual"), compute=False)
        g.install(g.spec, PanelData(series=(Series("g", "GOSPA", "m", (42.,), (148.9328603559361,)),)))
        q = StudySpec("aoi", frozenset([scope]), statistics=("mean",))
        a = win.add(q, compute=False)
        pop = Population(scope, "track", "position", True, selected=5, present=3, eligible=2, contributors=1,
                         missing=1, excluded=1, absent=2, absent_ids=("A", "B"), excluded_ids=("C",),
                         missing_ids=("D",), contributor_ids=("E",))
        data = PanelData(series=(Series("e", "E", "s", (42.,), (82.5,)),
                                 Series("avg", "Media", "s", (42.,), (82.5,), "mean", details=("n=1/2",))),
                         population_times=(42.,), populations=((pop,),))
        a.install(a.spec, data)
        win._legend(a)
        win.pin(42.)
        yield win
    finally:
        win.close()


def test_denominator_scope_linkage_and_visibility_are_separate(study):
    g, a = study.panels
    bar = study.summary
    assert "1 de 5" in bar.support.value and "D sin atributo" in bar.support.value
    assert "n=1/2" in bar.readings.value and "148,93 m" in bar.readings.value
    assert "Presentes 3" in bar.counts.value and "Elegibles 2" in bar.counts.value
    assert "Sin atributo 1" in bar.counts.value and "Excluidos 1" in bar.counts.value
    data = a.data
    study.legend.focus.click()
    assert a.suppressed() == {"e"} and not a.spec.hidden and "n=1/2" in bar.readings.value
    study.toggle(a, "e")
    assert a.suppressed() == set() and "E  82,50 s" in bar.readings.value
    study.legend.reset.click()
    assert not a.spec.context_only and a.data is data
    bar.options[0].setChecked(False)
    assert "GOSPA" not in bar.readings.value
    bar.options[0].setChecked(True)
    study.activate(g)
    assert "AoI media" in bar.readings.value and bar.support.value.startswith("AoI · Posición")
    assert "1 de 5" in bar.support.value
    study.duplicate(a)
    study.activate(g)
    assert "AoI" not in bar.readings.value and not bar.support.value
    study.remove(study.panels[-1])
    study.link(g, False)
    study.activate(a)
    assert "GOSPA" not in bar.readings.value
    g.spec = replace(g.spec, query=replace(g.spec.query, scopes=frozenset([Scope("other")])))
    study.link(g, True)
    study.activate(a)
    assert "GOSPA" not in bar.readings.value
    study.inspect(a, 42.000001)
    assert "Sin muestra" in bar.readings.value and not bar.support.value
    study.inspect(a, None)
    assert "n=1/2" in bar.readings.value
    assert "E aporta" in "\n".join(detailed_readings(a, 42.))
    assert "148,9328603559361" in "\n".join(detailed_readings(g, 42.))


def test_summary_uses_exact_samples_and_keeps_settings_on_language_change(study, qtbot):
    guide = Series("guide", "Media", "s", (2., 4.), (3., 3.), "mean", interval=True)
    assert sample_at(guide, 3.) == 0
    assert sample_at(guide, 4.1) is None
    raw = replace(guide, interval=False, x=(2., 2., 4.), y=(1., 2., 4.))
    assert sample_at(raw, 3.) is None and sample_at(raw, 2.) == 1
    for size in [(880, 480), (1640, 980)]:
        study.resize(*size)
        qtbot.waitUntil(lambda: study.summary.isVisible() and study.summary.readings.width() > 0)
        bar = study.summary
        assert not bar.instant.geometry().intersects(bar.readings.geometry())
    bar.options[-1].setChecked(False)
    assert "A ausente" not in bar.support.value
    bar.fold.click()
    assert bar.support.isHidden() and bar.counts.isHidden()
    study.retranslate("en_GB")
    bar = study.summary
    assert bar.fold.isChecked() and not bar.options[-1].isChecked()
    assert "82.50 s" in bar.readings.value and "1 of 5" in bar.support.value
    bar.fold.click()
    assert not bar.support.isHidden()


def test_no_fictitious_publication_or_pooled_count(study):
    panel = study.current
    scope = study.scopes[0]
    gap = Population(scope, "track", explicit=True, selected=2, reason="missing_publication")
    incomplete = replace(panel.data.series[1], y=(None,), details=("n=—",))
    study.link(study.panels[0], False)
    study.activate(panel)
    panel.install(panel.spec, PanelData((incomplete,), population_times=(42.,), populations=((gap,),)))
    study.pin(42.)
    assert "PUBLICACIÓN" not in study.summary.instant.value
    assert "Selección 2" in study.summary.support.value
    assert not study.summary.counts.value
    other = replace(gap, scope=Scope("other"))
    panel.install(panel.spec, replace(panel.data, populations=((gap, other),)))
    study.pin(42.)
    assert "2 poblaciones" in study.summary.support.value
    assert not study.summary.counts.value
