# Gráficas de una grabación

## Abrir y comparar

1. En **Análisis → Abrir grabación…**, elige el SQLite. Cuando la grabación lo permite, se abren GOSPA total y edad media de la posición conjunta. El transporte superior recorre las publicaciones guardadas.
2. Pulsa la cabecera de una gráfica. En el lateral, **Gráfica** elige la familia y la magnitud. En **Selección de datos**, abre los grupos pertinentes y marca las políticas, trazas, objetos o fuentes que quieras estudiar. La clave de una traza incluye la ejecución. Para seguir el mismo objeto entre variantes, usa su identificador de referencia.
3. En listas largas, busca por identificador o nombre. **Solo seleccionadas** combina las marcas con el texto buscado. Las acciones masivas se aplican al conjunto que indican. Al plegar un grupo o borrar el texto de búsqueda se conservan las marcas.
4. Si necesitas acotar el cálculo, abre **Intervalo temporal**. Ambos extremos se incluyen. Admite segundos decimales y minutos y segundos, por ejemplo `81,5` y `01:21,5`. **Todo el intervalo** borra ambos límites.
5. Pulsa **Aplicar**. Mientras haya cambios pendientes, la gráfica muestra la última consulta completada. Cada panel conserva su propio borrador. Para comparar con otra configuración, usa **⋯ → Duplicar** y modifica la copia. **+ Gráfica** ofrece las familias admitidas por la fuente. **Añadir** confirma una gráfica nueva.

Las [campañas](CAMPAIGN_ANALYSIS.md) tienen su propio selector de condiciones, políticas y semillas. Una media entre trazas en una publicación y una media entre semillas responden a preguntas distintas.

## Qué representa cada gráfica

| Familia | Lectura |
|---|---|
| GOSPA | **Total** muestra los valores registrados. **Componentes** permite elegir localización, omisiones y falsas trazas. Con orden 2 los costes en m² suman el cuadrado de GOSPA en m. |
| Edad de la información (AoI) | Elige el atributo y la población. **Por traza estimada** incluye inicialmente las confirmadas aún publicadas. **Por objeto de referencia** sigue la pareja de cada publicación. **Publicación original** consulta la media archivada. Para las poblaciones individuales puedes activar las curvas, la media o ambas. |
| Disponibilidad y recuentos | Cada publicación aporta un recuento de edades válidas o una fracción según la magnitud. La disponibilidad divide por los miembros elegibles. La cobertura de objetos cuenta los emparejados entre las referencias elegibles. Un cociente con denominador vacío queda sin definir. |
| Cronología de eventos | Separa observación, recepción, incorporación, rechazo y publicación. Elige un identificador de informe para contrastar su tratamiento entre políticas. Los eventos cercanos se apilan sin cambiar su instante. |
| Análisis por objeto | **Contribución al error** conserva las parejas y separa las falsas residuales. En **GOSPA por selección de objetos** se incluyen los objetos **marcados**. La aplicación retira los desmarcados y sus parejas válidas, mantiene las falsas residuales y resuelve de nuevo la asignación. Activa **GOSPA del conjunto completo** y **GOSPA de la selección** para compararlos. |
| Sensibilidad de GOSPA | En **GOSPA según la distancia de corte** marca las distancias en metros que quieras comparar. Se mantienen el orden y α de la configuración común. La evaluación en el corte original también se recalcula. |

En una media por traza en un instante, cada traza seleccionada, elegible y con edad disponible pesa lo mismo. Una edad de cero es válida. Una edad ausente queda fuera de la media. Si falta toda la población, la media queda sin definir y el recuento de contribuyentes de una publicación válida puede valer cero. Activa **Mostrar contribuyentes** para ver ese recuento en un panel vinculado. El escalón solo enlaza publicaciones adyacentes. La consulta entre ellas sigue distinguiendo un instante sin muestra.

