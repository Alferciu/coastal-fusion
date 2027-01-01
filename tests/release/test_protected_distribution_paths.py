"""The packaging inventory cannot overwrite protected bundles or escape the checkout."""
import pytest

from scripts import audit_windows_package


def test_protected_bundle_is_required_and_hashed(tmp_path, monkeypatch):
    monkeypatch.setattr(audit_windows_package, "ROOT", tmp_path)
    path = tmp_path/"release/CoastalFusion.exe"
    path.parent.mkdir()
    path.write_bytes(b"protected")
    data = {"protected_distributions": ["release"]}
    assert audit_windows_package.protected_executables(data, tmp_path/"build/candidate") == {
        "release/CoastalFusion.exe": audit_windows_package.digest(path)}
    path.unlink()
    with pytest.raises(FileNotFoundError, match="Protected executable"):
        audit_windows_package.protected_executables(data, tmp_path/"build/candidate")


@pytest.mark.parametrize("name", ["release", "release/subfolder"])
def test_protected_bundle_cannot_be_a_destination(tmp_path, monkeypatch, name):
    monkeypatch.setattr(audit_windows_package, "ROOT", tmp_path)
    with pytest.raises(ValueError, match="protected distribution"):
        audit_windows_package.protected_executables({"protected_distributions": ["release"]}, tmp_path/name)


@pytest.mark.parametrize("name", ["../outside", "build/../../outside", "."])
def test_paths_must_remain_inside_checkout(tmp_path, monkeypatch, name):
    monkeypatch.setattr(audit_windows_package, "ROOT", tmp_path)
    with pytest.raises(ValueError):
        audit_windows_package.protected_executables({"protected_distributions": [name]}, tmp_path/"bundle")
