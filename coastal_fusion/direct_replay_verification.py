"""Exercise the candidate's actual Windows Console and compare its recordings."""

from collections.abc import Callable
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from time import monotonic
from unittest.mock import patch

from PySide6 import QtCore, QtTest, QtWidgets

from . import __version__, desktop_controls, i18n
from .causal_replay import compare_capture
from .config import ScenarioConfig, SensorConfig
from .product_window import ProductWindow


def _wait_for(predicate: Callable[[], bool], description: str, timeout: float = 20.0) -> None:
    deadline = monotonic() + timeout
    while not predicate():
        if monotonic() >= deadline:
            raise TimeoutError(description)
        QtTest.QTest.qWait(20)


def verify_direct_replay(output: Path) -> dict:
    """Record each policy through the GUI in each clock mode and replay it."""
    output.mkdir(parents=True, exist_ok=False)
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    app.setStyle('Fusion')
    cases = []
    with TemporaryDirectory(prefix='captures-', dir=output) as temporary:
        folder = Path(temporary)

        def private_settings():
            return QtCore.QSettings(str(folder/'preferences.ini'), QtCore.QSettings.Format.IniFormat)

        with patch.object(i18n, 'settings', private_settings), patch.object(desktop_controls, 'settings', private_settings):
            for test_mode in (False, True):
                for policy in ('available', 'reference', 'immediate'):
                    case = f'{"simulated" if test_mode else "realtime"}-{policy}'
                    window = ProductWindow(recording_directory=folder/case, reception_port=0, causal_input=True)
                    try:
                        window.show()
                        scenario = ScenarioConfig(name=f'Replay verification {case}', duration=4.0,
                            sensors=[SensorConfig(kind='radar', name='Verification radar', period=0.25, offset=0.1)])
                        scenario.tracking.timeout = 1.0
                        window.editor.set_configuration(scenario)
                        window.spaces.setCurrentIndex(0)
                        window.console_processing.setCurrentIndex(window.console_processing.findData(policy))
                        window.console_cycle.setValue(0.5)
                        window.console_test_mode.setChecked(test_mode)
                        if test_mode:
                            window.sim_rate.setCurrentIndex(window.sim_rate.findData(2.0))
                        window.activate_reception()
                        window.start_simulator()
                        _wait_for(lambda: window.console_map.snapshot is not None and
                                  any(track.confirmed for track in window.console_map.snapshot.tracks),
                                  f'{case}: the surveillance map never displayed a confirmed track.')
                        shown_at = window.console_map.snapshot.time
                        clock = window.receiver.statistics()['effective_clock_mode']
                        _wait_for(lambda: not window.simulator.running, f'{case}: the simulator did not finish.')
                        if test_mode:
                            _wait_for(lambda: window.receiver.recording_path is None,
                                      f'{case}: the simulated maintenance tail did not finish.')
                        else:
                            _wait_for(lambda: not window.receiver.latest_snapshot.tracks,
                                      f'{case}: the realtime maintenance tail did not expire the track.')
                        simulator_error = window.simulator.error or window.simulator.connection_error
                        if simulator_error or window.receiver.statistics()['error']:
                            raise RuntimeError(f'{case}: {simulator_error or window.receiver.statistics()["error"]}')
                        capture = window.receiver.last_recording_path
                        window.stop_reception()
                    finally:
                        window.close()
                        app.processEvents()
                    if capture is None:
                        raise RuntimeError(f'{case}: there is no closed recording.')
                    if clock != ('simulated' if test_mode else 'realtime'):
                        raise AssertionError(f'{case}: unexpected effective clock {clock}.')
                    try:
                        replay = compare_capture(capture, scratch_directory=folder)
                    except (ValueError, RuntimeError) as error:
                        raise RuntimeError(f'{case}: {error}') from error
                    replay.pop('original', None)
                    replay.pop('replayed', None)
                    cases.append({'policy': policy, 'clock': clock, 'displayed_confirmed_at': shown_at,
                                  'replay': replay})
    evidence = {'version': __version__, 'frozen': getattr(sys, 'frozen', False), 'cases': cases,
                'passed': len(cases) == 6 and all(case['replay']['identical'] for case in cases)}
    (output/'direct-replay-verification.json').write_text(json.dumps(evidence, indent=2)+'\n', encoding='utf-8')
    return evidence
