"""Keep scenario forms readable while their mutation controls are locked."""

from PySide6 import QtCore, QtWidgets

from .i18n import register_translations, tr


AIS_EQUIPMENT = (
    ("Class A", "A", "Report timing depends on speed, turns and declared navigation status."),
    ("Class B SO", "B_SO", "Report timing depends on speed and turns."),
    ("Class B CS", "B_CS", "Report timing depends on speed."),
    ("No AIS", "none", "This vessel does not send AIS reports."),
)
FIXED_AIS_HELP = "Use the experimental interval configured for each AIS receiver."
MMSI_HELP = "Nine digits reported by the vessel's AIS equipment."

register_translations({
    "Report timing depends on speed, turns and declared navigation status.":
        "La cadencia de los informes depende de la velocidad, los giros y el estado de navegación declarado.",
    "Report timing depends on speed and turns.":
        "La cadencia de los informes depende de la velocidad y los giros.",
    "Report timing depends on speed.": "La cadencia de los informes depende de la velocidad.",
    "This vessel does not send AIS reports.": "Esta embarcación no emite informes AIS.",
    FIXED_AIS_HELP: "Usa el intervalo experimental configurado en cada receptor AIS.",
    MMSI_HELP: "Nueve cifras que comunica el equipo AIS de la embarcación.",
})


def populate_ais_equipment(combo):
    """Use the same ordinary equipment options in creation and editing."""
    combo.setProperty("literal_combo_items", True)
    combo.setProperty("dynamic_tooltip", True)
    for title, value, _description in AIS_EQUIPMENT:
        combo.addItem(tr(title), value)
    combo.currentIndexChanged.connect(lambda _: refresh_ais_equipment_tooltip(combo))
    retranslate_ais_equipment(combo)


def retranslate_ais_equipment(combo):
    with QtCore.QSignalBlocker(combo):
        for title, value, description in AIS_EQUIPMENT:
            index = combo.findData(value)
            combo.setItemText(index, tr(title))
            combo.setItemData(index, tr(description), QtCore.Qt.ItemDataRole.ToolTipRole)
    refresh_ais_equipment_tooltip(combo)


def refresh_ais_equipment_tooltip(combo):
    tooltip = combo.itemData(combo.currentIndex(), QtCore.Qt.ItemDataRole.ToolTipRole)
    combo.setToolTip(tooltip or tr(FIXED_AIS_HELP))


def set_form_editable(root, editable):
    """Lock values rather than the containing pages, lists and disclosures."""
    reason = tr("Stop the simulation to edit its initial configuration.")
    for widget in root.findChildren(QtWidgets.QWidget):
        if widget.property("navigation") or isinstance(widget.parentWidget(), (QtWidgets.QAbstractSpinBox, QtWidgets.QTabBar)):
            continue
        if isinstance(widget, (QtWidgets.QLineEdit, QtWidgets.QPlainTextEdit, QtWidgets.QAbstractSpinBox)):
            if not widget.property("formLockActive"):
                widget.setProperty("formOriginalReadOnly", widget.isReadOnly())
            widget.setReadOnly(not editable or bool(widget.property("formOriginalReadOnly")))
        elif isinstance(widget, QtWidgets.QTableWidget):
            if not widget.property("formLockActive"):
                widget.setProperty("formEditTriggers", int(widget.editTriggers().value))
            triggers = QtWidgets.QAbstractItemView.EditTrigger(widget.property("formEditTriggers"))
            widget.setEditTriggers(triggers if editable else QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        elif isinstance(widget, (QtWidgets.QAbstractButton, QtWidgets.QComboBox, QtWidgets.QSlider)):
            if not widget.property("formLockActive"):
                widget.setProperty("formWasEnabled", widget.isEnabled())
            widget.setEnabled(bool(widget.property("formWasEnabled")) if editable else False)
        else:
            continue
        previous = widget.property("formLockReason") or ""
        tooltip = widget.toolTip()
        if previous and tooltip.endswith(previous):
            tooltip = tooltip[:-len(previous)].rstrip()
        widget.setProperty("formLockReason", "" if editable else reason)
        widget.setProperty("formLockActive", not editable)
        widget.setToolTip(tooltip if editable else "\n".join(part for part in (tooltip, reason) if part))
