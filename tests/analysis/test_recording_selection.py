"""Batch actions validate all selected recordings and preserve Windows selection."""
from PySide6 import QtCore,QtWidgets
import pytest
from coastal_fusion.config import ScenarioConfig
from coastal_fusion.i18n import set_language, tr
from coastal_fusion.recording import RecordingStore
from coastal_fusion.recording_dialog import RecordingManagerDialog
from coastal_fusion.product_window import ProductWindow
from coastal_fusion import recording_manager


def sessions(directory):
    directory.mkdir()
    paths=[]
    for i in range(3):
        path=directory/f'session{i}.sqlite'
        writer=RecordingStore(path,ScenarioConfig().to_dict(),f'session-{i}')
        writer.close('completed')
        paths.append(path)
    return paths


def test_manager_windows_multiselection_and_single_open_only(qtbot,tmp_path):
    directory=tmp_path/'sessions'; sessions(directory)
    owner=ProductWindow(recording_directory=directory,reception_port=0)
    qtbot.addWidget(owner)
    dialog=RecordingManagerDialog(owner); qtbot.addWidget(dialog); dialog.show()
    assert dialog.table.selectionMode()==QtWidgets.QAbstractItemView.SelectionMode.ExtendedSelection
    dialog.table.selectAll()
    assert len(dialog.selected_paths())==3
    opened=[]; dialog.open_requested.connect(opened.append)
    dialog.open_selected()
    assert not opened and dialog.errors.text()
    set_language('en_GB', persist=False)
    assert dialog.windowTitle() == 'Recordings and storage…'
    assert dialog.table.horizontalHeaderItem(0).text() == 'Session'
    assert dialog.selection_label.text() == 'Selected sessions: 3'
    assert dialog.errors.text() == 'Select one session to open.'
    assert len(dialog.selected_paths()) == 3
    set_language('es_ES', persist=False)
    assert dialog.selection_label.text() == 'Sesiones seleccionadas: 3'
    assert dialog.errors.text() == tr('Select one session to open.')
    dialog.refresh()
    assert len(dialog.selected_paths())==3
    dialog.table.clearSelection()
    assert not dialog.selected_paths()
    owner.close()


def test_batch_validates_protected_selection_before_deleting_any_recording(tmp_path,monkeypatch):
    paths=sessions(tmp_path/'sessions')
    monkeypatch.setattr(recording_manager,'recordings_directory',lambda:tmp_path)
    with pytest.raises(ValueError,match='Stop reception'):
        recording_manager.delete_recordings(paths,tmp_path/'sessions',protected=[paths[-1]])
    assert not (tmp_path/'.papelera').exists() and all(p.exists() for p in paths)


def test_recording_delete_confirms_cancels_and_refreshes_immediately(qtbot, tmp_path, monkeypatch):
    directory = tmp_path / 'sessions'
    paths = sessions(directory)
    monkeypatch.setattr(recording_manager, 'recordings_directory', lambda: tmp_path)
    owner = ProductWindow(recording_directory=directory, reception_port=0)
    qtbot.addWidget(owner)
    dialog = RecordingManagerDialog(owner)
    qtbot.addWidget(dialog)
    dialog.table.selectRow(0)
    selected, = dialog.selected_paths()
    button = next(button for button in dialog.findChildren(QtWidgets.QPushButton)
                  if button.text() == 'Eliminar grabación…')
    buttons = QtWidgets.QMessageBox.StandardButton
    answers = iter((buttons.Cancel, buttons.Yes))

    def answer(parent, title, question, choices, default):
        assert parent is dialog and title == 'Eliminar grabación…'
        assert 'permanentemente' in question and selected.name in question
        assert 'archivos auxiliares' in question
        assert choices == buttons.Yes | buttons.Cancel and default == buttons.Cancel
        return next(answers)

    monkeypatch.setattr(QtWidgets.QMessageBox, 'question', answer)
    button.click()
    assert all(path.exists() for path in paths)
    assert dialog.table.rowCount() == 3 and dialog.selected_paths() == [selected]

    button.click()
    assert not selected.exists() and all(path.exists() for path in paths if path != selected)
    assert dialog.table.rowCount() == 2 and not dialog.selected_paths()
    assert not list(directory.glob(f'{selected.name}-*'))
    assert all(path.is_file() for path in directory.iterdir())
    assert not (tmp_path / '.papelera').exists()
    owner.close()
