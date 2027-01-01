# Figuras y recetas de publicación

## Cómo conservar y volver a generar una figura

1. En el compositor, revisa la ventana, los paneles y el tamaño físico. Elige la letra, el grosor y la densidad de marcas para ese tamaño final. El nivel de zoom de la vista previa solo afecta a la pantalla.
2. En **Exportación**, selecciona un formato de imagen por operación y, si procede, **Incluir datos en CSV** e **Incluir JSON editable al exportar**. Elige una carpeta y un nombre libre al pulsar el botón de exportación. Con `cruce` puedes guardar `cruce.pdf`, `cruce.csv` y `cruce.json` juntos. Para conseguir también SVG o PNG, repite la exportación con el otro formato y un nombre distinto. Para exportar únicamente la tabla elige **CSV · solo datos** y desactiva el JSON.
3. Conserva el JSON con los demás archivos. Para continuar el trabajo más adelante también se puede guardar solo la receta. Esta opción mantiene los formatos preferidos para la próxima exportación.
4. Conserva las fuentes originales. Para una grabación se necesita el fichero SQLite cerrado y, si formaba parte de su identidad, su registro WAL. Para resultados agregados se necesitan el CSV de series y su resumen JSON originales. Si usaste capturas compactas o una campaña con estados, conserva los CFC y SQLite necesarios y la estructura del lote. Los datos geográficos se leen del atlas local cuando se incluye esa capa.
5. Abre la receta para recuperar la composición. Si has movido una fuente, indica su nueva ubicación cuando se solicite. La aplicación comprueba la huella, repite la consulta sobre las fuentes verificadas y contrasta sus resultados antes de aceptar la vista previa. El CSV que acompaña a la figura es una tabla de comprobación. La regeneración requiere las fuentes de la consulta.
6. Para crear una nueva versión de la figura, cambia el nombre base o la carpeta. Si ya existe cualquiera de los ficheros que se van a escribir, se rechaza la operación.

Para insertar el PDF en LaTeX con su tamaño original se puede usar `\includegraphics{cruce.pdf}` con el paquete `graphicx`. Si se fuerza otra anchura, los textos y los trazos cambian de tamaño con la figura. Cuida la anchura disponible al escoger las dimensiones en el compositor.

## Formatos gráficos

El modelo de la figura utiliza milímetros para el lienzo, los márgenes y las separaciones. Un punto tipográfico corresponde a 1/72 de pulgada. La vista previa y los controladores de salida comparten el dibujo nativo en décimas de punto. La resolución del escritorio, el tema de los controles y la posición de las ventanas quedan fuera de ese modelo.

| Formato | Geometría y contenido | Condiciones de uso |
| --- | --- | --- |
| PDF | Una página vectorial. El controlador corrige el redondeo de Qt a puntos enteros en `MediaBox` y `TrimBox`, con seis decimales en puntos. Conserva los desplazamientos de objetos. | Recomendado para impresión e inserción en LaTeX. Qt puede incrustar subconjuntos de fuentes si su licencia y formato lo permiten. Si la estructura de la página de Qt resulta incompatible con la corrección, falla la exportación. |
| SVG | SVG 1.1 con anchura y altura en milímetros, `viewBox` en décimas de punto, trazados y textos editables. | El lector necesita las fuentes. La sustitución tipográfica, el suavizado y el tratamiento de transparencias pueden variar. El dibujo recorta geometrías explícitamente donde el generador SVG de Qt carece de recorte. |
| PNG | Imagen RGB con dimensiones enteras `round(mm / 25.4 * dpi)` por eje. La densidad física se guarda en píxeles por metro mediante `round(dpi / 0.0254)`. | Por defecto, 300 ppp en una composición nueva. La receta conserva el campo `dpi`. La interfaz unificada no ofrece un selector de densidad. El redondeo al píxel y al píxel por metro es inevitable. El búfer necesita aproximadamente cuatro bytes por píxel antes de comprimir. |

