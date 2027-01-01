# Reproducir la evaluación de Cartagena con Coastal Fusion 0.6.6

La evaluación compara seis formas de procesar los mismos informes de radar, AIS y EO/IR. Cada captura conserva la secuencia de entrada y la referencia simulada para evaluar las seis variantes en los mismos instantes. El [escenario](reproduction/cartagena_evaluacion_definitiva.json) y los [argumentos de ejecución](reproduction/cartagena-066.json) permiten generar los datos desde cero.

| Objetivo | Punto de partida | Resultado esperado |
|---|---|---|
| Probar el demostrador | [Cartagena · evaluación integral](EVALUACION_INTEGRAL.md), incluido en la aplicación | 290 s, un radar y cuatro embarcaciones. Útil para aprender a manejar el Simulador y la Consola. |
| Examinar los episodios de referencia | Escenario **Cartagena · evaluación integral definitiva**, condición base, semilla **6200** | Una grabación completa con seis variantes. Para seguir los episodios, selecciona **Por grupos disponibles · 0,52 s**. |
| Repetir el estudio Monte Carlo | Mismo escenario definitivo, cinco condiciones y 100 semillas | 500 capturas, 3.000 evaluaciones, 2.748.000 publicaciones y estadísticas por semilla y variante. |

**Sin ejecutar una campaña.** Los [ejemplos de 0.6.6](https://github.com/Alferciu/coastal-fusion/releases/tag/v0.6.6) incluyen el SQLite de 6200 y dos CFC de 6201 y 6202, todos de la condición base. Cada ZIP incluye instrucciones. Permiten recorrer los episodios y comparar dos ejecuciones. Las estimaciones de 100 pares requieren el conjunto completo.

**La semilla guardada en ambos escenarios es 6017.** El evaluador la sustituye al indicar las semillas. Abrir el fichero en el Simulador y aceptar todos sus valores no reproduce el caso de 6200.

[Inicio rápido](INICIO_RAPIDO.md) · [Conservación](COMPACT.md) · [Análisis de campañas](CAMPAIGN_ANALYSIS.md) · [Composición de figuras](FIGURE_COMPOSER.md)

## Qué se mantiene y qué cambia

El escenario definitivo dura 915 s. En el plano local este–norte hay dos radares con periodos de 4 y 6 s, dos receptores AIS y una cámara direccional EO/IR con periodo de 7 s. Cuatro embarcaciones están presentes al inicio. A los 275 s aparece una embarcación de recreo sin AIS. El JSON fija las posiciones, velocidades, maniobras, incertidumbres, interrupciones y pérdidas. El seguidor requiere tres actualizaciones cinemáticas de instantes de observación distintos para confirmar una traza. La [descripción de los parámetros](SCIENTIFIC_PARAMETERS.md) explica el mantenimiento adaptativo.

En cada condición se usan las semillas consecutivas 6200–6299, ambas incluidas. Cada perturbación se aplica por separado a la base.

| Condición guardada | Ajuste en la interfaz | Cambio |
|---|---|---|
| `baseline` | Base | Configuración del escenario |
| `radar-noise-x2` | Ruido radar × 2 | Duplica las desviaciones típicas de distancia y acimut de ambos radares |
| `delivery-delay-plus-2s` | Retardo de entrega + 2 s | Suma 2 s al retardo nominal y al de las ventanas programadas. El pico AIS pasa de 7,2 a 9,2 s |
| `delivery-jitter-x2` | Variación del retardo × 2 | Duplica la amplitud de la variación, con el mismo retardo nominal |
| `channel-loss-x4` | Pérdida de canal × 4 | Multiplica la probabilidad de pérdida de canal y conserva las pérdidas de generación y los cortes |

La rejilla de publicación abarca **0–915 s**, ambos incluidos, con **916 instantes** separados por un segundo. Las políticas actúan antes de publicar.

- **I**, `immediate`, procesa los informes completos admisibles sin espera programada.
- **G**, `available-0.52`, abre una ventana de 0,52 s desde la primera recepción completa y admisible del grupo de fuente y origen. Un grupo anterior aún abierto puede retrasar otro posterior. La ventana se eligió para mejorar la recepción de grupos completos a costa de 20 ms respecto al objetivo inicial de 0,50 s.
- **C1, C2, C5 y C10**, `cycles-1`, `cycles-2`, `cycles-5` y `cycles-10`, procesan por ciclos de 1, 2, 5 y 10 s con fase cero. Incluso C10 mantiene una publicación por segundo.

## Ejecutar desde Windows

### Con la interfaz gráfica

1. Sigue la [instalación desde las fuentes](../README.md#ejecutar-desde-las-fuentes), abre `run_app.bat` y localiza el [escenario definitivo](reproduction/cartagena_evaluacion_definitiva.json) en `docs/reproduction/`. Abre **Herramientas → Campaña experimental… → Nuevo lote**, selecciona este escenario en **Escenario JSON** y elige una carpeta nueva con permiso de escritura. El fichero de argumentos es una ayuda para PowerShell. El formulario solo necesita el escenario.
2. Introduce `1 2 5 10` en **Periodos de ciclo (s)**, `0,52` en **Espera de grupos (s)** y `200` en **Velocidad de captura ×**. Deja **Ventanas de resumen (s)** vacío. La velocidad acelera el reloj de captura. El análisis y la escritura también consumen tiempo.
3. Para **un ejemplo**, deja solo la base, selecciona `6200`, un proceso y **SQLite completo**, sin excepciones. Para **el estudio completo**, indica `6200:6299`, conserva la base y pulsa **Añadir condición** una vez por cada una de las cuatro perturbaciones de la tabla. Elige **Estados compactos por publicación** y escribe `6200` en **Semillas completas (todas las condiciones)**. Se usaron diez procesos. Puedes reducir el paralelismo según los recursos disponibles.
4. Pulsa **Comprobar plan**. Revisa las semillas, las seis variantes y el número de capturas. En el lote completo deben quedar cinco SQLite y 495 compactos. **Ejecutar lote** solicita confirmación. Consulta [conservación y reanudación](COMPACT.md) antes de interrumpir una ejecución.

### Con el código fuente y PowerShell

Prepara el [entorno de Python](BATCH_RESULTS.md#run-a-batch-from-source) en la raíz del repositorio. Desde esa misma carpeta, carga los argumentos y comprueba la huella SHA-256 del escenario.

```powershell
$python = '.\.venv\Scripts\python.exe'
$carpeta = (Resolve-Path '.\docs\reproduction').Path
$ficha = Get-Content -LiteralPath (Join-Path $carpeta 'cartagena-066.json') -Raw -Encoding utf8 | ConvertFrom-Json
$escenario = Join-Path $carpeta $ficha.scenario
if ((Get-FileHash -LiteralPath $escenario -Algorithm SHA256).Hash -ne $ficha.scenario_sha256) {
    throw 'Comprueba que el fichero del escenario mantenga su contenido y sus finales de línea LF.'
}
$ejemplo = $ficha.example_arguments
$campana = $ficha.campaign_arguments
```

Para revisar ambos planes sin iniciar una captura, ejecuta estas dos órdenes.

```powershell
& $python -B .\main.py campaign $escenario @ejemplo --describe-condition
& $python -B .\main.py campaign $escenario @campana --describe-condition
```

Para **generar solo el ejemplo de 6200**, ejecuta el siguiente bloque en la misma sesión.

```powershell
$lote = '.\results\cartagena-6200'
& $python -B .\main.py campaign $escenario @ejemplo --output $lote
```

Para **ejecutar la campaña completa**, usa este otro bloque en un directorio de resultados nuevo. Genera todas las capturas, incluida la de 6200. El ejemplo previo queda fuera de la muestra.

```powershell
$lote = '.\results\cartagena-100'
& $python -B .\main.py campaign $escenario @campana --output $lote
```

Si hay una interrupción, conserva la carpeta completa, incluidos `.campaign-work` y los ficheros de control. Con la misma compilación y dependencias, usa `& $python -B .\main.py campaign --resume-batch $lote` cuando se trate de un lote iniciado desde código fuente. En la aplicación, usa **Reanudar lote guardado**. Espera al cierre de los procesos antes de mover los datos.

## Qué conservar y cómo contrastar los resultados

Mantén juntos `campaign-summary.json`, `series.csv`, `batch-execution.json`, `tablas-y-figuras/` y las carpetas de estados disponibles (`recordings/` y, para el estudio completo, `compact/`). El manifiesto debe indicar `status = completed` y `passed = true`. La serie debe contener 5.496 filas de datos en el ejemplo o 2.748.000 en el lote completo. Conserva también el escenario, los argumentos, el entorno y la identificación de la compilación. Revisa las rutas locales del manifiesto y de las recetas antes de compartir resultados.

### Un episodio y dos comprobaciones numéricas

Abre el SQLite de `recordings/baseline/` en **Análisis → Abrir grabación…** y elige G. En la semilla 6200, la clasificación EO/IR de TR002 observada a los 58 s se recibe a los 58,745739 s, se incorpora a los 59,265739 s y aparece actualizada en la publicación de 60 s. La antigüedad de esa clase baja de 8 a 2 s entre las publicaciones de 59 y 60 s. Los compactos conservan muestras publicadas y carecen del detalle intermedio de los informes.

Comprueba las filas de la condición `baseline` en los [CSV del exportador](BATCH_RESULTS.md#data-and-method).

| Población | Archivo y selección | Valor de referencia |
|---|---|---|
| Solo 6200 | `by-seed.csv`, G, `gospa` | 69,663394 m en 916 publicaciones |
| Solo 6200 | `by-seed.csv`, G, `aoi_position_s` | 43,727267 s en 913 publicaciones con posición disponible |
| 100 semillas | `by-variant.csv`, `gospa` | G da 74,643586 m y C1 da 74,049799 m |
| 100 pares | `paired-summary.csv`, `gospa`, variante C1, referencia G | C1 − G da −0,593786 m, con IC del 95 % entre −0,614112 y −0,573461 m |

**Comprueba el sentido de la resta.** En las tablas, las columnas `variant` y `baseline` identifican, respectivamente, la evaluada y la referencia. La condición llamada `baseline` es otra dimensión. En el manifiesto, el campo `mean_paired_gospa_differences_by_condition` registra grupos menos ciclos. Por eso el mismo contraste figura como +0,593786 m para `cycles-1`. Los contrastes respecto a Inmediato mantienen el sentido evaluada menos Inmediato.

### Estadística y análisis posterior

1. Para las magnitudes publicadas usa **Abrir campaña… → Resultados agregados…** y elige el manifiesto. En [Análisis de campañas](CAMPAIGN_ANALYSIS.md), selecciona condición, políticas y semillas. Usa el intervalo completo para reproducir los promedios. Pulsa **Aplicar** y consulta **⋯ → Información de la gráfica** para comprobar observaciones y exclusiones.
2. En cada instante se compara el conjunto de confirmadas con las referencias presentes. GOSPA usa distancia euclídea en metros, p = 2, α = 2 y corte de 100 m. Cada omisión o falsa traza cuesta 5.000 m². La raíz de la suma de localización, omisiones y falsas trazas da el total en metros. Las barras apiladas de costes representan la media de GOSPA².
3. Para la AoI publicada de un atributo, promedia en cada instante las edades de las confirmadas que lo aportan. Excluye del promedio temporal los instantes sin aportación. En cambio, la disponibilidad expresa la fracción de las 916 publicaciones con al menos un contribuyente. Una caída de la media puede deberse a la caducidad de trazas antiguas.
4. Promedia primero dentro de cada ejecución y da el mismo peso a cada semilla válida de la condición y variante. En los pares, exige entrada común y usa los instantes válidos compartidos. Con n pares válidos, el IC bilateral puntual de la media es la media de las diferencias ± t(0,975, n−1) × s/√n, con s muestral y divisor n−1. Con una semilla solo hay una descripción puntual. Consulta [poblaciones y ponderaciones](EXPERIMENTS.md).
5. Para recalcular asignaciones elige **Abrir campaña… → Estados conservados…** y el mismo manifiesto. En la sensibilidad al corte usa 50, 75, 100, 150 y 200 m, manteniendo p y α. Para evaluar el conjunto sin el mercante a 100 m, marca **GOSPA de la selección** y selecciona los cuatro objetos restantes en la lista de objetos. La selección es inclusiva. Se retiran la referencia excluida y su pareja original si la había. Las falsas residuales quedan disponibles al reasignar. Las trayectorias del seguidor permanecen fijas. En la base con G la media baja a 45,36 m en las 100 semillas.
6. Los resultados incluyen tablas y figuras automáticas. Para personalizar la representación, abre **Componer y exportar…**, conserva la selección y exporta el PDF junto al CSV y la receta JSON. Para un mapa, parte de la grabación. La [receta de figura](FIGURE_COMPOSER.md) comprueba las huellas de las fuentes. Al repetir un experimento, genera tu propia receta vinculada a los nuevos archivos.

Para regenerar las tablas y las figuras automáticas sin repetir el seguimiento, elige una salida nueva. Este ejemplo acota la figura temporal al entorno del cruce. Las tablas conservan el soporte completo.

```powershell
& $python -B .\main.py analyze-batch $lote --output .\results\detalle-cruce --time-window 65 100
```

## Recursos y límites

| Dato | Interpretación |
|---|---|
| 1 h 36 min 17 s | Tiempo observado de inicio a fin en Windows 11 x64, con una pausa y reanudación, diez procesos y 14 núcleos físicos disponibles (20 lógicos) |
| 2,53 GB finales y 4,62 GB observados durante la ejecución | Tamaño del lote en unidades decimales. El muestreo periódico puede omitir picos. Las exportaciones adicionales y la caché ocupan espacio aparte |
| 256 MB por trabajador | Máximo observado por trabajador en el segundo tramo. La memoria global incluye también al coordinador y otras tareas |
| 768 MiB por trabajador y 2 GiB de reserva | Estimaciones del planificador en esa ejecución. Para diez procesos equivalen a unos 9,5 GiB. La concurrencia adecuada depende del equipo |

Como margen de planificación, reserva al menos 10 GB libres para el lote y sus archivos temporales con este perfil, además de la instalación. Es una estimación. Como referencia de tamaño, el SQLite de 6200 en la base ocupa 158,75 MB y un compacto de 6201 en la misma condición ocupa 1,28 MB. Los tamaños varían con los datos. Los resultados caracterizan un escenario simulado con perturbaciones aisladas a una sola intensidad. No acreditan rendimiento operativo en el mar.

## Entorno y datos de referencia

La evaluación de Cartagena se ejecutó con Coastal Fusion 0.6.6, Python 3.14.5, NumPy 2.5.4, SciPy 1.18.1, Stone Soup 1.9.1, pymap3d 3.2.0 y protobuf 7.36.2. El [entorno de fuentes](../requirements.txt) y las [restricciones de versiones](../constraints-windows.txt) especifican las dependencias para repetir el estudio.

Conserva las rutas relativas de los dos ficheros de [configuración](reproduction/) y genera un lote en una carpeta nueva. Para identificar una ejecución, conserva su manifiesto junto con el escenario, los argumentos y las series.

La huella SHA-256 de `series.csv` en la ejecución científica fue `dbd5fca70d056effa0869e12f9f24edd9f6241df3e1b22d5782f239752a963a8`. Para comparar otra ejecución, empieza por la rejilla, las semillas, las condiciones, los parámetros y las cifras de control. Una huella identifica bytes concretos. Los metadatos de compilación, rutas, horas y nombres de salida pueden cambiar y los entornos numéricos distintos pueden producir pequeñas diferencias.
