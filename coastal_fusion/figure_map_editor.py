"""Layer editor for a single figure map, independent of global map preferences."""
from dataclasses import replace
from decimal import Decimal, InvalidOperation
from PySide6 import QtCore, QtWidgets as W

from .study_controls import Group
from .study_lists import StudySelector
from .study_models import Choice, scope_choices


class MapEditor(W.QWidget):
    def __init__(self, scopes, language, parent=None, *, inline=False):
        super().__init__(parent)
        from .figure_map import LAYERS, FIT_LAYERS, PAIR_HELP
        self.en = language.startswith("en")
        self.inline = inline
        t = self._t
        self.body = W.QVBoxLayout(self)
        self.body.setContentsMargins(0, 0, 0, 0)
        self.body.setSpacing(6)
        self.scope = self._combo()
        for item in scope_choices(scopes, language):
            self.scope.addItem(item.label, item.key)
            self.scope.setItemData(self.scope.count()-1, item.label, QtCore.Qt.ItemDataRole.ToolTipRole)
        self.body.addWidget(self.scope)
        self.time = self._field(t("Instante exacto (s)", "Exact instant (s)"), self.body)
        self.note = W.QLabel()
        self.note.setWordWrap(True)
        self.note.setStyleSheet("color:#ffc86b")
        self.body.addWidget(self.note)

        frame = self._section(t("Encuadre local · m", "Local frame · m"), True)
        self.fixed = W.QCheckBox(t("Conservar encuadre", "Keep frame fixed"))
        frame.addWidget(self.fixed)
        self.coords = []
        for pair in ((t("Este", "East"), t("Norte", "North")),
                     (t("Ancho", "Width"), t("Alto", "Height"))):
            line = W.QHBoxLayout()
            frame.addLayout(line)
            for label in pair:
                col = W.QVBoxLayout()
                line.addLayout(col, 1)
                col.addWidget(W.QLabel(label))
                entry = W.QLineEdit()
                col.addWidget(entry)
                self.coords.append(entry)
                entry.textEdited.connect(lambda: self.fixed.setChecked(True))
        tools = W.QHBoxLayout()
        frame.addLayout(tools)
        for label, kwargs in (("←", {"dx": -.15}), ("→", {"dx": .15}), ("↑", {"dy": .15}),
                              ("↓", {"dy": -.15}), ("−", {"zoom": .8}), ("+", {"zoom": 1.25})):
            button = W.QPushButton(label)
            button.setSizePolicy(W.QSizePolicy.Policy.Ignored, W.QSizePolicy.Policy.Fixed)
            button.setStyleSheet("padding:4px")
            button.clicked.connect(lambda _, kw=kwargs: self._update_roi(kw))
            tools.addWidget(button, 1)
        auto = self._section(t("Ajuste y símbolos", "Fit and symbols"))
        self.padding = self._field(t("Margen por lado (%)", "Padding per side (%)"), auto)
        self.symbol_scale = self._field(t("Símbolos ×", "Symbol scale ×"), auto)
        self.trail_width = self._field(t("Trayectorias ×", "Trails ×"), auto)
        hint = W.QLabel(t("Usar en el ajuste si la capa está visible", "Include in fit when visible"))
        hint.setWordWrap(True)
        auto.addWidget(hint)
        self.fit_layers = {}
        for key in FIT_LAYERS:
            self.fit_layers[key] = box = W.QCheckBox(LAYERS[key][self.en])
            auto.addWidget(box)
        layers = self._section(t("Capas", "Layers"), True)
        self.layers = {}
        for key, names in LAYERS.items():
            box = W.QCheckBox(names[self.en])
            layers.addWidget(box)
            self.layers[key] = box
            if key in self.fit_layers:
                box.toggled.connect(self.fit_layers[key].setEnabled)
        for box in (self.layers["pairs"], self.fit_layers["pairs"]):
            box.setToolTip(PAIR_HELP[self.en])
            box.setAccessibleDescription(box.toolTip())
        history = self._section(t("Historial y vectores · s", "History and vectors · s"))
        self.history = {}
        for key, names in (
                ("duration", ("Duración", "Duration")), ("start", ("Desde", "Start")),
                ("end", ("Hasta", "End")), ("interval", ("Muestreo", "Sampling")),
                ("observation_window", ("Recepciones", "Recent receipts")),
                ("vector_seconds", ("Vectores", "Vectors"))):
            entry = self._field(names[self.en], history)
            self.history[key] = entry
        self.history["start"].setPlaceholderText(t("Según duración", "Use duration"))
        self.history["end"].setPlaceholderText(t("Instante", "Instant"))
        self.history["start"].textChanged.connect(lambda text: self.history["duration"].setEnabled(not text.strip()))

        self.selectors = []
        for heading in (t("Trazas", "Tracks"), t("Objetos de referencia", "Reference objects")):
            if inline:
                from .rc_common import Checks
                selector = Checks(heading, expanded=False)
                self.body.addWidget(selector)
            else:
                group = self._section(heading)
                selector = StudySelector(language)
                selector.setFixedHeight(260)
                group.addWidget(selector)
            self.selectors.append(selector)

        label = self._section(t("Ajustar etiquetas", "Adjust labels"))
        self.target = self._combo()
        label.addWidget(self.target)
        self.alias = W.QLineEdit()
        self.alias.setPlaceholderText(t("Nombre automático", "Automatic name"))
        label.addWidget(self.alias)
        self.pinned = W.QCheckBox(t("Fijar centro de etiqueta", "Pin label centre"))
        label.addWidget(self.pinned)
        self.x = self._field(t("Desde izquierda (%)", "From left (%)"), label)
        self.y = self._field(t("Desde arriba (%)", "From top (%)"), label)
        self.target.currentIndexChanged.connect(self._select_label)
        self.pinned.toggled.connect(self.x.setEnabled)
        self.pinned.toggled.connect(self.y.setEnabled)
        self.alias.textEdited.connect(self._store_label)
        self.pinned.clicked.connect(self._store_label)
        self.x.textEdited.connect(self._store_label)
        self.y.textEdited.connect(self._store_label)
        self.scope.currentIndexChanged.connect(self._scope_changed)

    def _t(self, es, en):
        return en if self.en else es

    def _section(self, title, expanded=False):
        if self.inline:
            from .rc_common import Fold
            section = Fold(title,expanded)
            self.body.addWidget(section)
            return section.form
        group = Group(self.body, title)
        group.head.setChecked(expanded)
        return group.content

    def _field(self, label, layout):
        line = W.QHBoxLayout()
        layout.addLayout(line)
        line.addWidget(W.QLabel(label))
        field = W.QLineEdit()
        line.addWidget(field, 1)
        return field

    @staticmethod
    def _combo():
        widget = W.QComboBox()
        widget.setSizeAdjustPolicy(W.QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        widget.setProperty("literal_combo_items", True)
        return widget

    def _number(self, value):
        text = str(value) if value is not None else ""
        return text if self.en else text.replace(".", ",")

    def _read(self, entry):
        try:
            return float(entry.text().strip().replace(",", "."))
        except ValueError:
            raise ValueError(self._t("Comprueba los números del mapa.", "Check map numbers.")) from None

    def _set_roi(self, roi):
        for field, value in zip(self.coords, roi or (None,) * 4):
            field.setText(self._number(value))

    def _update_roi(self, kwargs):
        from .figure_map import transformed_roi
        try:
            new = transformed_roi(tuple(self._read(f) for f in self.coords), **kwargs)
        except ValueError as exc:
            self.note.setText(str(exc))
            self.note.show()
            return
        self.fixed.setChecked(True)
        self._set_roi(new)

    def _scope_changed(self):
        changed = self.scope.currentData() != self.spec.scope
        for selector in (*self.selectors, self.target, self.pinned):
            selector.setEnabled(not changed)
        self.alias.setEnabled(not changed and not (self.target.currentData() or "").startswith("pair/"))
        self.x.setEnabled(not changed and self.pinned.isChecked())
        self.y.setEnabled(not changed and self.pinned.isChecked())
        text = (self._t("Aplica para cargar las identidades de la nueva ejecución.",
                        "Apply to load identities for the new run.") if changed else self.message)
        self.note.setText(text)
        self.note.setVisible(bool(text))

    def _select_label(self):
        key = self.target.currentData()
        self.alias.setEnabled(not (key or "").startswith("pair/"))
        self.alias.setText(self.aliases.get(key, ""))
        self.pinned.setChecked(key in self.pins)
        x, y = self.pins.get(key, ("50", "50"))
        for field, value in zip((self.x, self.y), (x, y)):
            field.setText(value)
            field.setEnabled(self.pinned.isChecked())

    def _store_label(self, *_):
        key = self.target.currentData()
        if not key:
            return
        if self.alias.text().strip():
            self.aliases[key] = self.alias.text().strip()
        else:
            self.aliases.pop(key, None)
        if self.pinned.isChecked():
            self.pins[key] = self.x.text(), self.y.text()
        else:
            self.pins.pop(key, None)

    def load(self, spec, scene=None):
        self.spec = spec
        self.message = scene.note[self.en] if scene else ""
        with QtCore.QSignalBlocker(self.scope):
            # A restored recipe has equal Python keys but new Qt object identities.
            index = next((i for i in range(self.scope.count()) if self.scope.itemData(i) == spec.scope), -1)
            self.scope.setCurrentIndex(index)
        self.time.setText(self._number(spec.time))
        self.fixed.setChecked(bool(spec.roi or scene))
        self._set_roi(spec.roi or (scene.fit if scene else None))
        for key, box in self.layers.items():
            box.setChecked(key in spec.layers)
        self.padding.setText(self._number(Decimal(str(spec.padding))*100))
        self.symbol_scale.setText(self._number(spec.symbol_scale))
        self.trail_width.setText(self._number(spec.trail_width))
        for key, box in self.fit_layers.items():
            box.setChecked(spec.fit_layers is None or key in spec.fit_layers)
            box.setEnabled(key in spec.layers)
        from .figure_map import MISSING_PLAN
        available = scene is None or scene.nominal_available
        self.layers["nominal"].setEnabled(available)
        for box in (self.layers["nominal"], self.fit_layers["nominal"]):
            box.setToolTip("" if available else MISSING_PLAN[self.en])
            box.setAccessibleDescription(box.toolTip())
        self.layers["atlas"].setEnabled(scene is None or scene.origin is not None)
        for key, entry in self.history.items():
            entry.setText(self._number(getattr(spec, key)))
        self.aliases = dict(spec.aliases)
        self.pins = {k: (self._number(Decimal(str(x))*100), self._number(Decimal(str(y))*100))
                     for k, x, y in spec.pins}
        with QtCore.QSignalBlocker(self.target):
            self.target.clear()
            for selector, key, selected, members in (
                    (self.selectors[0], "track", spec.tracks,
                     {i: i for i in scene.tracks} if scene else {}),
                    (self.selectors[1], "object", spec.objects, dict(scene.objects) if scene else {})):
                for entry in selected or ():
                    members.setdefault(entry, entry)
                choices = tuple(Choice(k, v or k, k if k != v else "") for k, v in sorted(members.items()))
                if self.inline:
                    selector.set_items([(c.key,c.label) for c in choices],
                                       members if selected is None else selected)
                else:
                    selector.set_items(choices, None if selected is None else frozenset(selected))
                    selector.reset_filters()
                for item in choices:
                    self.target.addItem(item.label, key + "/" + item.key)
            for row in scene.rows if scene else ():
                if row["kind"] == "sensor":
                    self.target.addItem(row["name"], "sensor/" + row["entity"])
                elif row["kind"] == "pair" and row["drawn"]:
                    self.target.addItem(self._t("Distancia · ", "Distance · ")+row["track_number"],
                                        "pair/" + row["entity"])
        self._select_label()
        self._scope_changed()

    def value(self):
        scope = self.scope.currentData()
        if scope is None:
            raise ValueError(self._t("Elige una ejecución.", "Select a run."))
        same = scope == self.spec.scope
        self._store_label()
        try:
            pins = tuple((k, float(Decimal(x.replace(",", "."))/100), float(Decimal(y.replace(",", "."))/100))
                         for k, (x, y) in self.pins.items()) if same else ()
        except (ValueError, InvalidOperation):
            raise ValueError(self._t("Comprueba la posición de las etiquetas.", "Check label positions.")) from None
        picks = []
        for selector, old in zip(self.selectors, (self.spec.tracks, self.spec.objects)):
            selection = frozenset(selector.selected()) if self.inline else selector.selected
            all_keys = frozenset(selector.model.rows) if self.inline else selector.model.keys
            if not same or (old is None and selection == all_keys):
                picks.append(None)
            elif old is not None and selection == frozenset(old):
                picks.append(old)
            else:
                picks.append(tuple(sorted(selection)))
        layers = tuple(k for k, box in self.layers.items() if box.isChecked())
        chosen = tuple(k for k, box in self.fit_layers.items() if box.isChecked())
        try:
            padding = float(Decimal(self.padding.text().replace(",", "."))/100)
        except (ValueError, InvalidOperation):
            raise ValueError(self._t("Comprueba el margen.", "Check padding.")) from None
        if (self.spec.fit_layers is None and len(chosen) == len(self.fit_layers)
                and self.fixed.isChecked() and padding == self.spec.padding):
            chosen = None
        elif self.spec.fit_layers is not None and set(chosen) == set(self.spec.fit_layers):
            chosen = self.spec.fit_layers
        return replace(self.spec, scope=scope, time=self._read(self.time),
                       padding=padding, fit_layers=chosen, symbol_scale=self._read(self.symbol_scale),
                       trail_width=self._read(self.trail_width),
                       roi=tuple(self._read(f) for f in self.coords) if self.fixed.isChecked() else None,
                       pins=pins, aliases=tuple(self.aliases.items()) if same else (),
                       layers=self.spec.layers if set(layers) == set(self.spec.layers) else layers,
                       tracks=picks[0], objects=picks[1],
                       **{k: None if k in ("start", "end") and not f.text().strip() else self._read(f)
                          for k, f in self.history.items()})