Los 720 puntos de dibujo por pulgada definen la malla lógica de trabajo vectorial. La resolución elegida para PNG solo se aplica a la imagen. Se pueden reproducir los datos y la composición sin obtener ficheros idénticos byte a byte. Entre equipos o versiones de Qt pueden variar tipografías, metadatos de creación, compresión y representación de glifos.

En los mapas, la región de interés registra centro este, centro norte, anchura y altura en metros del sistema ENU local. La receta guarda por separado el encuadre efectivo solicitado y la extensión calculada a partir de las posiciones. Las etiquetas fijadas utilizan fracciones del marco desde su esquina superior izquierda. La cartografía local conserva los créditos aplicables. Hay que mantenerlos al incorporar el dibujo a otra obra. Véanse las [condiciones de la cartografía local](LOCAL_GEOGRAPHY.md).

## Receta JSON, esquema 2

La receta guarda la composición, las consultas y las referencias a los datos que permiten volver a generar la figura. Conserva junto al JSON las fuentes de datos utilizadas.

Un panel de campaña lleva en `experiment` la consulta sin repetir los ámbitos, la configuración gráfica, el algoritmo y la convención de cuantiles y bigotes. Los ámbitos efectivos están en `panel.query.scopes`. Las listas de rótulos, el orden, la serie destacada y la dispersión pertenecen a la vista. Los comprobantes conservan huellas independientes de resúmenes, observaciones y exclusiones. Una edición puramente gráfica conserva la reducción, tras verificar la revisión de los orígenes.

El fichero es un objeto JSON UTF-8. El lector valida las clases de valores previstas por la aplicación y rechaza campos duplicados, versiones incompatibles y tipos inesperados en la configuración. Las rutas de fuentes son indicaciones de búsqueda. Pueden contener `..` para llegar a una carpeta vecina. En otra unidad de Windows se guarda únicamente el nombre. Conviene revisar la procedencia de las recetas que se abran y la información compartida, incluidas las rutas relativas, los identificadores y las anotaciones. Las huellas detectan diferencias de contenido y carecen de valor de firma de autor.

| Campo | Significado |
| --- | --- |
| `schema`, `version`, `software` | Identificador `coastal-fusion/figure`, entero `2` y versión de Coastal Fusion que generó el archivo. |
| `figure` | Especificación editable de la composición. Incluye `tiles` en orden, `style`, `width`, `height`, `dpi`, `formats`, `language`, títulos, letras, procedencia, columnas, pesos de filas y columnas, margen y separación. Una lista de pesos vacía da partes iguales. |
| `sources[]` | Grabaciones (`recording`), lotes (`batch`), compactos (`compact`) y enlaces verificados (`aligned`). La huella identifica el contenido. En los enlaces se conservan ambos padres y el ámbito del lote. Los demás incluyen rutas de búsqueda y ámbitos con escenario, condición, variante, política, ejecución y semilla cuando constan. |
| `panels[]` | Comprobantes de los datos, en el mismo orden que `figure.tiles`. Se recalculan al abrir la receta. |
| `files` | Una entrada por extensión exportada con `name`, `bytes` y `sha256`. Añade el número de páginas PDF, el área SVG, los píxeles y la densidad PNG o el número de filas CSV según corresponda. Al guardar solo la receta se escribe `{}`. |

Cada elemento de `figure.tiles` conserva la especificación del panel, la ventana visible `window`, los grupos de enlace de escalas, reloj, formato temporal, título, leyenda, extensión en columnas y anotaciones. La opción `relative` afecta al eje. Las posiciones temporales de la evidencia siguen en segundos lógicos. Una anotación de acontecimiento incluye el evento de origen. Las anotaciones manuales conservan su clase, posición, desplazamiento y bloqueo. En los mapas, `map` guarda la ejecución y el instante, selección, capas, encuadre, historial, frecuencia, escala de vectores, etiquetas y alias.

En una gráfica, `panel.query` incluye el intervalo de cálculo, ámbitos, población, filtros, selección de entidades y atributos, métrica, parámetros GOSPA, modo, estadísticos, percentiles y ponderación. Para los filtros de miembros, `null` representa la selección abierta y una lista explícita conserva las identidades elegidas. `panel.style`, `overrides`, `hidden`, `highlighted` y `context_only` permiten cambiar la representación sin modificar el universo de cálculo. Los tipos de referencia son [Figure, Tile y Publication](../coastal_fusion/figure_models.py), [PanelSpec y StudySpec](../coastal_fusion/study_models.py) y [MapSpec](../coastal_fusion/figure_map.py).

