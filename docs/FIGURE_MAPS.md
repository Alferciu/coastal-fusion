# Mapas de publicación

## Preparar una escena

1. En **Análisis → Abrir grabación…** selecciona un SQLite y pausa en el instante de interés. Abre **+ Gráfica → Mapa y escenario → Mapa de análisis**. Para añadir un mapa a las curvas de una [composición](FIGURE_COMPOSER.md), usa **+ Añadir gráfica → Mapa y escenario → Mapa de análisis** desde el compositor de esa grabación.
2. Elige primero la política y pulsa **Aplicar**. El cambio de política restablece la selección de entidades. En **Trazas** y **Objetos** puedes buscar y seleccionar varias identidades. El número de una traza pertenece a su ejecución y variante. El identificador del objeto pertenece a la referencia simulada.
3. En **Capas**, elige posiciones, referencias e historiales. En **Rastros**, prueba **Duración** de 20 s y **Paso** de 1 s para examinar un cruce. Aplica la selección. La rueda amplía la región y el arrastre desplaza la escena en el mapa de análisis. El zoom de página del compositor solo modifica la vista previa.
4. Si has partido del mapa de análisis, pulsa **Componer y exportar…**. Si estás añadiendo una escena desde el compositor, pulsa **Añadir**. Selecciona el mapa en **Gráficas incluidas**, abre **Configurar mapa…** y verifica el **Instante exacto (s)**. Usa un instante de la rejilla registrada. El lector conserva los huecos sin interpolar ni buscar la muestra más cercana.
5. Cada mapa tiene sus propias **Capas**, **Trazas**, **Objetos de referencia** e **Historial y vectores · s**. Las flechas y los botones **−** y **+** de **Encuadre local · m** ajustan la región. Confirma los cambios con **Aplicar al mapa** y espera a la nueva vista previa.
6. Para una región exacta introduce el centro este y norte, el ancho y el alto en metros del plano ENU local. Ambos ejes mantienen la misma escala. La escena muestra como mínimo esa región y puede dejar margen en un eje según el formato de la celda. La orientación es norte arriba. La escala utiliza metros o kilómetros.
7. En **Ajustar etiquetas** selecciona el elemento, escribe un nombre breve si procede y activa **Fijar centro de etiqueta**. Indica porcentajes del ancho desde la izquierda y del alto desde arriba. El alias pertenece a la figura. Los registros y los IDs originales permanecen en la fuente y el CSV. Si la etiqueta fijada rebasa el borde, acórtala, desplázala o amplía la celda.
8. Comprueba el resultado al tamaño de publicación. La colocación automática da prioridad a las etiquetas fijas, evita los marcadores y los recuadros ocupados y busca posiciones libres junto a los rastros. Si un texto no cabe o una llamada interfiere con otros elementos, consulta **Avisos**. Los símbolos muy próximos pueden coincidir. Amplía la región de interés, fija etiquetas o reparte capas en varias escenas. Revisa las posiciones manuales tras cambiar las proporciones.

En **Ajuste y símbolos** elige qué capas visibles deben determinar la región de interés. Puedes incluir posiciones estimadas, referencias, sus dos historiales, sensores, coberturas, rutas nominales, vectores, observaciones y distancias. El ajuste considera los extremos del sector de cobertura, incluidos los puntos cardinales que abarca. El **Margen por lado (%)** es una fracción de cada extensión. Si una dimensión es nula se toma como referencia la otra y si solo hay un punto se parte de 100 m. En ausencia de geometría elegida, se indica el uso del encuadre general. **Símbolos ×** y **Trayectorias ×** multiplican las dimensiones gráficas de cada escena.

## Hacer comparables varias escenas

Para comparar dos instantes o políticas, añade un segundo mapa desde **+ Añadir gráfica**. Para una ampliación independiente, deja el grupo en blanco y ajusta la región de la segunda escena en **Configurar mapa…**. **Conservar encuadre** evita que las altas y bajas muevan el centro. Desmarca la opción para volver a calcularlo con las geometrías seleccionadas.

En **Ejes y escalas**, elige el mapa activo. Escribe el mismo **Grupo de encuadre** en los paneles que quieras vincular. Los miembros comparten región, centro, desplazamiento y zoom. El dibujo ocupa el mismo ancho y alto físicos, centrado en cada celda. La leyenda y los créditos se superponen dentro del marco sin alterar la escala. Para volver a una vista independiente deja el grupo en blanco. La vinculación exige un origen ENU común documentado, incluida la altura. La existencia de identificadores iguales en dos paneles no demuestra que representen la misma entidad física.

## Leer las capas

| Capa | Dibujo y significado |
|---|---|
| Posiciones estimadas | Círculo para una estimación actualizada, círculo vacío para una candidata, círculo con punto para una predicción y aspa para una pérdida. **Estados de traza** añade el estado publicado en texto. |
| Referencia grabada | Triángulo invertido en la posición simulada registrada en el instante elegido. La referencia puede existir aunque falte la publicación. |
| Rastros | Línea continua para estimaciones y discontinua para referencias. La lectura respeta el orden temporal, los límites del ámbito y las identidades. Una pérdida, ausencia, discontinuidad de la rejilla o cambio de identidad conocido corta la polilínea. Un tramo de una sola muestra se dibuja como punto. |
| Rutas nominales | Línea de trazo y punto. Cuando consta la planificación, se evalúa el programa de movimiento completo con el modelo nativo, el paso de verdad registrado, las maniobras, altas y controles de movimiento y el ruido de proceso a cero. La ruta puede incluir instantes posteriores al elegido. Se distingue de la referencia medida o simulada y nunca rellena huecos de esta. No se generan informes, publicaciones, campañas ni reproducciones. Mantén la leyenda o identifica la ruta en el título o el pie. |
| Vectores | Flecha del mismo color que la posición. Su extremo representa la posición más la velocidad del estado por el horizonte indicado en segundos. Es una ayuda de lectura cinemática. Un vector nulo carece de flecha. |
| Observaciones | Cruz para radar, cuadrado para AIS y semirrecta de puntos para EO/IR. Entra cada informe recibido dentro de la ventana cerrada de **Recepciones** hasta el instante de la escena. El estado se consulta a ese instante. No se deduce una asociación por proximidad. |
| Sensores y cobertura | Triángulo hacia arriba para cada nodo habilitado. Los arcos y sectores muestran el alcance, el rumbo y la apertura configurados, sin garantizar detecciones. El rumbo de cobertura se mide en grados desde el norte en sentido horario. |

