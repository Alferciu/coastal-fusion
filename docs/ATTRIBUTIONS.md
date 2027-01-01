# Coastal Fusion · Rights and attributions

[Project overview](../README.md) · [SAPIENT interface](SAPIENT_SUBSET.md) · [Map notices](../assets/maps/NOTICE.txt) · [Windows notices](../assets/third_party/THIRD_PARTY_NOTICES.txt)

## Scope

Coastal Fusion is an academic demonstrator by Álvaro Fernández Ciudad. Project contributions include scenario editing, simulation and data exchange, integration of tracking and timing policies, the recording and analysis workflow and the figure composer. Third-party software, standards and geographic data retain their own terms.

Original material is available under the [noncommercial terms](../LICENSE) ([controlling Spanish text](../LICENSE.es.md)). See [NOTICE](../NOTICE) and the [third-party index](../THIRD_PARTY_NOTICES.md). The academic dissertation has an independent licence. A map credit covers the relevant data layers only.

The [application icon](../assets/app.svg) is project artwork. The [icon generation script](../scripts/generate_icon.py) renders the SVG to a multi-resolution [Windows icon](../assets/app.ico) with Qt and Pillow.

The [radar](../profiles/garmin_gmr18_xhd3.json) and [EO/IR](../profiles/flir_m232.json) profiles cite manufacturer specifications and distinguish them from simulation assumptions. Product names identify equipment. They imply no manufacturer endorsement. When reusing images from the gallery, preserve the credits for any visible third-party layers.

## Geographic data and map images

The maps provide visual context for a simulation. They are unsuitable for navigation. The [offline atlas](../assets/maps/iberia.sqlite) uses selected, clipped, simplified and spatially indexed features for display. See the [source inventory and transformations](../assets/maps/IBERIA_SOURCES.json). Preserve the applicable credits when sharing maps, exported figures or screenshots, including when a crop removes the map footer. The application provides expanded credits under **Help → Map credits and licences**.

