"""Version identity and packaging-retention contracts, independent of a build."""
import pytest

from scripts.version_support import build_identity, freeze_source
from scripts import audit_windows_package


def project_with_version(tmp_path, declaration):
    package = tmp_path/"coastal_fusion"
    package.mkdir(parents=True)
    (package/"__init__.py").write_text(declaration, encoding="utf-8")
    return tmp_path


def test_source_archive_excludes_user_scenarios(tmp_path):
    from zipfile import ZipFile

    project = project_with_version(tmp_path/"checkout", '__version__ = "1.2.3"')
    for section in ("Examples", "Own"):
        path = project/"scenarios"/section/"test.json"
        path.parent.mkdir(parents=True)
        path.write_text("{}", encoding="utf-8")
    info = freeze_source(project, tmp_path/"sources.zip")
    with ZipFile(info["archive"]) as archive:
        assert "checkout/scenarios/Examples/test.json" in archive.namelist()
        assert "checkout/scenarios/Own/test.json" not in archive.namelist()


def test_prerelease_identity_keeps_public_label_and_derives_numeric_fields(tmp_path):
    root = project_with_version(tmp_path, '__version__ = "1.2.3-dev.7"\n')
    identity = build_identity(root)
    assert identity["version"] == "1.2.3-dev.7"
    assert identity["distribution_name"] == "CoastalFusion-1.2.3-dev.7"
    assert identity["version_directory"] == "1.2.3-dev.7"
    assert identity["windows_version"] == [1, 2, 3, 7]
    assert identity["prerelease"] is True
    assert identity["evidence_directory"] == "dev.7"


def test_candidate_has_separate_identity_and_frozen_campaign_audit(tmp_path):
    root = project_with_version(tmp_path, '__version__ = "1.2.3-rc.2"')
    identity = build_identity(root)
    assert identity["prerelease"] and identity["windows_version"] == [1, 2, 3, 2]
    assert identity["version_directory"] == "1.2.3-rc.2"
    assert identity["evidence_directory"] == "rc.2"
    inventory = audit_windows_package.source_manifest(audit_windows_package.inventory())
    modules = audit_windows_package.module_paths(inventory)
    assert {"evaluation.launcher", "evaluation.batch_worker"} <= audit_windows_package.reachable_modules(modules)


def test_stable_version_has_no_prerelease_flag(tmp_path):
    identity = build_identity(project_with_version(tmp_path, '__version__ = "1.2.3"\n'))
    assert identity["windows_version"] == [1, 2, 3, 0]
    assert identity["prerelease"] is False
    assert identity["evidence_directory"] == "1.2.3"
    assert identity["version_directory"] == "v1.2.3"


@pytest.mark.parametrize("declaration", [
    '__version__ = "1.2.3-dev"', '__version__ = "1.2.3.7"',
    '__version__ = "65536.2.3-dev.7"', '__version__ = "1.02.3-dev.7"',
    '__version__ = "1.2.3"\n__version__ = "1.2.4"',
    '__version__ = str("1.2.3")',
])
def test_ambiguous_or_unrepresentable_versions_are_rejected(tmp_path, declaration):
    with pytest.raises(ValueError):
        build_identity(project_with_version(tmp_path, declaration))


def test_version_reader_never_executes_application_code(tmp_path):
    root = project_with_version(tmp_path, 'raise RuntimeError("must not import")\n__version__ = "1.2.3"')
    assert build_identity(root)["version"] == "1.2.3"


def test_audit_hashes_adjacent_bundles_but_excludes_candidate(tmp_path, monkeypatch):
    monkeypatch.setattr(audit_windows_package, "ROOT", tmp_path)
    other = tmp_path/"dist"/"other"/"CoastalFusion.exe"
    candidate = tmp_path/"dist"/"v1.2.3"
    for path in (other, candidate/"CoastalFusion.exe"):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(path.name.encode())
    preserved = audit_windows_package.protected_executables({"protected_distributions": []}, candidate)
    assert preserved == {"dist/other/CoastalFusion.exe": audit_windows_package.digest(other)}
