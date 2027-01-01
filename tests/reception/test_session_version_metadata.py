"""Presentation reads reuse detached session provenance, without package I/O."""
from copy import deepcopy

from coastal_fusion import reception
from coastal_fusion.recording import RecordingReader
from coastal_fusion.reception import ReceptionService
from coastal_fusion.session_protocol import SessionClient


def test_view_versions_are_cached_detached_and_match_each_recorded_session(tmp_path, monkeypatch):
    receiver = ReceptionService(recording_path=tmp_path / "sessions")
    receiver.activate(port=0)
    real_versions = reception._versions
    session_ids = []

    def forbidden_metadata_lookup():
        raise AssertionError("A presentation read must not rediscover package metadata.")

    try:
        for new_session in (False, True):
            if new_session:
                monkeypatch.setattr(reception, "_versions", real_versions)
                receiver.create_session()
                receiver.activate(port=0)
                with SessionClient(receiver.control_endpoint) as controller:
                    controller.begin({"fusion_period": 1})
                    controller.begin_step(0)
                    controller.commit_step(0)
            session_ids.append(receiver.session_id)
            with RecordingReader(receiver.recording_path) as reader:
                recorded = reader.metadata["versions"]
            expected = deepcopy(recorded)
            monkeypatch.setattr(reception, "_versions", forbidden_metadata_lookup)
            first = receiver.view_result(snapshot_limit=2, report_limit=3)
            second = receiver.view_result(snapshot_limit=0, report_limit=0)
            assert first.versions == second.versions == expected
            assert first.versions is not second.versions
            first.versions["schema"] = "local display edit"
            first.versions["display-only"] = "not session metadata"
            assert receiver.view_result().versions == expected
            with RecordingReader(receiver.recording_path) as reader:
                assert reader.metadata["versions"] == expected
        assert session_ids[0] != session_ids[1]
    finally:
        receiver.stop()
