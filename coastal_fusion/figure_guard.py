"""Transactional prompts for replacement and shutdown of a publication editor."""
from pathlib import Path
from PySide6 import QtCore, QtWidgets as W


def confirm_all(studies):
    """Ask before closing *any* owner, so a later Cancel retains every document."""
    editors = tuple(dict.fromkeys(s.composer for s in studies if s and not s.is_closed and s.composer))
    if not all(c.confirm_leave() for c in editors):
        return False
    for editor in editors:
        editor.disposal_approved = True
    return True


def prompt(editor):
    t = editor.t
    box = W.QMessageBox(editor)
    box.setIcon(W.QMessageBox.Question)
    box.setWindowTitle(t("Composición sin guardar", "Unsaved figure"))
    box.setText(t("¿Guardar los cambios antes de continuar?", "Save changes before continuing?"))
    title = (editor.figure.title if hasattr(editor, "set_document")
             else editor.inspector.fields["title"].text()).strip() or editor.name
    box.setInformativeText(title + "\n" + t(
        "Se guardará la configuración con los ajustes pendientes de aplicar.",
        "The configuration will include pending settings."))
    for label, action in ((t("Guardar", "Save"), W.QMessageBox.Save),
                          (t("Descartar", "Discard"), W.QMessageBox.Discard),
                          (t("Cancelar", "Cancel"), W.QMessageBox.Cancel)):
        box.addButton(action).setText(label)
    box.setDefaultButton(W.QMessageBox.Save)
    box.setEscapeButton(W.QMessageBox.Cancel)
    return box.exec()


def save_pending(editor):
    """Prepare and write a detached snapshot. Never install a failed/pending revision."""
    figure = editor.edited()
    if not figure:
        editor.raise_()
        return False
    t = editor.t
    title = t("Guardar configuración con otro nombre", "Save configuration under a new name")
    path, _ = W.QFileDialog.getSaveFileName(
        editor, title, str(editor.directory/editor.name), "Coastal Fusion (*.json)",
        options=W.QFileDialog.DontConfirmOverwrite)
    if not path:
        return False
    path = Path(path)
    name = path.stem if path.suffix.casefold() == ".json" else path.name
    previous = editor.prepared
    service = editor.service

    def write(control):
        doc, *_ = service.proof(control, figure, previous)
        control.checkpoint()
        return service.export(control, doc, path.parent, name, True)

    # Keep dialogs responsive while the source-owning worker hashes and validates.
    dialog = W.QProgressDialog(t("Comprobando y guardando…", "Checking and saving…"),
                               t("Cancelar", "Cancel"), 0, 0, editor)
    dialog.setWindowTitle(title)
    dialog.setMinimumDuration(0)
    dialog.setWindowModality(QtCore.Qt.ApplicationModal)
    dialog.canceled.connect(dialog.reject)
    files = None
    failure = None

    def finished(result, error):
        nonlocal files, failure
        files, failure = result, error
        dialog.accept()

    editor.jobs.submit(dialog, finished, write)
    dialog.exec()
    editor.jobs.cancel(dialog)
    dialog.deleteLater()
    if not files:
        if failure is not None:
            editor.error(failure)
            W.QMessageBox.warning(editor, title, str(failure))
        return False
    editor.last_files = tuple(files)
    editor.saved = figure
    editor.message(t("Guardado en ", "Saved to ")+str(files[-1]))
    return True
