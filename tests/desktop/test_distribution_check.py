"""The desktop diagnostic never starts a campaign or reuses a user's data folder."""
from pathlib import Path
import os

from coastal_fusion import cli


def test_existing_destination_is_untouched(tmp_path):
    sentinel = tmp_path / "error.txt"
    sentinel.write_bytes(b"existing")
    assert cli.main(["verify-analysis", "--output", str(tmp_path)]) == 1
    assert list(tmp_path.iterdir()) == [sentinel] and sentinel.read_bytes() == b"existing"


def test_diagnostic_directs_preferences_and_index_to_private_folder(tmp_path, monkeypatch):
    from coastal_fusion import distribution_check
    output = tmp_path / "Medición portable"
    for key in ("COASTAL_FUSION_DATA_DIR", "COASTAL_FUSION_CACHE_DIR", "MPLCONFIGDIR"):
        monkeypatch.setenv(key, str(tmp_path / "unrelated"))

    def check(args, folder):
        assert folder == output
        assert not args.recipe and not args.batch and not args.recording
        for key in ("COASTAL_FUSION_DATA_DIR", "COASTAL_FUSION_CACHE_DIR", "MPLCONFIGDIR"):
            assert Path(os.environ[key]).is_relative_to(output)
        return 0

    monkeypatch.setattr(distribution_check, "verify_analysis", check)
    assert cli.main(["verify-analysis", "--output", str(output)]) == 0
    assert list(tmp_path.iterdir()) == [output]
