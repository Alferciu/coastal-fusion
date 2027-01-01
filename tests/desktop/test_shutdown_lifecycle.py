"""Every close state exits its own current Qt/TCP process without forced cleanup."""
from tests.paths import PROJECT_ROOT
import json
import os
from pathlib import Path
import subprocess
import sys
import pytest


CHECK_CLOSE = r'''
import faulthandler, json, os, sys, threading, time, traceback
from pathlib import Path
state, folder = sys.argv[1], Path(sys.argv[2])
folder.mkdir(parents=True)
window = None
errors = []
summary = {'requested_state': state, 'before': {}, 'errors': errors}
native = (folder/'native-faults.txt').open('w', encoding='utf-8')
faulthandler.enable(file=native)
faulthandler.dump_traceback_later(18, repeat=True, file=native)


def progress(stage, **facts):
    with (folder/'progress.jsonl').open('a', encoding='utf-8') as stream:
        stream.write(json.dumps({'stage': stage, 'monotonic': time.monotonic(), **facts})+'\n')


def capture_exception(kind, value, trace):
    errors.append(''.join(traceback.format_exception(kind, value, trace)))
    progress('unhandled_exception', error=errors[-1])


sys.excepthook = capture_exception
threading.excepthook = lambda event: capture_exception(event.exc_type, event.exc_value, event.exc_traceback)
try:
    progress('importing_current_application')
    from PySide6 import QtCore, QtTest, QtWidgets
    from coastal_fusion import desktop_controls, i18n
    from coastal_fusion.config import ScenarioConfig
    from coastal_fusion.product_window import ProductWindow
    from coastal_fusion.resource_diagnostics import owned_tcp
    app = QtWidgets.QApplication([])
    private = lambda: QtCore.QSettings(str(folder/'preferences.ini'), QtCore.QSettings.Format.IniFormat)
    i18n.settings = desktop_controls.settings = private
    window = ProductWindow(recording_directory=folder/'recordings', reception_port=0)
    progress('window_created')
    config = ScenarioConfig(duration=30 if state in {'active','paused'} else .4,
                            fusion_period=.1, truth_step=.1, interactive=True)
    config.tracking.timeout = .5
    for source in config.sensors:
        source.period = .1
    window.editor.set_configuration(config)
    window._editor_changed(config)
    window.test_mode.setChecked(True)
    window.activate_reception()
    # Native diagnostics retain complete socket endpoint tuples in this set;
    # the service's (host, port) destination pairs are a different representation.
    known_socket_endpoints = set()
    window.show()
    window.start_simulator()
    progress('services_started')
    deadline = time.monotonic()+12
    while (window.simulator.current_time < .15 if state in {'active','paused'} else window.simulator.running):
        QtTest.QTest.qWait(20)
        if errors:
            raise RuntimeError(errors[-1])
        if time.monotonic()>deadline:
            raise TimeoutError('Preparing close state')
    if state == 'paused':
        window.pause_simulator()
    if state == 'replay':
        window.spaces.setCurrentIndex(2)
        window.analysis.open_recording(window.receiver.last_recording_path)
        window.analysis.set_frame(0)
        window.analysis.toggle_play()
    window.refresh()
    summary['before'] = {'running': window.simulator.running, 'paused': window.simulator.paused,
        'state': window.simulator.state, 'playback': window.analysis.timer.isActive(),
        'sockets': len(owned_tcp({os.getpid()}, known_socket_endpoints)['owned_sockets'])}
    progress('close_state_prepared', before=summary['before'])
except BaseException:
    errors.append(traceback.format_exc())
    progress('preparation_failed', error=errors[-1])
finally:
    if window is not None:
        try:
            started = time.perf_counter()
            progress('closing_window')
            window.close()
            QtTest.QTest.qWait(100)
            summary['close_seconds'] = time.perf_counter()-started
            progress('window_close_returned')
            summary.update(
                visible=window.isVisible(),
                threads=[t.name for t in threading.enumerate() if t.is_alive() and
                    (t.name.startswith(('coastal-simulator','reception-')) or 'process_request_thread' in t.name)],
                sockets=owned_tcp({os.getpid()}, locals().get('known_socket_endpoints', set()))['owned_sockets'],
                timers=[t.objectName() for t in window.findChildren(QtCore.QTimer) if t.isActive()],
                readers_closed=window.analysis.reader is None and window._recording_reader is None,
                receiver_inactive=not window.receiver.is_active,
                simulator_inactive=window.simulator is None or not window.simulator.running)
        except BaseException:
            errors.append(traceback.format_exc())
            progress('close_failed', error=errors[-1])
    summary['errors'] = errors
    (folder/'shutdown.json').write_text(json.dumps(summary, indent=2), encoding='utf-8')
    progress('summary_written', error_count=len(errors))
    faulthandler.cancel_dump_traceback_later()
    faulthandler.disable()
    native.close()
if errors:
    raise SystemExit(2)
'''


@pytest.mark.parametrize('state', ['active', 'paused', 'completed', 'replay'])
def test_shutdown_closes_current_services_without_forcing_cleanup(tmp_path, state):
    folder = tmp_path/state
    environment = {**os.environ, 'QT_QPA_PLATFORM': 'offscreen'}
    output = tmp_path/(state+'-process.log')
    # A Windows venv launcher can own another Python process. File-backed output
    # cannot trap communicate() waiting on a pipe held by that descendant.
    with output.open('w', encoding='utf-8') as stream:
        process = subprocess.Popen([sys.executable, '-u', '-c', CHECK_CLOSE, state, str(folder)],
            cwd=PROJECT_ROOT, env=environment, stdout=stream, stderr=stream, text=True)
        try:
            process.wait(timeout=40)
        except subprocess.TimeoutExpired:
            # This is an explicit test failure, never successful shutdown proof.
            # Only this test's still-running owned child tree may be terminated.
            cleanup = subprocess.run(['taskkill', '/PID', str(process.pid), '/T', '/F'],
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=10)
            (tmp_path/(state+'-forced-cleanup.txt')).write_text(cleanup.stdout, encoding='utf-8')
            process.wait(timeout=10)
            pytest.fail('Owned close subprocess timed out; emergency cleanup was required. '
                        f'Diagnostics: {folder}; log: {output}')
    assert process.returncode == 0, output.read_text(encoding='utf-8')+'\n'+str(folder)
    summary = json.loads((folder/'shutdown.json').read_text(encoding='utf-8'))
    assert summary['errors'] == [], summary['errors']
    before = summary['before']
    if state == 'active':
        assert before['running'] and not before['paused'] and before['sockets'] > 0
    elif state == 'paused':
        assert before['running'] and before['paused'] and before['sockets'] > 0
    elif state == 'completed':
        assert before['state'] == 'completed' and not before['running']
    else:
        assert before['playback']
    assert not summary['visible']
    assert summary['threads'] == summary['sockets'] == summary['timers'] == []
    assert summary['readers_closed'] and summary['receiver_inactive'] and summary['simulator_inactive']
