"""Recording deletion stays within the project and removes only selected sessions."""
import pytest
from coastal_fusion import recording_manager
from coastal_fusion.recording import RecordingStore
from coastal_fusion.recording_manager import delete_recordings, list_recordings


def recording(tmp_path):
    path=tmp_path/'session.sqlite'
    store=RecordingStore(path,{},'test-session')
    store.set_metadata('evaluation_origin','independent_simulator_reference')
    store.close()
    return path


def test_metadata_without_evaluation_is_not_a_reference(tmp_path):
    recording(tmp_path)
    rows,errors=list_recordings(tmp_path)
    assert not errors and len(rows)==1
    assert rows[0]['bytes']>0 and not rows[0]['reference']


def test_active_session_and_other_directories_are_protected(tmp_path):
    path=recording(tmp_path)
    with pytest.raises(ValueError,match='Stop reception'):
        delete_recordings([path], tmp_path, protected=[path])
    elsewhere=tmp_path/'elsewhere'
    elsewhere.mkdir()
    with pytest.raises(ValueError,match='inside'):
        delete_recordings([path], elsewhere)
    assert path.exists()


@pytest.fixture(autouse=True)
def isolate_recording_directory(tmp_path, monkeypatch):
    monkeypatch.setattr(recording_manager, 'recordings_directory', lambda: tmp_path)


def test_deletion_removes_the_selected_session_and_sqlite_auxiliaries(tmp_path):
    path=recording(tmp_path)
    sidecars = [path.with_name(path.name + suffix) for suffix in ('-wal', '-shm', '-journal')]
    for sidecar in sidecars:
        sidecar.touch()
    unrelated = path.with_suffix('.json')
    unrelated.write_text('{}', encoding='utf-8')
    delete_recordings([path, path], tmp_path)
    assert sorted(tmp_path.iterdir()) == [unrelated]
    assert list_recordings(tmp_path) == ([], [])
