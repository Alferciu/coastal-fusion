"""Discover scenarios and resolve source and standalone data paths."""
from tests.paths import PROJECT_ROOT
import json
from pathlib import Path
import sys

import pytest

from coastal_fusion.cli import main
from coastal_fusion.config import ScenarioConfig, SensorConfig
from coastal_fusion import project_paths
from coastal_fusion.scenario_catalog import ScenarioCatalog


def test_own_catalog_discovers_new_current_json_without_rebuild(tmp_path):
    user = tmp_path/'User'
    catalog = ScenarioCatalog(user_root=user)
    assert not user.exists() and not catalog.list_own()
    own = catalog.ensure_directory('own')
    ScenarioConfig(name='First').save(own/'first.json')
    assert [item.name for item in catalog.list_own()] == ['First']
    ScenarioConfig(name='Second').save(own/'second.json')
    (own/'invalid.json').write_text('not JSON', encoding='utf-8')
    assert [item.name for item in catalog.list_own()] == ['First', 'Second']
    assert not catalog.recordings_dir.exists()


def test_only_own_and_recording_directories_are_created_explicitly(tmp_path):
    catalog = ScenarioCatalog(user_root=tmp_path/'User')
    assert catalog.ensure_directory('recordings') == catalog.recordings_dir
    assert catalog.recordings_dir.is_dir() and not catalog.own_dir.exists()
    with pytest.raises(KeyError):
        catalog.ensure_directory('examples')
    assert not hasattr(catalog, 'list_recordings')
    assert not hasattr(catalog, 'list_examples')


def test_default_source_user_files_remain_inside_the_local_project(monkeypatch):
    monkeypatch.setattr(sys, 'frozen', False, raising=False)
    catalog = ScenarioCatalog()
    assert catalog.user_root == PROJECT_ROOT/'scenarios'


def test_shared_workspace_is_explicit_and_never_redirects_packaged_resources(tmp_path, monkeypatch):
    checkout = tmp_path/'source'
    runtime = tmp_path/'shared'
    checkout.mkdir()
    runtime.mkdir()
    monkeypatch.setattr(project_paths, '_installation_directory', lambda: checkout)
    monkeypatch.setattr(sys, 'frozen', False, raising=False)
    monkeypatch.delenv('COASTAL_FUSION_DATA_DIR', raising=False)
    assert project_paths.workspace_root() == checkout
    marker = checkout/'.coastal-workspace'
    marker.write_text('../outside', encoding='utf-8')
    with pytest.raises(ValueError):
        project_paths.recordings_directory()
    marker.write_text('shared', encoding='utf-8')
    assert project_paths.workspace_root() == tmp_path
    assert project_paths.configuration_directory() == runtime/'Configuracion'
    assert project_paths.recordings_directory() == runtime/'recordings'
    assert project_paths.data_root() == checkout
    monkeypatch.setenv('COASTAL_FUSION_DATA_DIR', str(tmp_path/'other'))
    assert project_paths.recordings_directory() == tmp_path/'other'/'recordings'
    monkeypatch.delenv('COASTAL_FUSION_DATA_DIR')
    monkeypatch.setattr(sys, 'frozen', True, raising=False)
    assert project_paths.recordings_directory() == checkout/'CoastalFusion-data'/'recordings'


def test_recording_batch_and_preferences_paths_are_version_independent(tmp_path, monkeypatch):
    import coastal_fusion

    runtime = tmp_path/'shared'
    monkeypatch.setattr(project_paths, '_shared_directory', lambda: runtime)
    for version in ('1.2.3', '2.0.0'):
        monkeypatch.setattr(coastal_fusion, '__version__', version)
        assert project_paths.configuration_directory() == runtime/'Configuracion'
        assert project_paths.individual_recordings_directory() == runtime/'recordings'/'Individuales'
        assert project_paths.batch_directory() == runtime/'recordings'/'Lotes'
    assert not list(tmp_path.iterdir())


def test_frozen_launcher_without_project_resolves_packaged_resources_and_portable_data(tmp_path, monkeypatch):
    installation = tmp_path/'product'
    internal = installation/'_internal'
    examples = internal/'scenarios'/'Examples'
    examples.mkdir(parents=True)
    sample = examples/'cartagena_demonstration.json'
    ScenarioConfig(name='Example').save_scenario(sample)
    monkeypatch.setattr(sys, 'frozen', True, raising=False)
    monkeypatch.setattr(sys, '_MEIPASS', str(internal), raising=False)
    monkeypatch.setattr(sys, 'executable', str(installation/'CoastalFusion.exe'))
    from coastal_fusion import i18n
    with monkeypatch.context() as settings:
        settings.setattr(i18n, 'settings', lambda: type('Settings', (), {'value': lambda *args: ''})())
        catalog = ScenarioCatalog()
        assert catalog.open_directory == internal/'scenarios'
        assert catalog.demonstration_path == sample
        assert [entry.path for entry in catalog.list_library()] == [sample]
    assert project_paths.workspace_root() == installation
    assert project_paths.data_root() == internal
    assert project_paths.configuration_directory() == installation/'CoastalFusion-data'/'configuration'
    assert project_paths.individual_recordings_directory() == installation/'CoastalFusion-data'/'recordings'/'Individuales'
    assert set(installation.iterdir()) == {internal}


