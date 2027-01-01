# Coastal Fusion

**Simulación marítima, seguimiento multisensor y análisis experimental para Windows x64**

[English](README.en.md) · [Inicio rápido](docs/INICIO_RAPIDO.md) · [Galería](docs/GALLERY.md) · [Documentación](docs/README.md) · [Reproducir la evaluación](docs/REPRODUCIBILIDAD.md)

Un radar mide la posición de una embarcación. Un receptor AIS comunica su identidad. Una cámara observa su dirección y estima su clase. Cada informe llega con un retardo distinto. **¿Qué posición y qué información puede publicar el sistema en cada instante?**

Coastal Fusion permite estudiar esa pregunta en un escenario controlado. Simula las fuentes, recibe sus mensajes por TCP, construye trazas y compara cada publicación con una referencia simulada independiente.

![Compositor de Coastal Fusion con el rastro del auxiliar TR002, una observación EO/IR y la edad de dos atributos](docs/images/composer.png)

*El informe EO/IR observado a los 58 s se incorpora a los 59,266 s. La línea reconstruida cambia entonces y el siguiente punto publicado aparece a los 60 s.* [Abrir la figura exportada](docs/images/age.png)

## Primer resultado

**Windows x64.** Descarga el código fuente de [v0.6.6](https://github.com/Alferciu/coastal-fusion/releases/tag/v0.6.6) y extrae el archivo en una carpeta con permiso de escritura. Sigue los pasos para [ejecutar desde las fuentes](#ejecutar-desde-las-fuentes). Una vez instaladas las dependencias, abre `run_app.bat`. Los escenarios, perfiles y mapas incluidos funcionan sin conexión.

En la configuración de presentación puedes elegir **WGS84**, **ENU local** o **UTM**.

1. Abre **Simulador** y elige **Cartagena · evaluación integral**, el ejemplo de 290 s.
2. En **Consola de vigilancia**, activa la recepción. Vuelve al simulador e inicia la simulación.
3. Selecciona una traza y abre **Informes** en el Inspector. Compara los tiempos de observación, recepción e incorporación.
4. Al cerrar la grabación, ábrela en **Análisis**. La [guía paso a paso](docs/INICIO_RAPIDO.md) explica cómo obtener GOSPA y AoI, combinar mapa y gráficas y guardar la figura editable. **F1** abre la ayuda bilingüe.

### Probar datos guardados

En la [página de la versión 0.6.6](https://github.com/Alferciu/coastal-fusion/releases/tag/v0.6.6) encontrarás dos ZIP de ejemplo y sus huellas en `SHA256SUMS.txt`. Comprueba el SHA-256 de cada ZIP, extráelo y abre su guía en español o inglés.

| Archivo | Primer paso en Análisis |
|---|---|
| `CoastalFusion-0.6.6-Cartagena-6200.zip` | **Abrir grabación…** y elegir el SQLite. A los 60 s inspecciona TR002 con **Por grupos disponibles**. El recorrido incluye el cruce a los 81 s. |
| `CoastalFusion-0.6.6-examples-cfc.zip` | **Abrir campaña… → Comparar capturas…** y seleccionar los dos CFC. Compara GOSPA y AoI en las semillas 6201 y 6202 de la condición base. |

Los tres ejemplos proceden del escenario de 915 s. Para repetir el estudio completo consulta el [protocolo experimental](docs/REPRODUCIBILIDAD.md).

### Ejecutar desde las fuentes

Usa Windows x64 con Python 3.14 de 64 bits, acceso al bucle local TCP y espacio de escritura para las grabaciones. El entorno de referencia usa CPython 3.14.5. Ejecuta en PowerShell desde la raíz de la copia local.

```powershell
py -3.14 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt -c constraints-windows.txt
.\.venv\Scripts\python.exe -m pip check
.\run_app.bat
```

## Del escenario a la figura

| Espacio | Qué permite comprobar |
|---|---|
| [Simulador](docs/DEMONSTRATION.md) | Editar rutas, sensores y condiciones de observación sobre cartografía local. Generar informes de radar, AIS y EO/IR con pérdidas y retardos configurables. |
| [Consola de vigilancia](docs/USER_GUIDE.md) | Seguir candidatos y trazas confirmadas. Inspeccionar qué observaciones contribuyeron, cuáles se descartaron y cuánto tiempo lleva cada atributo sin actualizarse. |
| [Análisis](docs/STUDY_WORKSPACE.md) | Reproducir grabaciones SQLite, consultar estados compactos CFC o comparar series de campañas. Vincular mapas y gráficas, guardar recetas JSON y exportar PDF, SVG, PNG y CSV. |

El simulador transmite un [subconjunto de SAPIENT](docs/SAPIENT_SUBSET.md) mediante Protocol Buffers sobre TCP local. El receptor valida los mensajes, aplica la política temporal y coordina la asociación, estimación y gestión de trazas. La referencia simulada se reserva para evaluación. [Arquitectura y flujo de datos](docs/ARCHITECTURE.md)

La aportación del proyecto comprende los modelos del escenario, la integración de fuentes y del seguimiento, las políticas temporales, el registro causal, la comparación de campañas y el compositor. Aprovecha **Stone Soup** para el seguimiento, **NumPy y SciPy** para operaciones numéricas, **PySide6/Qt y pyqtgraph** para la interfaz y **Matplotlib** para figuras. Los esquemas SAPIENT, las bibliotecas y la cartografía tienen [autoría y condiciones propias](docs/ATTRIBUTIONS.md).

## Cómo interpretar un experimento

- **Política temporal.** El procesamiento inmediato, la agrupación de informes disponibles y los ciclos periódicos cambian cuándo se incorpora una observación. En una campaña se reutiliza la misma entrada de cada condición y semilla para todas las variantes.
- **GOSPA** mide el error del conjunto en metros con la configuración del estudio. Incluye localización, omisiones y falsas trazas. Para `p = 2` los costes se suman en m² antes de extraer la raíz cuadrada.
- **Edad de la información (AoI)** mide los segundos desde el origen del último dato incorporado para un atributo. La edad de una posición puede crecer aunque se siga publicando una predicción. Comprueba también cuántas trazas contribuyen a la media.

![Comparación de GOSPA medio por instante en la condición base para grupos de 0,52 s y ciclos de 1 s, con 100 semillas](docs/images/campaign.png)

La evaluación definitiva de Cartagena usa un [escenario de 915 s](docs/reproduction/cartagena_evaluacion_definitiva.json), cinco condiciones, las semillas 6200–6299 y seis variantes. En la condición base, la diferencia media pareada de GOSPA **ciclo de 1 s menos grupos de 0,52 s** fue de **−0,594 m** (IC del 95 % de −0,614 a −0,573 m, 100 pares). Esta comparación describe ese escenario y esa métrica.

[Resultados pareados](docs/images/paired.png) · [Reproducción desde la semilla 6200 hasta el estudio completo](docs/REPRODUCIBILIDAD.md) · [Población y ponderación](docs/EXPERIMENTS.md)

## Pruebas y construcción

En la carpeta del proyecto, instala las herramientas de desarrollo. Este ejemplo comprueba ayuda, escenarios y mapas. Consulta la [guía de validación](docs/VALIDATION.md) para ejecutar las demás pruebas.

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt -c constraints-windows.txt
.\.venv\Scripts\python.exe -m pytest -q tests/desktop/test_help_topics.py tests/editor/test_scenario_catalog.py tests/maps/test_offline_atlas.py
```

La [compilación local para Windows](docs/VALIDATION.md#local-windows-build) con PyInstaller es opcional.

## Mapa del repositorio

| Ruta | Contenido |
|---|---|
| [main.py](main.py) · [coastal_fusion/](coastal_fusion/) | Entrada de escritorio y línea de comandos, simulación, recepción, seguimiento y análisis |
| [proto/](proto/) · [sapient_msg/](sapient_msg/) | Esquemas de terceros y módulos Python generados |
| [scenarios/Examples/](scenarios/Examples/) · [profiles/](profiles/) · [assets/](assets/) | Escenarios, perfiles de sensores, mapas y avisos |
| [evaluation/](evaluation/) · [docs/reproduction/](docs/reproduction/) | Evaluador, escenario definitivo y argumentos de repetición |
| [tests/](tests/) · [validation/](validation/) · [scripts/](scripts/) | Pruebas, casos controlados y herramientas de construcción y comprobación |
| [docs/](docs/README.md) · [Notas de versión](CHANGELOG.md) | Guías y novedades |

## Alcance y autoría

**Álvaro Fernández Ciudad** · [Alferciu](https://github.com/Alferciu). Demostrador académico y experimental con fuentes simuladas. Carece de certificación para vigilancia operativa, navegación o prevención de abordajes. La interoperabilidad queda limitada al perfil ensayado. Consulta las [limitaciones](docs/LIMITATIONS.md).

## Licencia y uso comercial

**Código de consulta pública (source available).** La [licencia no comercial](LICENSE.es.md) permite el uso personal, docente y de investigación académica sin finalidad comercial, la reproducción de experimentos y la difusión gratuita de mejoras con atribución y bajo las mismas condiciones. Prevalece el texto español. [Versión inglesa](LICENSE) · [Aviso de autoría](NOTICE).

La explotación comercial, incluida la integración en productos, la I+D empresarial y los servicios comerciales, requiere autorización previa y escrita. Para solicitarla, abre una [consulta en el proyecto](https://github.com/Alferciu/coastal-fusion/issues) dirigida a **Alferciu** con una descripción general del uso. Omite datos privados o confidenciales.

Las [bibliotecas, estándares y recursos de terceros](THIRD_PARTY_NOTICES.md) conservan sus propios términos. Consulta [atribuciones](docs/ATTRIBUTIONS.md) y [créditos cartográficos](assets/maps/NOTICE.txt). La memoria académica tiene licencia independiente.
