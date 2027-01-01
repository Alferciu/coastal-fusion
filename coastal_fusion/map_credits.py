"""Attribution for the bundled offline atlas and its separate OSM layer."""

from PySide6 import QtWidgets

from .i18n import register_translations, signals, tr


IGN_SERVICE = "https://api-features.idee.es/?f=html"
IGN_DATASETS = "https://www.scne.es/tablaProductos.php"
IGN_TERMS = "https://www.ign.es/resources/licencia/Condiciones_licenciaUso_IGN.pdf"
DGT_TERMS = "https://www.dgterritorio.gov.pt/dados-abertos"
DGT_COAST = "https://ogcapi.dgterritorio.gov.pt/collections/linha_costa"
CC_BY = "https://creativecommons.org/licenses/by/4.0/"
NATURAL_EARTH_TERMS = "https://www.naturalearthdata.com/about/terms-of-use/"
OSM_COPYRIGHT = "https://www.openstreetmap.org/copyright"
ODBL = "https://opendatacommons.org/licenses/odbl/1-0/"

register_translations({
    "Map credits and licences…": "Créditos y licencias…",
    "Map credits and licences": "Créditos y licencias",
    "Derived from": "Obra derivada de",
    "Terms of use": "Condiciones de uso",
    "Source service": "Servicio de origen",
    "Product attribution": "Reconocimiento de los productos",
    "Land–water boundaries and shoreline structures from IGR_HIDROGRAFIA v1 (2023). Port areas from IGR-RT (2026).":
        "Límites entre tierra y agua y estructuras costeras de IGR_HIDROGRAFIA v1 (2023). "
        "Zonas portuarias de IGR-RT (2026).",
    "Mainland Portuguese coastline. The Direção-Geral do Território owns these data.":
        "Línea de costa de Portugal continental. Los datos son propiedad de la Direção-Geral do Território.",
    "Land overview at 1:10,000,000. The data are in the public domain.":
        "Vista general de tierra a escala 1:10 000 000. Los datos son de dominio público.",
    "Selected piers and breakwaters around Lisbon. The separate GeoJSON layer is bundled with a copy of the licence.":
        "Selección de muelles y diques en la zona de Lisboa. La capa GeoJSON se distribuye por separado con una copia de la licencia.",
    "The bundled layers use geographic subsampling, clipping and display simplification. They provide visual context for the simulator.":
        "Las capas incluidas se han seleccionado por zona, recortado y simplificado para su visualización. "
        "Proporcionan contexto visual para el simulador.",
})


def attribution_html(*, osm_visible=False):
    """Keep dataset attribution visible on the map, with links to source terms."""
    links = [
        f'{tr("Derived from")} <a href="{CC_BY}" style="color:#e4edf3;">CC BY 4.0</a> '
        f'<a href="{IGN_DATASETS}" style="color:#e4edf3;">IGN/SCNE 2023–2026</a>',
        f'<a href="{DGT_TERMS}" style="color:#e4edf3;">DGT Portugal</a>',
    ]
    if osm_visible:
        links.append(f'<a href="{OSM_COPYRIGHT}" style="color:#e4edf3;">© OpenStreetMap</a>')
    return " · ".join(links)


class MapCreditsDialog(QtWidgets.QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.resize(580, 410)
        layout = QtWidgets.QVBoxLayout(self)
        self.browser = QtWidgets.QTextBrowser(self)
        self.browser.setStyleSheet("background: #111e2b; color: #e4edf3;")
        self.browser.document().setDefaultStyleSheet("a { color: #9bd8f5; }")
        self.browser.setOpenExternalLinks(True)
        layout.addWidget(self.browser)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Close)
        self.close_button = buttons.button(QtWidgets.QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        signals.language_changed.connect(self.retranslate)
        self.retranslate()

    def retranslate(self, *_):
        self.setWindowTitle(tr("Map credits and licences"))
        self.close_button.setText(tr("Close"))
        self.browser.setHtml(f"""
<p><strong>Instituto Geográfico Nacional / Sistema Cartográfico Nacional de España (IGN/SCNE)</strong><br/>
{tr("Land–water boundaries and shoreline structures from IGR_HIDROGRAFIA v1 (2023). Port areas from IGR-RT (2026).")}<br/>
<a href="{IGN_SERVICE}">{tr("Source service")}</a> · <a href="{IGN_DATASETS}">{tr("Product attribution")}</a> ·
<a href="{IGN_TERMS}">{tr("Terms of use")}</a> · <a href="{CC_BY}">CC BY 4.0</a></p>
<p><strong>Direção-Geral do Território (DGT Portugal)</strong><br/>
{tr("Mainland Portuguese coastline. The Direção-Geral do Território owns these data.")}<br/>
<a href="{DGT_COAST}">{tr("Source service")}</a> · <a href="{DGT_TERMS}">{tr("Terms of use")}</a> · <a href="{CC_BY}">CC BY 4.0</a></p>
<p><strong>Natural Earth</strong><br/>
{tr("Land overview at 1:10,000,000. The data are in the public domain.")}<br/>
<a href="{NATURAL_EARTH_TERMS}">{tr("Terms of use")}</a></p>
<p><strong>© OpenStreetMap contributors</strong><br/>
{tr("Selected piers and breakwaters around Lisbon. The separate GeoJSON layer is bundled with a copy of the licence.")}<br/>
<a href="{OSM_COPYRIGHT}">{tr("Terms of use")}</a> · <a href="{ODBL}">ODbL 1.0</a></p>
<p>{tr("The bundled layers use geographic subsampling, clipping and display simplification. They provide visual context for the simulator.")}</p>
""")


def show_map_credits(parent):
    dialog = MapCreditsDialog(parent)
    try:
        dialog.exec()
    finally:
        dialog.deleteLater()
