# Primer recorrido por Coastal Fusion 0.6.6

[English](QUICK_START.md)

**Windows x64.** [Prepara el entorno de Python](../README.md#ejecutar-desde-las-fuentes) y abre `run_app.bat` en la carpeta del proyecto. En **Configuración → Idioma** puedes elegir español. **F1** abre la ayuda y **Ctrl+F** busca dentro de ella. Los escenarios incluidos y la cartografía funcionan sin conexión a Internet.

En la configuración de presentación puedes elegir **WGS84**, **ENU local** o **UTM**.

### Elige un recorrido

| Si tienes… | Empieza aquí | Qué podrás comprobar |
|---|---|---|
| Solo el programa | [A. Simulación](#a-abrir-un-escenario-y-ejecutar-la-simulación) | Generar tu propia grabación y examinar las trazas en directo. |
| El ZIP opcional `CoastalFusion-0.6.6-Cartagena-6200.zip` | [D. Grabación](#d-abrir-la-grabación) | Ver los informes del auxiliar, los rastros del cruce y dos gráficas. |
| El ZIP opcional `CoastalFusion-0.6.6-examples-cfc.zip` | [F. Comparación](#f-comparar-políticas-en-una-campaña) | Comparar dos semillas y varias políticas sin ejecutar un lote. |
| Gráficas abiertas | [G. Composición](#g-componer-una-figura-con-mapa-y-gráficas) y [H. Guardado](#h-guardar-y-volver-a-abrir-la-figura) | Añadir una flecha, insertar un mapa de una grabación y recuperar el diseño. |

Extrae también el ZIP de ejemplos que vayas a utilizar. Conserva los archivos extraídos para volver a abrir las figuras.

### Qué Cartagena elegir

| Escenario | Duración | Uso |
|---|---:|---|
| `cartagena_demonstration.json` | 180 s | Demostración instalada de seis embarcaciones, semilla 42. |
| `cartagena_evaluacion_integral.json` | 290 s | Ejercicio instalado de cuatro embarcaciones, semilla 6017. Se usa en A–C. |
| `cartagena_evaluacion_definitiva.json` | 915 s | Escenario del estudio experimental. La grabación de la condición base con semilla 6200 y los compactos de 6201 y 6202 proceden de este escenario. |

Cambiar solo la semilla de un ejemplo corto mantiene su duración y sus rutas. Para consultar los episodios de la evaluación definitiva basta con abrir la grabación de 6200. El JSON del escenario por sí solo describe el plan del ejercicio.

## A. Abrir un escenario y ejecutar la simulación

1. Con la recepción y la simulación detenidas, entra en **Simulador**. Elige **Cartagena · evaluación integral**. Si falta en la lista, usa **Abrir otro escenario…** y busca `scenarios/Examples/cartagena_evaluacion_integral.json` en la carpeta del proyecto.
2. Mantén la duración definida y desactiva la repetición. Activa **Modo pruebas** y elige **2×** para tener tiempo de inspeccionar la escena. El reloj avanza en tiempo simulado. No es necesario guardar el escenario.
3. En **Consola de vigilancia**, si quieres fijar la política, abre **Configuración → Configuración avanzada de la Consola…**. Elige **Por grupos disponibles** con 0,52 s de espera. Pulsa **Activar recepción**.
4. Vuelve al **Simulador** y pulsa **Iniciar**. Comprueba que avanza el tiempo. En modo pruebas la grabación comienza con el ejercicio.

## B. Seguir las embarcaciones desde la Consola

Vuelve a **Consola de vigilancia**. Observa los informes de las fuentes y espera varias publicaciones. Usa **A** en el mapa para ajustar la vista. Activa **Mostrar realidad simulada** para contrastar las posiciones calculadas con las de los objetos de referencia. Esta capa solo cambia la presentación.

En una publicación puede haber candidatas y trazas confirmadas. Una traza en predicción o en LOST todavía puede tener una posición publicada. Pulsa **F6** para pausar el experimento cuando veas una traza que quieras inspeccionar.

## C. Inspeccionar una traza y sus informes

1. Selecciona una traza en el mapa. En **Inspector → Resumen**, anota su identificador, estado y edad de posición. Compara esa edad con la de identidad AIS o de clasificación EO/IR si están disponibles.
2. En **Informes**, abre una fila con doble clic o Intro. Revisa **Observación** (medida), **Recepción** (llegada completa) e **Incorporación** (uso por el seguimiento si se acepta). **Ver mensaje original…** permite consultar el contenido SAPIENT cuando está disponible.
3. Reanuda con **F6**. Deja terminar el escenario y pulsa **Detener recepción** en la Consola. Espera al cierre de la grabación y al guardado de GOSPA. Detener solo la emisión deja activo el mantenimiento de las trazas.

## D. Abrir la grabación

En **Análisis → Abrir grabación…**, elige el `.sqlite` cerrado del ejercicio. En una copia independiente, la ruta predeterminada es `CoastalFusion-data/recordings/Individuales` dentro de la carpeta del proyecto. Comprueba la carpeta activa en **Configuración → Grabaciones y almacenamiento…** si has elegido otra ubicación.

Si usas el ejemplo de 6200, elige el `.sqlite` que acabas de extraer. En pantallas estrechas los botones de apertura se abrevian a **Grabación…**, **Compacta…**, **Campaña…** y **Figura…**. Usa el deslizador para situarte en una publicación con varias trazas, por ejemplo cerca de **01:00**. Deja la reproducción en pausa. **Tablas** permite contrastar los informes y eventos guardados. Un informe recibido puede seguir pendiente de incorporación.

| Quiero… | Opción en Análisis | Archivo |
|---|---|---|
| Ver mapas, informes y cronologías de una ejecución | **Abrir grabación…** | SQLite completo |
| Analizar estados publicados sin mensajes originales | **Abrir captura compacta…** | Un `.cfc` en la vista de campaña |
| Comparar las series publicadas, incluidas las ejecuciones sin estados | **Abrir campaña… → Resultados agregados…** | Uno o varios `campaign-summary.json`, cada uno junto a su `series.csv` |
| Recalcular asignaciones con las posiciones guardadas | **Abrir campaña… → Estados conservados…** | Un manifiesto y sus SQLite o CFC. Solo entran ejecuciones con estados |
| Elegir capturas concretas | **Abrir campaña… → Comparar capturas…** | Archivos SQLite o CFC compatibles, sin repetir la misma ejecución |

## E. Representar GOSPA y edad de la información

Si ya aparecen las gráficas, usa **⋯ → Configurar** en cada cabecera y confirma con **Aplicar**. Para una nueva, usa **+ Gráfica** y confirma con **Añadir**.

1. Elige **GOSPA → Evolución temporal de GOSPA**. Marca la política disponible y deja el intervalo completo. La curva mide en metros la diferencia entre el conjunto de referencias y el de estimaciones confirmadas. Una publicación sin referencia disponible queda sin evaluar.
2. Elige **Edad de la información (AoI) → Evolución temporal de AoI**. Selecciona **Posición conjunta** y **Por traza estimada**. En **Selección de datos**, conserva las trazas con los estados predeterminados. En **Representación**, activa **Media de seleccionadas** y, si quieres identificar las aportaciones, **Series individuales** y **Mostrar contribuyentes**.
3. Compara ambas curvas en el instante elegido. La AoI se mide en segundos desde la observación. Puede bajar al salir una traza antigua de la media. Revisa el recuento antes de atribuir el descenso a una actualización.

**Para profundizar.** Con una traza y un atributo, activa **Reconstruir entre publicaciones** si hay historial suficiente. La línea cambia al incorporarse un nuevo origen de medida. Los puntos publicados conservan sus valores y su peso. Para analizar un rechazo o una caducidad, abre **+ Gráfica → Cronología** y elige **Procesamiento de informes** o **Ciclo de vida de las trazas**.

**Comprobación opcional con 6200.** Selecciona Grupos disponibles con espera de 0,52 s. Crea una gráfica de AoI individual para **TR002**, el auxiliar en convoy, con **Clasificación EO/IR** y un intervalo de 55 a 62 s. A los 59 s la última observación incorporada es la de 51 s y la edad publicada vale 8 s. La medida de 58 s se recibe a los 58,746 s y se incorpora a los 59,266 s, redondeando a milisegundos. La siguiente publicación, a los 60 s, muestra **2 s** de edad. Es una renovación de la evidencia de clase. Puedes señalar este punto con la flecha de G.

## F. Comparar políticas en una campaña

### Comparar dos compactos sin ejecutar un lote

1. En **Análisis → Abrir campaña… → Comparar capturas…**, selecciona juntos los dos `.cfc` de 6201 y 6202. Para explorar solo uno puedes usar **Abrir captura compacta…**.
2. Elige **+ Gráfica → GOSPA → Evolución temporal**. En **Selección de datos**, marca las dos semillas de la condición base, Inmediato y Grupos disponibles. Prueba también los ciclos de 1, 2, 5 y 10 s. En **Representación**, activa **Media** y **Semillas individuales**. Pulsa **Aplicar**.
3. Prueba **+ Gráfica → Edad de la información (AoI) → Evolución temporal**. Compara los valores de posición con **Contribuyentes** y **Disponibilidad**. Consulta **⋯ → Información de la gráfica** para ver estadísticos, observaciones y exclusiones.

Los dos compactos permiten reevaluar cortes y subconjuntos con sus posiciones publicadas. El promedio por instante da igual peso a cada semilla con dato. Estas dos ejecuciones de una sola condición sirven para practicar. Para estudiar los informes entre publicaciones necesitas un SQLite completo. Para obtener resultados de las 100 semillas necesitas las series de esa campaña.

### Preparar un lote propio, opcional

El siguiente plan usa el escenario de objetivo rápido, de 60 s. Si ya tienes un lote, abre **Análisis → Abrir campaña… → Resultados agregados…**, selecciona `campaign-summary.json` y aplica los pasos 2 y 3 anteriores a las semillas del lote.

1. En **Herramientas → Campaña experimental…**, elige **Nuevo lote** y una carpeta de destino que todavía no exista. En **Escenario JSON** selecciona `fast_target_demonstration.json` en la carpeta de ejemplos.
2. En **Selección de semillas**, escribe `41:42`. Conserva `baseline` y añade **Ruido radar ×** con factor `2` mediante **Añadir condición**. Mantén los ciclos `1 2 5 10`, espera `0.52` y velocidad de captura `10`.
3. Elige **Estados compactos por publicación** y escribe `41` en **Semillas completas (todas las condiciones)**. **Comprobar plan** debe indicar cuatro capturas, seis variantes por captura, dos grabaciones completas y dos compactas. La comprobación se limita al plan. Si deseas producir el ejemplo, pulsa **Ejecutar lote**, confirma y espera a que termine. Conserva la carpeta entera.

### Qué conserva cada perfil del lote

| Perfil | Qué queda al terminar | Para qué sirve |
|---|---|---|
| **Series y resúmenes** | Manifiesto y series de resultados | Comparar las métricas publicadas. Las series por sí solas carecen de las posiciones necesarias para cambiar el corte. |
| **Estados compactos por publicación** | Además, un `.cfc` por captura compacta | Consultar posiciones, edades y parejas en los instantes publicados y reevaluar la asignación. |
| **SQLite completo** | Además de las series, una grabación completa por captura | Reproducir el mapa, inspeccionar informes y reconstruir la evolución entre publicaciones cuando exista el historial. |

Con los dos primeros perfiles puedes conservar excepciones en SQLite. En el plan de arriba, la semilla 41 queda completa en ambas condiciones y la 42 en compacto. **Estados conservados…** reúne los estados de ambas. Si hubieras elegido **Series y resúmenes** con la misma excepción, solo la 41 tendría posiciones. **Resultados agregados…** seguiría incluyendo ambas semillas. Conserva la estructura de carpetas. Dos copias de una captura cuentan como una sola ejecución independiente.

### Dos preguntas para las gráficas de campaña

Para cuantificar la diferencia, elige **+ Gráfica → GOSPA → Diferencias pareadas**. Fija **Inmediato** como **Política de referencia** y Grupos disponibles en **Políticas comparadas**. Se resta la referencia a la evaluada en los instantes válidos comunes de cada captura. Se promedia primero dentro de cada par y después entre semillas de la misma condición. Un signo negativo favorece a la evaluada. Dos semillas sirven para aprender el recorrido. Un IC del 95 % con tan pocos pares puede ser muy amplio.

**¿Qué cambia al reevaluar las posiciones?** Usa los dos compactos abiertos o elige **Estados conservados…** con el manifiesto del lote. En **GOSPA → GOSPA según la distancia de corte**, compara 50, 100 y 150 m. En un escenario con varios objetos, como los compactos de Cartagena, elige **Análisis por objeto → GOSPA por selección de objetos**. Deja marcados los objetos que quieras **incluir**. Se retiran las referencias desmarcadas y sus estimaciones emparejadas, se mantienen las falsas residuales y se resuelve de nuevo la asignación. El seguimiento original se conserva.

## G. Componer una figura con mapa y gráficas

### Insertar un mapa en una composición de grabación

Parte de una grabación SQLite. Con las gráficas de una campaña o un compacto puedes componer, anotar y exportar curvas. Para añadir un mapa abre la grabación completa como fuente de la composición.

1. Regresa al SQLite de D con el selector de fuentes. En las gráficas de E sitúa el reproductor en la publicación elegida y pulsa **Componer y exportar…**. Marca GOSPA y AoI en **Gráficas incluidas**.
2. En el compositor, elige **+ Añadir gráfica → Mapa y escenario → Mapa de análisis**. Elige primero la política y pulsa **Aplicar**. En **Capas**, activa **Posiciones estimadas**, **Referencia grabada** y **Rastros estimados**. Prueba **Rastros → Duración** de 20 s y **Paso** de 1 s. Aplica, encuadra con la rueda y el arrastre y pulsa **Añadir**.
3. Con las flechas de la lista, coloca el mapa encima de las dos gráficas. Prueba **Una columna** y **Alinear áreas de trazado**. En **Ejes y escalas**, asigna el mismo **Grupo temporal** a las dos curvas si tienen el mismo intervalo. Conserva sus respectivas unidades. Si el mapa requiere ajustes, selecciónalo y usa **Configurar mapa… → Aplicar al mapa**.
4. Con la grabación 6200 y Grupos disponibles, prueba **01:21** (81 s). Selecciona TR002, TR003 y TR004 y sus referencias del auxiliar, la lancha y el pesquero. Basta con ver de dónde vienen. En **Configurar mapa…**, ajusta **Historial y vectores · s → Muestreo** para la separación de puntos. En **Ajustar etiquetas** selecciona el elemento, marca **Fijar centro de etiqueta** e indica su posición en porcentaje desde la izquierda y desde arriba. Confirma con **Aplicar al mapa**. Conserva los créditos cartográficos.

### Añadir una flecha o señalar un intervalo

En **Títulos → Gráfica** elige la curva temporal y pulsa **Anotar…**. Para reproducir el ejemplo de E, elige la AoI de clasificación de TR002 y **Llamada con flecha**. Escribe `60` en **Instante (s)**, `2` en **Y original** y «Clase actualizada» en **Etiqueta**. Desplaza el texto con **Δx** y **Δy** en puntos. Pulsa **Aceptar** y revisa la punta de la flecha. Con otros datos usa las coordenadas de la muestra que quieras destacar.

| Si quieres… | Elige… |
|---|---|
| Leer un dato exacto | **Muestra publicada**. Selecciona la serie y un instante con dato. El valor vertical se obtiene de la muestra. |
| Señalar una publicación o un tramo | **Instante** o **Intervalo sombreado**. Introduce segundos de simulación y un final posterior al inicio para el intervalo. |
| Marcar un suceso de la cronología | Incluye la cronología y usa **Acontecimiento registrado → Registro**. |
| Añadir un umbral o un comentario | **Referencia horizontal** con la ordenada original o **Texto libre** con instante, ordenada y etiqueta. |

**También en el grupo temporal** extiende instantes, intervalos y acontecimientos a las gráficas vinculadas. Para corregir una marca, selecciónala y pulsa **Editar…** o **Quitar**. Ajusta las claves en **Leyenda → Personalizar leyenda…**. Revisa **Avisos** y comprueba la legibilidad al tamaño final.

## H. Guardar y volver a abrir la figura

1. Espera a que se actualice la vista previa. Pulsa **Guardar configuración…** o **Ctrl+S** y elige un nombre libre, por ejemplo `seguimiento.json`. Conserva también la grabación original.
2. En **Exportación**, selecciona **PDF vectorial** e **Incluir datos en CSV**. Usa otro nombre libre, por ejemplo `seguimiento-lectura`. Para generar una receta junto con una exportación, marca **Incluir JSON editable al exportar**.
3. En **Análisis → Abrir figura guardada…** abre `seguimiento.json`. La receta guarda el método, el diseño y las huellas de las fuentes. Para reconstruir la figura necesitas esas fuentes. Si se movieron, localiza los mismos archivos cuando se soliciten. Comprueba los paneles, el instante del mapa, la flecha y las unidades. Guarda las variantes con otro nombre.

**Volver a las gráficas** permite continuar el estudio. **Configuración → Retomar composición** recupera la figura abierta en ese estudio.

Si una opción aparece deshabilitada, consulta su explicación con el puntero. Verifica la fuente, la presencia de estados, el intervalo y las selecciones. Si faltan curvas, revisa también la visibilidad en **Series**. La visibilidad y el resaltado conservan la población del cálculo. Para cambiarla modifica **Selección de datos** y vuelve a aplicar.

**Recursos del repositorio** · [Instalación](../README.md) · [Guía de usuario en inglés](USER_GUIDE.md) · [Estudio de Cartagena](REPRODUCIBILIDAD.md) · [Gráficas](STUDY_WORKSPACE.md) · [Campañas](CAMPAIGN_ANALYSIS.md) · [Conservación](COMPACT.md) · [Mapas](FIGURE_MAPS.md) · [Compositor](FIGURE_COMPOSER.md) · [Formatos](FIGURE_FORMATS.md)
