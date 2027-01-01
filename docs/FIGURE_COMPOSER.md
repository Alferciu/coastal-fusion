# Componer y exportar figuras

## Primera figura

Para crear un ejemplo desde una instalación limpia, sigue el [recorrido de inicio rápido](INICIO_RAPIDO.md).

1. Abre una [grabación](STUDY_WORKSPACE.md) o una [campaña](CAMPAIGN_ANALYSIS.md) en **Análisis**. Selecciona la población, la magnitud y el intervalo de cálculo. Pulsa **Aplicar** y comprueba el resultado.
2. Pulsa **Componer y exportar…**. El compositor ocupa la misma zona de trabajo. Para empezar con una sola gráfica de grabación, usa su menú **⋯ → Añadir a figura…**. Se usa la consulta aplicada y la ventana de representación de la gráfica.
3. En **Gráficas incluidas**, marca las celdas que quieras publicar. Las flechas de cada fila o **Alt + ↑/↓** cambian su orden. **+ Añadir gráfica** reutiliza la fuente disponible. Elige la magnitud y confirma la selección en el editor. Con una grabación activa, usa **+ Añadir gráfica → Mapa y escenario → Mapa de análisis**. Elige la política, pulsa **Aplicar**, ajusta capas y entidades y vuelve a aplicar. **Añadir** incorpora la escena a la figura. **Programa del escenario** requiere planificación registrada. Consulta la [guía cartográfica](FIGURE_MAPS.md).
4. Configura la distribución y el tamaño físico en milímetros. Comprueba la vista previa al tamaño de lectura. El zoom, **Ajustar a la ventana** y maximizar la vista cambian únicamente la presentación en pantalla.
5. Espera a que se actualice la vista previa y consulta **Avisos**. Si faltan espacio o rótulos, amplía la página, cambia la distribución o revisa los títulos y las series incluidas antes de exportar.

**Volver a las gráficas** permite continuar el análisis. **Configuración → Retomar composición** recupera el trabajo abierto con esa fuente. Guarda la configuración antes de reemplazar el origen o cerrar la aplicación.

## Distribución y lectura

| Grupo | Qué se controla |
|---|---|
| Distribución | Elige el número de columnas y **Alinear áreas de trazado** para comparar posiciones en el eje temporal. Puedes dar a la gráfica activa una fila completa. |
| Tamaño | Ajusta el ancho y el alto finales. Una página con más filas suele requerir más altura para mantener legibles los títulos, los ejes y las leyendas. |
| Títulos | Escribe el título de la figura y el de cada gráfica. La numeración de apartados es opcional. En la gráfica elegida puedes añadir, editar o quitar anotaciones. |
| Ejes y escalas | **Igualar escalas compatibles** facilita comparar magnitudes de la misma naturaleza y unidad. Elige **mm:ss** o **s** para el tiempo. Los carriles de la cronología y el barrido de corte conservan sus propios ejes. |
| Leyenda | **Compartir cuando coincidan** reúne claves compatibles. Elige **Independientes** cuando cada gráfica necesite su propia clave. **Agrupar trazas de contexto** permite conservar la identificación de las destacadas en vistas densas. |
| Apariencia | **Académico · fondo blanco** está pensado para impresión. **Presentación · fondo oscuro** facilita la proyección. Comprueba el contraste en el soporte final. |
| Exportación | Selecciona un formato de salida. Puedes incluir los datos en CSV y guardar la configuración de figura. El botón inferior refleja el formato elegido. |

En **Ejes y escalas**, elige una gráfica y escribe el mismo **Grupo temporal** para las curvas con el mismo intervalo. Un nombre vacío las desvincula. Los mapas usan **Grupo de encuadre**. En **Ajustes avanzados…** revisa nombres, límites y grupos de escala. El encuadre gráfico no recorta la población del cálculo. En **Leyenda → Personalizar leyenda…**, prueba **Por atributo de AoI** para que línea y marcador de un atributo compartan clave. Ocultar una entrada conserva los datos.