### Identidad y regeneración

- La grabación cerrada se identifica mediante SHA-256 de sus bytes. Si hay un WAL no vacío, se calcula SHA-256 sobre el prefijo ASCII `sqlite-wal-v1` seguido de los dos resúmenes binarios, primero el principal y después el WAL.
- La identidad del lote es SHA-256 de la concatenación ASCII de los dos resúmenes SHA-256 hexadecimales en minúsculas, primero el CSV de series y después el JSON resumen. Hasta un cambio de espacios en el resumen altera la identidad.
- Cada serie registra clave, clase, unidad, entidad, atributo, parámetros, ámbito, indicador de referencia, carácter de intervalo y número de puntos. Las huellas de `x`, `y`, `low`, `high` y `details` cubren las secuencias disponibles en orden, incluidos huecos y tiempos repetidos. `supports` conserva una sola copia de cada secuencia compartida de denominadores. Se conservan además los parámetros originales, huellas de poblaciones y acontecimientos y, cuando existen, los relojes de los informes.
- Una escena conserva el origen, `fit`, huella del atlas, créditos, número y huella de las filas de evidencia. Para la comprobación de secuencias se usa JSON compacto UTF-8, sin escape ASCII innecesario, claves ordenadas y sin valores no finitos. Las huellas incrementales de filas llevan un salto LF después de cada fila.
- Al detectar cambios en fuentes, ámbitos, resultados o cartografía se interrumpe la restauración. Se puede localizar una copia idéntica en otra carpeta. La regeneración es local y puede necesitar repetir la lectura y validación de un lote grande.

## CSV de comprobación

En un panel de campaña, `row` distingue resúmenes (`aggregate`), unidades estadísticas (`observation`) y exclusiones (`excluded`). El grupo es local al panel. `extra_json` contiene la fila completa, incluidos soportes, datos de las parejas cuando proceda, niveles de percentiles y resultados en unidades originales. Las proporciones se exportan como fracciones aunque aparezcan en porcentaje. En **Componentes (barras)** se apilan las medias de los costes elegidos en sus unidades originales. Solo una receta de proporciones (`share`) expresa alturas relativas dividiendo los costes por su suma cuando esta es positiva. Una banda se comprueba por sus extremos y su nivel. Una gráfica de cajas incluye las observaciones que permiten reconstruir los bigotes. Los redondeos gráficos no se aplican al CSV. Véanse [métodos y poblaciones](EXPERIMENTS.md).

Formato largo, UTF-8 con marca de orden de bytes, separador coma, fin de fila CRLF y punto decimal. Se conservan las cifras necesarias para recuperar el valor numérico original. En una hoja de cálculo importa los identificadores y textos como texto y selecciona correctamente el separador decimal. Una celda vacía puede indicar ausencia o campo inaplicable. El cero es un dato y se escribe como número.

- `panel` y `series_id` empiezan en 1 y remiten respectivamente a `panels` y a `panels[].series` del JSON. El segundo es local al panel y queda vacío en filas de contexto. Usa estas claves junto a `source`, ámbito, entidad y atributo para identificar la evidencia, aunque coincidan etiquetas.
- `metric`, `weighting`, `kind`, `unit`, `c_m`, `p`, `alpha` y `reference` describen la magnitud y el cálculo cuando son aplicables. Los valores conservan las unidades científicas de la serie aunque la publicación convierta segundos a minutos o proporciones a porcentajes.
- `visible`, `highlighted` e `in_window` se registran por separado. El archivo incluye las series preparadas, también las ocultas y las muestras fuera de la ventana visible que pertenecen a la consulta. En modo exclusivamente agregado se exportan los estadísticos calculados y su soporte disponible. Para obtener también las curvas individuales elige el modo combinado.
- `value` conserva la ordenada. En bandas de percentiles e intervalos de confianza recoge la media y `low`, `high` delimitan la banda. `missing=1` indica que falta el valor o al menos un extremo requerido. Por ejemplo, puede conocerse la media con una única semilla válida y faltar el intervalo de confianza.
- `n` y `potential` guardan el soporte válido y potencial del estadístico cuando se conoce. La unidad de ponderación de la consulta determina si se cuentan entidades, publicaciones o semillas. Las filas de población dan el detalle adicional por ámbito y publicación. Consulta el [contrato de análisis](ANALYSIS_CONTRACT.md) y el [espacio de trabajo](STUDY_WORKSPACE.md) antes de combinar recuentos.

