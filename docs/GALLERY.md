# Galería · Coastal Fusion 0.6.6

[Inicio](../README.md) · [English overview](../README.en.md) · [Primer recorrido](INICIO_RAPIDO.md) · [Reproducción](REPRODUCIBILIDAD.md)

El simulador, la consola y el Inspector ilustran ejercicios independientes. Las gráficas y los mapas de evaluación usan la campaña de Cartagena. Abre cada imagen para verla a resolución completa.

## Preparar el escenario

El [ejemplo de objetivo rápido](../scenarios/Examples/fast_target_demonstration.json) muestra la disposición de los sensores en Cartagena. El editor permite cambiar la ruta y los parámetros de seguimiento antes de iniciar la simulación.

![Simulador con el puerto de Cartagena, el objetivo rápido al sur y las ubicaciones de radar, AIS y EO/IR](images/simulator.png)

## Seguir una traza y consultar los informes

En la sesión de prueba, el radar está conectado y la consola muestra la estimación de TR001 junto a la referencia simulada. La barra inferior identifica una carpeta temporal del ejemplo.

![Consola con una traza actualizada, referencia simulada, leyenda y conexión de radar en el segundo cinco](images/console.png)

Las dos vistas siguientes proceden de pruebas de inspección. En la primera se puede consultar el instante previsto del siguiente cambio de estado. En la segunda, dos receptores han comunicado la misma transmisión AIS. La decisión explica por qué la segunda recepción no actualiza la traza.

| Mantenimiento de la traza | Informe recibido y decisión |
|---|---|
| ![Inspector con predicción, instantes LOST y DROP y procedencia de los datos](images/inspector.png) | ![Detalle de un informe AIS repetido, con campos SAPIENT, tiempos y conversión a coordenadas locales](images/ais.png) |

## Analizar una grabación

Campaña definitiva, condición base y semilla 6200. El panel superior resume el error del conjunto. El inferior representa edades individuales. Las dos magnitudes tienen unidades y poblaciones distintas.

![Análisis de la grabación SQLite con selector de trazas, GOSPA total en metros y edad de posición en segundos](images/analysis.png)

En los mapas, los círculos indican estimaciones y los triángulos, posiciones de referencia. El último panel conserva 16 s de rastro para distinguir las direcciones de aproximación al cruce.

![Cuatro mapas de Cartagena con candidatas, confirmaciones, mercante fondeado y cruce de la lancha, el auxiliar y el pesquero a los 81 s](images/crossing.png)

## Comparar políticas en una campaña

La selección cubre 100 semillas de la condición base para dos variantes. El eje temporal permite identificar en qué intervalos se separan las medias. Para comparar la magnitud de las diferencias entre políticas conviene examinar los pares.

![Media de GOSPA por instante con grupos de 0,52 s y ciclos de un segundo, 200 combinaciones seleccionadas](images/campaign.png)

La exportación muestra la diferencia **variante evaluada menos referencia** dentro de cada condición. Los dos últimos paneles amplían contrastes del segundo. Los intervalos de confianza se calculan sobre diferencias por semilla. [Convención de signos y cifras de control](REPRODUCIBILIDAD.md)

![Diferencias pareadas de GOSPA e intervalos del 95 % para cinco condiciones, con Inmediato y Grupos disponibles como referencias](images/paired.png)

## Componer y exportar

En el compositor se pueden organizar el mapa y la gráfica en una misma página. La receta JSON conserva la configuración y necesita los datos de origen para volver a abrirse.

![Vista previa del compositor con mapa del auxiliar, curva de edad del radar y clasificación EO/IR](images/composer.png)

La figura exportada permite distinguir la observación a los 58 s, la incorporación a los 59,266 s y la publicación a los 60 s. La línea sigue la reconstrucción y los puntos indican los valores publicados.

![Exportación PNG con dirección EO/IR, estimación TR002 y cambios de edad entre publicaciones](images/age.png)

## Procedencia y créditos

Las imágenes muestran la interfaz de Coastal Fusion 0.6.6 y las figuras exportadas por su compositor. Para interpretar las gráficas, consulta el [protocolo de la evaluación de Cartagena](REPRODUCIBILIDAD.md). Los identificadores y las posiciones pertenecen a la simulación.

- Obra derivada de IGR_HIDROGRAFIA v1 2023 CC-BY 4.0 scne.es
- Obra derivada de IGR-RT 2026 CC-BY 4.0 scne.es
- El atlas incorpora también datos de DGT Portugal y Natural Earth. Consulta los [créditos cartográficos](../assets/maps/NOTICE.txt) y las [atribuciones](ATTRIBUTIONS.md).