def test_output_paths_reject_parent_escape_and_ignore_external_preferences(tmp_path, monkeypatch):
    root = tmp_path/'project'
    root.mkdir()
    with pytest.raises(ValueError, match='Choose a path inside'):
        project_paths.require_within('../external', root)
    assert project_paths.preferred_directory(tmp_path, root, root) == root


def test_batch_cli_reuses_exports_beside_the_series(tmp_path, monkeypatch):
    from coastal_fusion import batch_statistics

    monkeypatch.setenv('COASTAL_FUSION_DATA_DIR', str(tmp_path/'runtime'))
    monkeypatch.setenv('MPLCONFIGDIR', str(tmp_path/'original-cache'))
    batch = project_paths.batch_directory() / 'pilot'
    batch.mkdir(parents=True)
    archive = object()
    exports = []

    def analyze(series, summary):
        assert series == batch / 'series.csv'
        assert summary == batch / 'campaign-summary.json'
        return archive

    def export(result, destination, *, time_window=None):
        assert result is archive
        exports.append((destination, time_window))
        destination.mkdir(parents=True)
        (destination / 'method.json').write_text('{}', encoding='utf-8')

    monkeypatch.setattr(batch_statistics, 'analyze_batch', analyze)
    monkeypatch.setattr(batch_statistics, 'export_batch', export)
    assert main(['analyze-batch', str(batch)]) == 0
    destination = batch / project_paths.BATCH_EXPORT_DIRECTORY
    assert (destination / 'method.json').is_file()
    assert main(['analyze-batch', str(batch)]) == 0
    assert exports == [(destination, None)]
    zoomed = tmp_path / 'outside-runtime' / 'episode'
    assert main(['analyze-batch', str(batch), '--output', str(zoomed), '--time-window', '180', '245']) == 0
    assert exports == [(destination, None), (zoomed, [180., 245.])]


def test_windows_utf8_bom_scenarios_are_discovered_and_loadable(tmp_path):
    catalog = ScenarioCatalog(user_root=tmp_path)
    path = catalog.ensure_directory('own')/'windows_edited.json'
    config = ScenarioConfig(name='Windows UTF-8 scenario')
    path.write_text(json.dumps(config.to_dict()), encoding='utf-8-sig')
    assert [entry.path for entry in catalog.list_own()] == [path.resolve()]
    assert ScenarioConfig.load(path).to_dict() == config.to_dict()


def test_recent_paths_are_unique_bounded_and_ignore_missing_files(tmp_path):
    catalog = ScenarioCatalog(user_root=tmp_path)
    paths = []
    for number in range(14):
        path = tmp_path/f'{number}.json'
        path.write_text('{}', encoding='utf-8')
        catalog.add_recent(path)
        paths.append(path)
    assert len(catalog.recent()) == 12
    catalog.add_recent(paths[6])
    assert catalog.recent()[0] == paths[6]
    assert len(set(catalog.recent())) == 12
    paths[6].unlink()
    assert paths[6] not in catalog.recent()


def test_display_names_do_not_change_pinned_node_identity():
    from uuid import NAMESPACE_URL, uuid5
    sensor = SensorConfig(kind='radar', name='Initial name')
    expected = str(uuid5(NAMESPACE_URL, 'coastal-fusion/radar/Initial name'))
    assert sensor.source_id == expected
    sensor.name = 'Renamed radar'
    assert sensor.source_id == expected
    explicit = SensorConfig(kind='ais', name='AIS', node_id=expected)
    explicit.name = 'Another label'
    assert explicit.source_id == expected
    assert [item.name for item in ScenarioConfig().sensors] == ['Radar', 'AIS', 'EOIR']


def test_old_map_format_is_rejected_and_not_advertised_as_current(tmp_path):
    catalog = ScenarioCatalog(user_root=tmp_path)
    data = ScenarioConfig().to_dict()
    data['map_settings'] = {'kind': 'vector', 'geojson_path': 'coast.geojson'}
    path = catalog.ensure_directory('own')/'old-map.json'
    path.write_text(json.dumps(data), encoding='utf-8')
    with pytest.raises(ValueError, match='map|Map'):
        ScenarioConfig.load(path)
    assert catalog.list_own() == []