| `row` | Lectura |
| --- | --- |
| `sample` | Muestra individual o recuento en `time_s`. |
| `statistic` | Resultado agregado en un instante, con el soporte que aporta la consulta. |
| `interval` | Una reducción sobre `interval_start_s` a `interval_end_s`. Los dos extremos del trazo horizontal se representan en una sola fila. |
| `gap` | Separación gráfica antes del siguiente punto tras una discontinuidad. Se mantiene la ordenación original. |
| `reconstruction` | Nudo de una evolución temporal reconstruida. Un salto puede tener dos valores con el mismo tiempo. |
| `population` | Miembros seleccionados, presentes, elegibles, contribuyentes, ausentes, sin atributo, excluidos o sin correspondencia según la evidencia. Las listas de identificadores se codifican como JSON. |
| `event` | Acontecimiento de una cronología. Su clase da el significado de `time_s`. Puede incluir informe, traza, decisión y trazas públicas. Los intervalos planificados llevan `status=scheduled`, inicio y fin en segundos. En ellos `in_window` indica intersección con la ventana visible. |
| `map` | Estado, referencia, historial, observación, sensor o contexto de la escena. `x`, `y` en metros ENU y `vx`, `vy` en m/s cuando existen. Se conservan también origen, segmento, tiempos de observación y recepción, magnitudes angulares y campos adicionales en `extra_json`. |

En un historial, `drawn` distingue las posiciones elegidas para el trazo de las conservadas para comprobación. El recorte por el encuadre se aplica después. Hay que respetar `segment`, la entidad y la clase de historial para evitar unir trayectorias discontinuas. La tabla describe las evidencias del mapa, mientras que los trazados geográficos provienen del atlas indicado en la receta.

## Escritura, cancelación y límites

En Windows, un PDF de al menos 40 000 muestras se dibuja en un proceso auxiliar para aislar la memoria del motor gráfico. Ese umbral solo elige dónde se dibuja. Se conservan las muestras y el mismo procedimiento vectorial. Si el proceso termina con error o se cancela la tarea, la exportación se interrumpe antes de publicar el conjunto. En el escritorio de Windows el proceso auxiliar utiliza el catálogo de fuentes instalado. Una invocación desde un proceso de tipo `daemon` o desde la plataforma de pruebas `offscreen` de Windows con una fuente personalizada conserva el motor en el propio proceso. Esto permite utilizar también tipografías registradas únicamente en esa sesión.

La exportación se ejecuta en el trabajador que posee las fuentes. Se comprueban las revisiones y huellas, se escribe en una carpeta temporal del mismo destino, se validan los archivos y se sincronizan antes de publicarlos. El destino de cada archivo se obtiene con una operación que falla si ya existe. En Windows se usa cambio de nombre y en sistemas POSIX se requieren enlaces físicos dentro del mismo sistema de archivos. El JSON se publica al final.

Se puede cancelar hasta el inicio de la publicación definitiva. Las llamadas nativas, como la compresión de una imagen, pueden retrasar la respuesta hasta el siguiente punto de control. Si se detecta un fallo al publicar, se retiran los archivos propios ya publicados y se preservan los ajenos. El sistema de archivos garantiza la operación individual. Un corte de energía o un cambio de permisos puede dejar archivos parciales. Antes de dar por completo un conjunto revisa que exista su JSON y que coincidan los tamaños y huellas anotados en `files`.
