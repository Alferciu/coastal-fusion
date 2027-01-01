# Análisis de campañas

## Primer resultado

Para practicar con dos condiciones y dos semillas sigue el [ejemplo guiado](INICIO_RAPIDO.md#f-comparar-políticas-en-una-campaña).

1. En **Análisis → Abrir campaña… → Resultados agregados…**, selecciona el `campaign-summary.json` de cada campaña. La aplicación localiza `series.csv` junto a cada manifiesto. Para analizar las ejecuciones con estados, selecciona un manifiesto con **Estados conservados…**. **Comparar capturas…** admite archivos `.cfc` y `.sqlite` individuales. Conserva la estructura de cada lote y consulta las [modalidades de conservación](COMPACT.md).
2. En **Selección de datos**, abre los grupos de condiciones, políticas temporales y semillas. Puedes dejarlos abiertos a la vez. Cada cabecera indica cuántos elementos están marcados. Las listas largas tienen su propio desplazamiento, búsqueda y filtro **Solo seleccionadas**. Lee el alcance indicado en las acciones masivas antes de usarlas.
3. En **Gráfica** elige la magnitud. En **Representación** elige, por ejemplo, **Evolución temporal** con **Media**. Los percentiles y el intervalo de confianza se activan en el selector de incertidumbre cuando están disponibles.
4. Si necesitas acotar el cálculo, abre **Intervalo temporal** e indica los dos extremos en orden. Se incluyen ambos instantes. **Intervalo completo** recupera toda la extensión. Pulsa **Aplicar**. Mientras haya cambios pendientes, sigues viendo el resultado aplicado anteriormente.
5. Contrasta los datos en **⋯ → Información de la gráfica**. Selecciona la gráfica y alterna entre **Estadísticos**, **Observaciones** y **Exclusiones**. **Volver** recupera el dibujo. Pasa el puntero sobre el selector de fuentes para identificar los archivos abiertos.

## Elegir una gráfica

| Pregunta | Configuración |
|---|---|
| ¿Cómo varían los resultados en el tiempo? | Selecciona **Evolución temporal**. Marca **Media**, **Semillas individuales** o ambas. Cuando hay varias condiciones, compáralas en sus paneles con escalas comunes. |
| ¿Qué dispersión hay entre semillas? | Elige **Distribución por semillas (cajas)**. Los valores atípicos conservan su peso. Para contrastar promedios usa **Comparación de medias** y selecciona la incertidumbre deseada. |
| ¿Qué componentes contribuyen al coste? | Elige **GOSPA · Componentes** y **Barras apiladas**. Con orden 2, los tres costes medios de localización, omisiones y falsas trazas suman la media de GOSPA al cuadrado en m² cuando comparten soporte. Si desmarcas componentes, la barra representa solo los elegidos. |
| ¿Qué diferencia hay respecto de una política? | En **+ Gráfica → GOSPA → Diferencias pareadas**, elige una **Política de referencia** y una o varias **Políticas comparadas**. La referencia entra en los pares aunque esté desmarcada entre las evaluadas. Revisa cuántos pares han contribuido. |
| ¿Cómo interpretar la edad? | Elige **Edad de la información (AoI)** y los atributos. Compárala con **Disponibilidad**. La bandera de disponibilidad publicada indica si se dispone de una edad para ese atributo. |
| ¿Qué cambia al variar el corte? | **GOSPA según la distancia de corte** requiere posiciones individuales. En **Representación**, selecciona dos o más distancias positivas para una curva. Puedes añadir **Otro corte (m)**. Incluye el original como control. En **Diferencias pareadas** basta un corte positivo. |
| ¿Qué parte del coste corresponde a un objeto? | En **Análisis por objeto → Contribución al error**, marca los objetos de referencia. Se conservan las parejas originales. Sin posiciones, las parejas guardadas pueden permitir medir omisiones. |
| ¿Qué pasaría al retirar una embarcación? | **GOSPA por selección de objetos** requiere estados. En **Objetos incluidos en el cálculo**, marca los que quieras conservar. Se retiran los desmarcados y sus parejas válidas de la evaluación original, se mantienen las falsas residuales y se resuelve de nuevo la asignación. |

Las opciones dependen de la evidencia abierta. Para inspeccionar un informe entre dos publicaciones, abre su [grabación detallada](STUDY_WORKSPACE.md). Los estados compactos y las medias de la campaña carecen de esa cronología.

## Población y ponderación

El contador de combinaciones se basa en las ejecuciones disponibles que cumplen conjuntamente las selecciones. Si hay cuatro condiciones, dos políticas y doce semillas con cobertura completa en un escenario, se obtienen 96 combinaciones. Una celda sin datos no implica un resultado cero. Un paquete aislado tampoco permite deducir todas las ejecuciones que estaban previstas.

La media de la evolución temporal utiliza las semillas con valor en cada instante. En una comparación de resúmenes por semilla, cada semilla válida pesa lo mismo con independencia del número de publicaciones que contenga. Cuando falta el identificador de semilla, las opciones que exigen emparejar semillas quedan fuera de la selección. Los resultados sin semilla se agrupan por ejecución.

En un contraste pareado, la diferencia es **evaluada menos referencia**. El cálculo usa los instantes válidos comunes de la misma captura, condición, semilla y, en un barrido, corte. Primero promedia dentro de cada par y después da igual peso a cada par válido del grupo. Un resultado negativo favorece a la evaluada. Si el IC incluye cero, el signo medio queda sin resolver a ese nivel de confianza. La desviación típica mide dispersión. Los percentiles P10–P90 acotan la zona central de la distribución. El IC de Student del 95 % cuantifica la incertidumbre de la media y requiere al menos dos valores válidos e independientes. En evolución temporal se calcula por instante. Consulta [las definiciones y denominadores](EXPERIMENTS.md).

## Componer y conservar

**Series** permite mostrar y resaltar curvas de la selección aplicada. Para modificar la población utiliza el lateral de configuración y vuelve a aplicar. **+ Gráfica** permite añadir otra consulta con la misma fuente. Usa las opciones de cabecera para plegar, maximizar, mover o quitar gráficas.

Con el cálculo completado, pulsa **Componer y exportar…**. El compositor ofrece el CSV de resultados y la configuración JSON para recuperar el trabajo. Los [controles de composición](FIGURE_COMPOSER.md) permiten distribuir paneles, igualar escalas compatibles, revisar leyendas y exportar los formatos de publicación.
