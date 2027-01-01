"""Stable identities for display-only choices in a publication tile."""
from hashlib import sha256
import json

from .study_format import format_time


def event_key(event):
    # Scheduled rows retain their canonical original detail when grouped by lane.
    identity = (event.detail if event.status == "scheduled" else
                (event.time, event.kind, event.report_id, event.track, event.public_tracks,
                 event.status, event.detail, event.lane))
    return sha256(json.dumps(identity, ensure_ascii=False).encode()).hexdigest()


def pick(owner, title, choices, current, *, group=False):
    """Reuse the virtual, filterable study selector. No change until acceptance."""
    from PySide6 import QtWidgets as W
    from .study_lists import StudySelector
    dialog = W.QDialog(owner)
    dialog.setWindowTitle(title)
    t = owner.t
    layout = W.QVBoxLayout(dialog)
    selector = StudySelector(owner.lang)
    selector.set_items(tuple(choices), frozenset() if group else (
        None if current is None else frozenset(current)))
    layout.addWidget(selector, 1)
    if group:
        line = W.QLineEdit()
        line.setPlaceholderText(t("Nombre común · vacío para desagrupar", "Group name · blank to ungroup"))
        layout.addWidget(line)
    else:
        auto = W.QCheckBox(t("Selección automática", "Automatic selection"))
        auto.setChecked(current is None)
        auto.toggled.connect(selector.setDisabled)
        selector.setDisabled(auto.isChecked())
        layout.addWidget(auto)
    buttons = W.QDialogButtonBox(W.QDialogButtonBox.Ok | W.QDialogButtonBox.Cancel)
    buttons.button(W.QDialogButtonBox.Ok).setText(t("Aplicar", "Apply"))
    buttons.button(W.QDialogButtonBox.Cancel).setText(t("Cancelar", "Cancel"))
    layout.addWidget(buttons)
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    size = dialog.screen().availableGeometry()
    dialog.resize(min(620, size.width()*4//5), min(540, size.height()*4//5))
    if not dialog.exec():
        return current
    if not group:
        return None if auto.isChecked() else tuple(sorted(selector.selected))
    groups = dict(current)
    for key in selector.selected:
        if line.text().strip():
            groups[key] = line.text().strip()
        else:
            groups.pop(key, None)
    return tuple(sorted(groups.items())) if groups != dict(current) else current


def event_choices(events, lang, life=()):
    from .study_models import Choice
    result = {}
    for i, e in enumerate(events):
        k = event_key(e)
        lane = f"{life[i][0]} · {e.lane}" if life else e.lane
        label = " · ".join((lane, e.label, format_time(round(e.time, 6), lang)))
        result[k] = Choice(k, label, e.detail or e.report_id, e.label)
    return tuple(result.values())