En una composición con mapas, **Configurar mapa…** abre el editor de la escena. Revisa región, escala, símbolos, etiquetas e historial de posiciones y confirma con **Aplicar al mapa**. Conserva los créditos de la cartografía. Una posición estimada pertenece al seguimiento y una referencia pertenece a la simulación.

### Anotar un episodio

En **Títulos → Gráfica** elige una curva temporal y pulsa **Anotar…**. Para rotular una escena de mapa usa **Configurar mapa… → Ajustar etiquetas**.

| Tipo | Qué introducir |
|---|---|
| Instante o intervalo sombreado | Segundos de simulación. Para un intervalo, el final debe ser posterior al inicio. |
| Referencia horizontal | Valor en **Y original**, en la unidad de los datos. |
| Llamada con flecha o texto libre | Instante, ordenada y etiqueta. La flecha apunta a las coordenadas introducidas. Para el texto libre hace falta una etiqueta. |
| Acontecimiento registrado | Incluye primero la cronología y elige una entrada de **Registro** para vincular la marca a su tiempo real. |
| Muestra publicada | Selecciona una serie compatible y un instante exacto con dato. El valor vertical procede de la muestra. Las bandas y la evolución reconstruida no ofrecen este anclaje. |

Los desplazamientos del texto se expresan en puntos. Los valores positivos mueven la etiqueta hacia la derecha y hacia abajo. **También en el grupo temporal** propaga instantes, intervalos y acontecimientos a las gráficas vinculadas. Revisa la vista previa después de **Aceptar**. **Editar…** y **Quitar** actúan sobre la anotación elegida.

Distingue los intervalos programados de los eventos observados. Una interrupción del programa no demuestra por sí misma el estado de cada traza. En la cronología de un informe, recepción, incorporación y primera publicación acreditada pueden corresponder a instantes distintos. Los resultados y tiempos completos se conservan en los datos.

### Exportar y volver a una composición

- **PDF vectorial** y **SVG** conservan la geometría vectorial. **PNG** produce una imagen rasterizada. Para examinar los valores y sus denominadores, usa **Incluir datos en CSV** o **CSV · solo datos**. La presencia de conflictos gráficos puede impedir la salida gráfica hasta que se corrija la composición.
- **Guardar configuración…** escribe una receta JSON. También puedes marcar **Incluir JSON editable al exportar** al exportar. Usa un nombre libre y espera la confirmación de los archivos escritos. La receta guarda la selección, el método, el diseño y las huellas de las fuentes. Conserva los originales.
- En **Análisis**, usa **Abrir figura guardada…** y selecciona el JSON. En el compositor, el botón **Abrir figura guardada…** permite recuperar una figura. Si faltan archivos, localiza el manifiesto `campaign-summary.json`, el `.sqlite` o el `.cfc` original. Las huellas deben coincidir. La verificación de un lote grande puede tardar.
- Si quedan cambios sin guardar al reemplazar la composición, **Guardar** valida y conserva el documento, **Descartar** permite continuar y **Cancelar** mantiene el trabajo abierto. Una exportación sin configuración JSON deja pendiente la conservación de la receta.

## Arquitectura y garantías

`figure_models` contiene la página, las celdas y las anotaciones. `rc_figure` edita la composición y solicita vistas previas en la cola de trabajo de la fuente. `figure_service` comprueba los orígenes, reutiliza consultas idénticas y verifica las firmas al regenerar. Cada consulta conserva su ámbito, población y ponderación.

`figure_render` resuelve la página en décimas de punto. La vista previa se rasteriza para mostrarla en el escritorio. Los formatos finales se dibujan desde el modelo. La cadencia de marcadores y el muestreo gráfico del historial afectan solo a la presentación. Las muestras ausentes interrumpen las curvas y los ceros válidos permanecen.

`figure_io` prepara archivos temporales en destino y finaliza el conjunto con el JSON de comprobación si se ha solicitado. Una interrupción del sistema en ese paso puede dejar archivos incompletos. Comprueba el resultado antes de entregarlo. Consulta también los [formatos y recetas](FIGURE_FORMATS.md).