Para examinar la AoI entre publicaciones, selecciona **Por traza estimada**, **Series individuales** y **Reconstruir entre publicaciones**. Se necesitan orígenes, incorporaciones y continuidad de historial. Con varias trazas de una ejecución se reconstruye la media de las contribuyentes por atributo. Los vértices del dibujo no añaden muestras al cálculo.

En la cronología, **Pendiente** requiere una recepción previa y una decisión registrada posterior. **Incorporado y publicado** requiere una publicación con el identificador de ese informe en la traza desde su incorporación. La línea discontinua une ambas marcas. Los cuadrados atenuados indican publicaciones sin vínculo acreditado con el informe. Un historial limitado puede dejar ese vínculo sin confirmar.

## Consultar y organizar

- Al pasar el puntero por las gráficas, la barra inferior muestra el instante y sus valores. Cerca de una muestra el cursor se ajusta al dato. Entre publicaciones aparece **Sin muestra en este instante**. Pulsa para detener la reproducción e ir a la publicación más reciente hasta ese instante. Si el cursor precede a la primera, se elige esta. Al retirar el puntero vuelve la lectura del reproductor.
- La rueda amplía la vista y el arrastre desplaza el tiempo. **Ajustar** encuadra los datos útiles de los paneles vinculados o los límites de cálculo explícitos. **⋯ → Ver toda la grabación** muestra la duración completa. En **Configuración** puedes cambiar entre **Tiempo (s)** y **Tiempo (mm:ss)** o vincular los ejes. **⋯ → Vincular tiempo** cambia el enlace de una sola gráfica.
- Si el registro confirma el cierre de la simulación y el seguimiento continuó, una marca señala la última referencia. Las edades de las trazas conservadas pueden seguir creciendo después. La ausencia de una referencia en un instante aislado y la ausencia de evaluación con referencia disponible se indican por separado.
- **Series** abre la lista de visibilidad y resaltado de la gráfica activa. El ojo controla el dibujo y la estrella destaca la serie. Para retirarla de una media desmárcala en **Selección de datos** y pulsa **Aplicar**. En **Apariencia** puedes cambiar el título, la cuadrícula, la leyenda y las marcas de publicación. Si hay un plan temporal común, **Sombrear interrupciones previstas** indica periodos de interrupción programada de una o varias fuentes.
- Arrastra la cabecera para reordenar o usa **⋯ → Subir** y **Bajar**. Los separadores ajustan el tamaño. El signo menos pliega la gráfica, el cuadrado la maximiza o restaura y **⋯ → Eliminar panel** la quita. **Configuración → Mostrar u ocultar lateral** recupera el editor.
- **⋯ → Información de la gráfica** detalla la consulta. **Tablas** da acceso a las tablas de la grabación. **+ Gráfica → Mapa y escenario → Mapa de análisis** muestra las posiciones y **Programa del escenario** lleva la planificación disponible al compositor.

## Preparar figuras y conservarlas

Aplica los cambios y pulsa **Componer y exportar…** para reunir las gráficas con sus ventanas visibles. **⋯ → Añadir a figura…** prepara una composición con la gráfica elegida. En el compositor, **+ Añadir gráfica** reutiliza la fuente y **Guardar configuración…** conserva el diseño en JSON. Consulta la [guía del compositor](FIGURE_COMPOSER.md), las [capas cartográficas](FIGURE_MAPS.md) y los [formatos y recetas](FIGURE_FORMATS.md).

## Integración

`StudySpec` describe la consulta. `PanelData`, `Series` y `Event` conservan la proyección sin depender de Qt. `PanelSpec` añade el estado visual y las claves de estilo. `rc_study` utiliza la cola de lectura de la fuente y descarta respuestas de consultas que se han sustituido. La memoria necesaria depende de la selección. Los problemas de asignación grandes pueden requerir tiempo adicional. La cancelación es cooperativa. Los controles de estudio dejan intacta la evidencia.

Consulta [las API post hoc](POSTHOC_ANALYSIS.md) y [el contrato científico](ANALYSIS_CONTRACT.md) para interpretar los métodos y los requisitos de cada origen.