El intervalo histórico cerrado va desde **Desde** hasta **Hasta**. Por defecto termina en el instante del mapa y comienza una **Duración** antes del final. El muestreo en segundos conserva los extremos de cada tramo y la primera publicación disponible que alcance la separación elegida desde la última dibujada. No modifica la rejilla ni las posiciones exportadas. **Recepciones** y **Vectores** son parámetros independientes del historial.

El CSV conserva `time_s`, coordenadas ENU `x` e `y` en metros, velocidades `vx` y `vy` en m/s, `segment`, estado, identificadores, origen y, cuando procede, instante de observación y de recepción. En radar se conservan el ángulo en radianes desde el este positivo en sentido antihorario y el alcance en metros. Las posiciones radar se proyectan desde el nodo. En EO/IR las coordenadas son las del sensor y la dirección es angular, sin distancia medida. `drawn` indica si la fila se envía al dibujo según las capas y el muestreo, antes del recorte espacial. Las coordenadas ausentes se dejan vacías. Los campos específicos, como los extremos de los vectores, figuran en `extra_json`.

### Distancias y pares GOSPA

Esta capa usa [la asignación de GOSPA](POSTHOC_ANALYSIS.md) para el conjunto completo de referencias presentes y estimaciones confirmadas con los parámetros registrados y α = 2. Conserva los pares almacenados, incluidos empates. Si solo constan los estados, reconstruye la asignación y comprueba su total frente al conservado cuando está disponible. El resultado representa una correspondencia espacial de evaluación en esa publicación. La vista de detalle indica la procedencia. La receta v2 la guarda en `pair_methods` y el CSV en `method` dentro de `extra_json`. Identifica el método en el título o subtítulo al presentar reevaluaciones.

- Con varias trazas u objetos se filtran los pares válidos después de resolver el conjunto completo.
- Al elegir expresamente una traza y un objeto se mide su distancia aunque la pareja esté fuera del corte o existan mejores correspondencias. **Sin correspondencia** indica que esos dos elementos no están emparejados entre sí. **Con correspondencia** indica que están asignados entre sí. El centro del rótulo se puede fijar conservando la distancia y su interpretación. Una distancia igual al corte se considera saturada. Las candidatas no forman parte del conjunto confirmado.
- El segmento punteado une los dos estados. La etiqueta da la distancia euclídea en metros, antes del recorte y de la potencia. El CSV conserva el valor completo, el estado, la procedencia de la asignación, los tamaños de las poblaciones y los parámetros en filas `pair`. El redondeo de presentación nunca decide un emparejamiento.

## Cartografía, formato y atribuciones

La cartografía opcional lee el atlas local, consulta una región WGS84 y proyecta las geometrías al mismo plano ENU que las publicaciones. El nivel de detalle depende de la extensión física. Si una consulta excede la capacidad del atlas, se prueba un nivel más general y se pide una región menor si continuase incompleta. Sin origen documentado se conservan las posiciones locales. Las regiones sin cobertura pueden carecer de fondo. Los límites de puerto son contornos administrativos y la capa terrestre general tiene menor detalle que las líneas de costa.

La prueba, el PDF, el SVG y el PNG utilizan el mismo dibujo nativo. Líneas, polígonos, textos y símbolos se envían como geometría a los dispositivos vectoriales. El recorte de segmentos se hace antes de pintarlos. El PNG se genera a la densidad solicitada. El CSV contiene los datos de las escenas, sin redistribuir la geometría del atlas. La receta guarda la selección, tiempo, capas, historial, encuadre, etiquetas y huellas de las fuentes y del atlas utilizado.

Con fondo cartográfico conserva los créditos visibles, incluso al ocultar los textos de procedencia del estudio. Los [avisos de reutilización](../assets/maps/NOTICE.txt) detallan fuentes, transformaciones, cobertura y licencias. Al publicar la figura incorpora los créditos desarrollados y enlaces pertinentes en el pie o en la sección de fuentes.

- Obra derivada de IGR_HIDROGRAFIA v1 2023 y de IGR-RT 2026, IGN/[SCNE](https://www.scne.es/tablaProductos.php), [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Costa continental portuguesa de la [Direção-Geral do Território](https://www.dgterritorio.gov.pt/dados-abertos), CC BY 4.0. El producto selecciona, simplifica, recorta y proyecta geometrías.
- Relleno terrestre general de [Natural Earth](https://www.naturalearthdata.com/about/terms-of-use/), dominio público, escala 1 a 10 millones.
- Estructuras de Lisboa, cuando se usan, © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright), [ODbL 1.0](https://opendatacommons.org/licenses/odbl/1-0/). El subconjunto derivado se distribuye por separado en [GeoJSON comprimido](../assets/maps/lisbon_structures.geojson.gz).

Estas capas ofrecen contexto visual para la simulación. Quedan fuera de los cálculos científicos y carecen de validez para navegación.