**Spain.** Data from the Instituto Geográfico Nacional and partner producers in the Sistema Cartográfico Nacional, under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). The [SCNE register](https://www.scne.es/tablaProductos.php) identifies the producers and the [IGN terms](https://www.ign.es/resources/licencia/Condiciones_licenciaUso_IGN.pdf) describe the attribution format.

- Obra derivada de IGR_HIDROGRAFIA v1 2023 CC-BY 4.0 scne.es
- Obra derivada de IGR-RT 2026 CC-BY 4.0 scne.es

**Portugal.** The mainland coastline is adapted from [Linha de Costa](https://ogcapi.dgterritorio.gov.pt/collections/linha_costa), owned by the [Direção-Geral do Território](https://www.dgterritorio.gov.pt/dados-abertos), under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).

**Overview.** The [Natural Earth land polygons](../assets/maps/SOURCE.json) are [public domain](https://www.naturalearthdata.com/about/terms-of-use/). The scale is 1:10,000,000.

**Lisbon harbour.** © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright). Selected piers, breakwaters and groynes form a separate derivative database under the [Open Database Licence 1.0](../assets/maps/ODbL-1.0.txt). The [machine-readable GeoJSON](../assets/maps/lisbon_structures.geojson.gz) retains way identifiers and coordinates. See the [source request, date and transformations](../assets/maps/OSM_LISBON_SOURCE.json). When sharing a map that uses this layer, retain attribution and provide access to the applicable derivative database.

## SAPIENT and Protocol Buffers

The 17 [SAPIENT schemas](../proto/sapient_msg) come from [Dstl's SAPIENT-Proto-Files](https://github.com/dstl/SAPIENT-Proto-Files/tree/244a741c13bcee628f84944aef91e4a66854bd7d). The headers identify Dstl Crown Copyright 2024. The [upstream notice](../proto/sapient_msg/LICENCE.txt) identifies Crown owned Copyright 2023 and specifies [Apache License 2.0](../proto/sapient_msg/LICENSE-APACHE-2.0.txt) except where otherwise noted. Preserve the headers, the notice and the licence with the schemas and the [generated Python bindings](../sapient_msg). The [manifest](../proto/schema_manifest.json) records the source revision and hashes of the original files. Use the Git blobs for exact verification when a Windows checkout converts LF to CRLF.

The [Protocol Buffers runtime](https://github.com/protocolbuffers/protobuf/blob/main/LICENSE) has separate BSD terms. The British Standards Institution retains the rights to BSI Flex 335. Using these message definitions does not establish certification or full conformance.

## Software and Windows distribution

[Runtime requirements](../requirements.txt), [development tools](../requirements-dev.txt) and [version constraints](../constraints-windows.txt) describe the Python environment. The [packaging specification](../CoastalFusion.spec) selects resources and modules for Windows. The source environment and the files shipped in a portable build can differ.

| Component | Role and applicable notices |
|---|---|
| [Stone Soup](https://github.com/dstl/Stone-Soup/blob/main/LICENSE) | Tracking, association, estimation and GOSPA building blocks. MIT terms and the upstream contributors' notices apply. |
| Qt, PySide6 and Shiboken6 | Desktop interface and graphics. The Windows build uses the [LGPLv3](../assets/third_party/qt/LGPL-3.0-only.txt) option. See also [GPLv3](../assets/third_party/qt/GPL-3.0-only.txt), [component notices](../assets/third_party/qt/COMPONENT-NOTICES-6.12.0.txt) and [Qt for Python credits](https://doc.qt.io/qtforpython-6/licenses.html). |
| NumPy, SciPy, pymap3d and utm | Numerical and coordinate operations. Preserve the individual notices, including those for bundled native libraries. |
| pyqtgraph, Matplotlib, Pillow and fontTools | Interactive graphics, batch plots, images and fonts. Keep the licences for the included graphics, codecs and fonts. Fonts supplied by Windows remain subject to [Microsoft's terms](https://learn.microsoft.com/en-us/typography/fonts/font-faq). |
| Python, its runtime libraries and PyInstaller | CPython and its included libraries have separate terms. The [PyInstaller bootloader exception](https://pyinstaller.org/en/stable/license.html) applies to the packaging tool. [Microsoft runtime terms](https://learn.microsoft.com/en-us/cpp/windows/redistributing-visual-cpp-files) apply to the corresponding redistributable files. |

For a locally packaged Windows build, keep the complete portable directory, its `THIRD_PARTY_NOTICES.txt`, `_internal/third_party_licenses/`, package metadata, geographic data notices and accompanying licence materials together. The Qt software renderer also uses [Mesa llvmpipe](https://doc.qt.io/qt-6/qt-attribution-llvmpipe.html) and [LLVM](https://releases.llvm.org/3.6.2/LICENSE.TXT).

The LGPL permits modification of the covered libraries and reverse engineering for debugging such modifications. The [Windows notices](../assets/third_party/THIRD_PARTY_NOTICES.txt) describe how to replace interface-compatible libraries and locate corresponding sources. The relevant upstream releases are [Qt 6.12.0](https://download.qt.io/archive/qt/6.12/6.12.0/submodules/) and [PySide6 and Shiboken6 6.12.0](https://download.qt.io/official_releases/QtForPython/pyside6/PySide6-6.12.0-src/). The applicable licence texts govern redistribution.

## Windows runtime

To run from source, install Python and the [required libraries](../README.en.md#run-from-source). If you package a Windows application, review the [additional conditions for Windows CPython](https://raw.githubusercontent.com/python/cpython/v3.14.5/PC/crtlicense.txt) before use. Review the [Microsoft redistribution list](https://learn.microsoft.com/en-us/visualstudio/releases/2022/redistribution) and the applicable agreement before sharing binaries. The project license covers original contributions only.
