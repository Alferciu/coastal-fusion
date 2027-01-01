"""Chart workflows and interpretation in the integrated Analysis help."""

CHART_HELP = {
    "es": {
        "study": """<h4>Preparar una gráfica</h4>
<ol><li>En <strong>Análisis</strong>, elige la fuente activa en la barra superior. Abre una grabación
para seguir una traza o un informe. Para comparar condiciones y semillas, abre una campaña.
El mapa y el compositor usan la fuente correspondiente.</li>
<li>En <strong>+ Gráfica</strong> elige la familia y la magnitud. Para editar una gráfica existente,
activa su cabecera y usa <strong>⋯ → Configurar</strong>. Recupera el editor con
<strong>Configuración → Mostrar u ocultar lateral</strong>.</li>
<li>En <strong>Selección de datos</strong>, marca los elementos que entran en el cálculo.
En listas largas, busca por nombre o identificador y revisa el contador. <strong>Solo seleccionadas</strong>
mantiene la búsqueda. <strong>Todas</strong>, <strong>Ninguna</strong> e <strong>Invertir</strong>
actúan sobre las filas visibles habilitadas. Borra el filtro para actuar sobre la lista completa.
Plegar el grupo conserva la selección.</li>
<li>Para estudiar un episodio, escribe los límites de <strong>Intervalo temporal</strong> en segundos
o en minutos y segundos, por ejemplo 03:10 y 03:55 para 190–235 s. En campaña rellena ambos campos
o vacía ambos para usar el intervalo completo. Se incluyen los dos extremos. El zoom solo cambia la vista.</li>
<li>En <strong>Representación</strong>, elige las series individuales, la media o ambas cuando estén
disponibles. En <strong>Apariencia</strong>, ajusta el título, la cuadrícula y las marcas. En grabaciones
puedes mostrar la leyenda y, si las ejecuciones comparten el calendario, sombrear las interrupciones previstas.
El sombreado indica lo programado. Comprueba en la cronología qué informes llegaron.</li>
<li>Pulsa <strong>Añadir</strong> o <strong>Aplicar</strong> según indique el lateral. Durante el cálculo
se mantiene el resultado anterior. Puedes cancelar la operación. Comprueba qué consulta se representó en
<strong>⋯ → Información de la gráfica</strong>.</li></ol>
<h4>Organizar y leer los paneles</h4>
<p>Usa <strong>Subir</strong> y <strong>Bajar</strong> en el menú de cabecera. En grabaciones también
puedes arrastrar la cabecera sobre otro panel, cambiar la altura con el separador o usar
<strong>Duplicar</strong> para probar otra selección. Los botones de cabecera permiten plegar, maximizar
y restaurar. <strong>Eliminar panel</strong> o <strong>Quitar gráfica</strong> retira la vista y conserva
los datos. Guarda una <a href="#figures">configuración de figura</a> para recuperar la composición.</p>
<p>En <strong>Series</strong> puedes ocultar curvas y resaltar las que te interesen sin cambiar
la población de la media. Para excluir elementos del cálculo, desmárcalos en <strong>Selección de datos</strong>
y vuelve a aplicar. Una leyenda compartida puede identificar varias gráficas.</p>
<p>Los puntos indican muestras discretas. Un recuento puede verse por pasos, una observación aislada
como punto y una serie sin periodo conocido como puntos separados. Las líneas entre publicaciones
guían la lectura. Una interrupción de la serie puede deberse a falta de dato o a un cambio de traza
asociada. Si la gráfica está vacía, revisa el intervalo, las series ocultas, los estados y la presencia
del objeto o atributo. Comprueba también que la política exista en la condición y semilla elegidas.
Consulta la indicación de una opción deshabilitada y los <a href="#retention">datos conservados</a>.</p>
<h4>Procesamiento de informes</h4>
<p>Abre el SQLite completo y elige <strong>+ Gráfica → Cronología → Procesamiento de informes</strong>.
Filtra por política, sensor, traza o identificador de informe. Selecciona también <strong>Rechazo</strong>
y <strong>Duplicado</strong> si quieres ver esas decisiones. Para buscar informes sin traza asignada,
deja todas las trazas seleccionadas. Usa un identificador inequívoco para comparar el mismo informe.</p>
<ul><li><strong>Observación</strong> es el origen de la medida. <strong>Recepción</strong> es su llegada
al sistema. La diferencia incluye el tiempo de entrega.</li>
<li><strong>Incorporación</strong> indica cuándo la política procesa el informe aceptado. Puede haber
espera desde la recepción. Los rechazos y duplicados se sitúan en el instante de decisión.</li>
<li><strong>Publicación</strong> es la salida del estado global. La coincidencia temporal con una marca
de publicación no demuestra que incluya el informe. Para acreditarlo hace falta su identificador en la
traza publicada tras la incorporación.</li></ul>
<h4>Ciclo de vida de las trazas</h4>
<p>Selecciona las trazas y los eventos de interés. El <strong>alta</strong> crea una candidata.
La <strong>confirmación</strong> indica cuándo se cumple el criterio de confirmación de la traza y puede reconstruirse a partir
de las incorporaciones si hay historial suficiente. La <strong>primera publicación confirmada</strong>
es la primera salida en que ya figura confirmada. Puede ser posterior. Activa <strong>Cambio de estado
publicado</strong> para ver las transiciones observadas. La <strong>caducidad</strong> termina esa traza.</p>
<p><strong>Ejemplo de recuperación.</strong> En la grabación de Cartagena de 915 s, condición base, semilla
6200 y Grupos disponibles de 0,52 s, compara TR003 y TR005 entre 190 y 235 s. TR003 caduca a los
218 s. La nueva candidata TR005 aparece a los 229,214 s y se publica confirmada a los 231 s.
Contrasta el episodio con <strong>Cambios de traza asociada</strong> para la lancha de servicio.</p>""",
        "metrics": """<h4>GOSPA y sus componentes</h4>
<p>En <strong>+ Gráfica → GOSPA</strong>, la evolución temporal compara en cada publicación las posiciones
de referencia con las de las trazas confirmadas, incluidas las que siguen en predicción o perdidas.
El total se expresa en metros. Cuanto menor es, mejor concuerdan los conjuntos. Una referencia
vacía permite evaluar falsas trazas. Si falta la referencia, el valor queda sin calcular.</p>
<p>Con α = 2, <strong>Componentes de GOSPA</strong> distingue tres costes. La localización suma las
distancias de las parejas válidas elevadas a p. Cada referencia sin pareja genera una omisión y cada
estimación sin pareja una falsa traza. Con p = 2 y corte de 100 m, cada una de estas penalizaciones
vale 5 000 m². Una pareja a 100 m o más se contabiliza como una omisión y una falsa. La raíz
cuadrada de la suma de los tres costes da el GOSPA de ese instante.</p>
<p>En una grabación abre <strong>Componentes de GOSPA</strong>. El segundo selector conserva la
vista conjunta o aísla el coste de localización, de omisiones o de falsas trazas para la gráfica
y su exportación. La unidad es m elevada a p (m² para p = 2).</p>
<p>Elige <strong>Objetos omitidos</strong> o <strong>Falsas trazas</strong> para ver cantidades.
En campaña, <strong>Componentes (barras)</strong> apila los costes medios elegidos. Con los tres
componentes y el mismo soporte, la altura para p = 2 es la media de GOSPA al cuadrado. Elevar
la media de GOSPA al cuadrado puede dar otro resultado.</p>
<h4>Objetos, trazas y error</h4>
<p>Un objeto de referencia es una embarcación del escenario. Una traza es una estimación cuyo
identificador pertenece a una ejecución. La asignación GOSPA se resuelve en cada instante.
Una embarcación puede cambiar de pareja durante un cruce o tras caducar y reiniciarse su seguimiento.
Para seguirla entre políticas, elige el objeto. En una grabación, <strong>Cambios de traza asociada</strong>
cuenta cambios directos y retornos con otro identificador por publicación. Una primera pareja o
un retorno con el mismo identificador no suma un cambio.</p>
<p><strong>Contribución al error</strong> mantiene las parejas del conjunto completo. Selecciona los
objetos y el coste de localización, de omisión o total. En grabaciones puedes ver cada contribución
y la media de las elegidas con dato. En campaña se suman los costes de los objetos elegidos presentes
antes de resumirlos. Las falsas quedan aparte en el coste residual global. Con solo las parejas
guardadas puede conocerse la omisión aunque falten las posiciones para calcular la localización.</p>
<p>Para retirar objetos y recalcular la asignación usa <a href="#statistics">GOSPA por selección
de objetos</a>.</p>
<h4>Edad de la información (AoI)</h4>
<p>La edad, en segundos, mide el tiempo transcurrido desde la observación que sustenta el atributo
disponible. Proyectar una posición hace avanzar la estimación y conserva el origen de su medida.
Elige posición conjunta, posición radar, posición AIS, identidad AIS o clasificación EO/IR.
La posición por tipo de sensor usa el origen más reciente incorporado de ese tipo.
<strong>Varios atributos</strong> permite comparar sus ritmos de actualización.</p>
<p>Por traza estimada, en <strong>Representación</strong>, activa <strong>Series individuales</strong>
y <strong>Reconstruir entre publicaciones</strong> si quieres ver el recorrido entre los puntos publicados.
La opción está desactivada inicialmente. La línea usa el origen de cada observación y el momento de
incorporación registrado. Los saltos pueden caer entre publicaciones. No añade muestras estadísticas.
Se necesitan informes de una ejecución identificable por fuente. Si faltan tiempos, incorporaciones o
publicaciones intermedias, consulta los puntos disponibles. Usa los estados predeterminados o todos los
estados de una sola traza por ejecución. Con varias trazas se reconstruye la media por atributo.</p>
<ul><li><strong>Por traza estimada</strong> sigue el identificador elegido. Por defecto son elegibles
las trazas actualizadas, en predicción y perdidas. Con <strong>Estados</strong> puedes acotar estos
estados o incluir candidatas.</li>
<li><strong>Por objeto de referencia</strong> sigue en cada publicación la traza emparejada con
el objeto. Mientras el objeto esté presente y sin pareja, falta su edad.</li>
<li><strong>Publicación original</strong> recupera la media guardada para el atributo y el conjunto
original de trazas. Para identificar quién aporta cada edad se requieren estados individuales.</li></ul>
<p>En una grabación, <strong>Media de seleccionadas</strong> da el mismo peso a cada miembro elegible
con edad válida en esa publicación, por política y atributo. Una edad de cero es válida. Si todos
carecen de edad, la media queda sin valor. Activa <strong>Mostrar contribuyentes</strong> para ver
si una caída de la media coincide con la pérdida de miembros que aportaban edades altas.</p>
<h4>Disponibilidad, cobertura y contribuyentes</h4>
<p><strong>Contribuyentes</strong> cuenta miembros con edad válida. La <strong>disponibilidad</strong>
por traza u objeto divide ese recuento entre los miembros elegibles. La <strong>cobertura</strong>,
cuando esté disponible, mide qué fracción de los objetos elegibles tiene pareja, aunque le falte
el atributo. Con cuatro objetos presentes, tres parejas y dos edades AIS, la cobertura es 75 %,
la disponibilidad por objeto es 50 % y hay dos contribuyentes. Sin elegibles, la proporción queda
indefinida.</p>
<p>La disponibilidad original indica si había alguna edad del atributo en la publicación. Su media
temporal en campaña mide la fracción de publicaciones con dato. Con los resúmenes originales solo
se puede inferir el número de contribuyentes de posición conjunta si el recuento de confirmadas
y el indicador concuerdan.</p>
<h4>Cómo interpretar una actualización</h4>
<p>En la grabación de Cartagena de 915 s, condición base, semilla 6200 y Grupos disponibles de 0,52 s,
elige <strong>Evolución temporal de AoI → Clasificación EO/IR</strong>, por traza estimada,
solo TR002 y series individuales. Entre 58 y 60 s las edades del auxiliar en convoy son 7, 8 y 2 s.
El informe EO/IR observado a los 58 s llega a los 58,745739 s. A los 59 s el punto publicado sigue
usando el origen de 51 s. La línea reconstruida salta al incorporar la nueva medida a los 59,265739 s.
La primera publicación que la incluye es la de los 60 s. La edad de 2 s se calcula desde la observación.</p>
<p>Comprueba también los contribuyentes. En la misma grabación, entre 910 y 911 s caducan TR001 y
TR004. En posición conjunta la media original baja de 243,5 a 82,5 s al pasar de tres trazas a una.
La única que permanece, TR002, envejece de 81,5 a 82,5 s. La bajada de la media se debe al cambio de población.</p>
<p>Si una configuración incluye la evolución reconstruida, la línea muestra el envejecimiento y el
salto al incorporarse un dato más reciente, incluso entre dos publicaciones. Requiere orígenes,
incorporaciones e historial continuo. Si faltan, interpreta las muestras publicadas. El cálculo
estadístico usa las publicaciones y conserva sus valores originales.</p>""",
        "statistics": """<h4>Analizar una semilla y comparar políticas</h4>
<p>En <strong>Abrir campaña… → Resultados agregados…</strong> elige <code>campaign-summary.json</code>
junto a su <code>series.csv</code>. En <strong>+ Gráfica → GOSPA → Evolución temporal</strong>
elige la condición base de la campaña de Cartagena, semilla 6200 y Grupos disponibles de 0,52 s.
Pulsa <strong>Aplicar</strong>. Con una semilla, la media coincide con su valor en cada instante válido.
Marca también Inmediato y aplica de nuevo para comparar ambas políticas sobre la misma captura.</p>
<p>Con varias selecciones se usan las combinaciones disponibles y se separan escenarios, condiciones
y políticas. Cada política procesa los informes de la misma captura dentro de una condición y semilla.
Cambiar de condición modifica el experimento. En <strong>⋯ → Información de la gráfica</strong>
consulta <strong>Estadísticos</strong>, <strong>Observaciones</strong> y <strong>Exclusiones</strong>.
Revisa cuántas semillas aportan datos en cada grupo antes de comparar.</p>
<h4>¿Qué entra en cada media?</h4>
<ul><li><strong>Evolución temporal</strong> promedia las semillas con valor en cada instante. El número
puede cambiar durante la serie. Activa <strong>Semillas individuales</strong> para ver las realizaciones.</li>
<li><strong>Comparación de medias</strong> resume primero las publicaciones válidas del intervalo
para cada semilla y después da el mismo peso a cada resumen de semilla. Cada punto representa
una media de grupo. Sin semilla conocida, el resumen por ejecución se identifica como tal.</li>
<li>En AoI de campaña se usan las medias de edad publicadas. Una publicación con diez contribuyentes
y otra con uno pesan lo mismo dentro de una semilla si ambas tienen dato. Una ejecución más larga
tendría más peso si se juntasen todas las publicaciones en una sola media.</li></ul>
<h4>Dispersión e incertidumbre</h4>
<p>En <strong>Representación</strong> elige la medida que responda a tu pregunta.</p>
<ul><li><strong>P10–P90</strong> delimita el 80 % central de los resultados entre semillas mediante
los percentiles 10 y 90, interpolados linealmente. La banda describe su dispersión. En una curva
temporal se calcula por separado en cada instante.</li>
<li><strong>Desviación típica</strong> muestra la media más y menos una desviación muestral.
El <strong>IC del 95 %</strong> estima la incertidumbre de la media mediante la t de Student
con n − 1 grados de libertad y error estándar s/√n. Requiere al menos dos semillas válidas
e independientes. En series temporales, el intervalo se refiere a cada instante por separado.</li>
<li><strong>Distribución por semillas (cajas)</strong> requiere varias semillas. La caja va del
primer al tercer cuartil y la línea interior indica la mediana. Los bigotes llegan a los datos
extremos dentro de 1,5 veces la amplitud de la caja por debajo y por encima de sus bordes.
Los puntos exteriores siguen formando parte de la muestra.</li></ul>
<h4>Diferencias pareadas de GOSPA</h4>
<p>Elige <strong>Política de referencia</strong> y una o varias <strong>Políticas comparadas</strong>.
Para cada escenario, condición y semilla con captura compatible se resta el GOSPA de referencia al
de la política evaluada en los instantes válidos comunes. Se promedian esas diferencias dentro de
cada par y después entre pares válidos. El IC, si se activa, se calcula sobre esas diferencias por
semilla. El signo negativo favorece a la evaluada, el positivo a la referencia. Cero indica igualdad
de medias en el soporte común, aunque difieran las curvas.</p>
<p>En el ejemplo completo de 6200, con Inmediato como referencia, Grupos disponibles da aproximadamente
+0,193 m. Al invertir las políticas se invierte el signo. Una sola semilla describe ese caso.</p>
<h4>Reevaluar sin el mercante fondeado</h4>
<p>Abre la grabación de referencia o usa <strong>Abrir campaña… → Estados conservados…</strong>
y elige el manifiesto. En <strong>Análisis por objeto → GOSPA por selección de objetos</strong>
marca la condición, semilla y política del ejemplo si aparecen. Deja marcadas todas las embarcaciones
salvo el mercante en <strong>Objetos incluidos en el cálculo</strong>. Activa las curvas del conjunto
completo y de la selección. Aplica la consulta para todo el intervalo.</p>
<p>En cada publicación se retiran la referencia desmarcada y, si la tenía, su estimación emparejada
en la asignación original. Las falsas residuales permanecen. Se vuelve a resolver la asignación
con los elementos restantes. El seguimiento registrado permanece intacto. En este ejemplo, la media
pasa de 69,663 a 43,850 m. La diferencia refleja la reevaluación del conjunto.</p>
<h4>Sensibilidad a la distancia de corte</h4>
<p>Elige <strong>GOSPA según la distancia de corte</strong> con posiciones de referencia y estimaciones
individuales. Un corte mayor admite parejas más distantes y eleva la penalización por omisión o falsa.
En grabaciones se compara la evolución temporal para los cortes elegidos. En campaña, el eje horizontal
recorre al menos dos cortes positivos en metros en la vista de curvas. Puedes añadir otro valor y mostrar medias o semillas
individuales. Compara 50, 75, 100, 150 y 200 m con el corte original de 100 m. En cada caso se recalcula
la asignación con p y α fijos, sin volver a ejecutar el seguimiento.</p>
<p>En <strong>Estados conservados</strong>, elige la sensibilidad al corte o <strong>GOSPA por selección
de objetos</strong>. En <strong>Representación → Diferencias pareadas</strong> selecciona la política de
referencia, las políticas comparadas y uno o varios cortes positivos. Para comparar solo la selección,
desmarca <strong>GOSPA del conjunto completo</strong>. Cada diferencia es la política evaluada menos la
referencia para la misma condición, semilla y corte. Un valor negativo significa menor GOSPA en la
evaluada. Puedes activar el intervalo de confianza del 95 %, el símbolo y los valores en la figura.</p>""",
    },
    "en": {
        "study": """<h4>Set up a chart</h4>
<ol><li>In <strong>Analysis</strong>, choose the active source in the top bar. Open a recording to
follow a track or report. Open a campaign to compare conditions and seeds. The map and figure editor
use the corresponding source.</li>
<li>Under <strong>+ Chart</strong>, choose the family and quantity. To edit an existing chart,
select its header and choose <strong>⋯ → Configure</strong>. Restore the editor with
<strong>Settings → Toggle side panel</strong>.</li>
<li>Under <strong>Data selection</strong>, tick the items to include in the calculation. In long
lists, search by name or identifier and check the count. <strong>Selected only</strong> keeps the
search filter. <strong>All</strong>, <strong>None</strong> and <strong>Invert</strong> act on the
visible enabled rows. Clear the filters to act on the whole list. Collapsing a group preserves
your choices.</li>
<li>To examine an episode, enter the <strong>Time interval</strong> in seconds or minutes and seconds,
for example 03:10 and 03:55 for 190–235 s. For campaigns, fill in both fields or clear both to use
the full interval. Both endpoints are included. Zooming changes only the view.</li>
<li>Under <strong>Display</strong> or <strong>Representation</strong>, choose individual series,
the mean or both where available. Under <strong>Appearance</strong>, adjust the title, grid and markers.
For recordings, you can show the legend and shade scheduled outages if the runs share a schedule.
The shading shows the plan. Check the timeline to see which reports arrived.</li>
<li>Click <strong>Add</strong> or <strong>Apply</strong> as shown in the side panel. The previous
result stays visible during calculation. You can cancel the operation. Check the query behind the
plot under <strong>⋯ → Chart information</strong>.</li></ol>
<h4>Organise and read panels</h4>
<p>Choose <strong>Move up</strong> or <strong>Move down</strong> in the header menu. For recordings,
you can also drag a header onto another panel, adjust the height with the splitter or choose
<strong>Duplicate</strong> to try a different selection. Use the header buttons to collapse, maximise
and restore a panel. <strong>Remove panel</strong> or <strong>Remove chart</strong> closes the view
and preserves the data. Save a <a href="#figures">figure configuration</a> to recover the layout.</p>
<p>Under <strong>Series</strong> you can hide or highlight curves while preserving the population
used for the mean. To exclude items from the calculation, untick them under <strong>Data selection</strong>
and apply the query again. A shared legend can identify series across several plots.</p>
<p>Points represent discrete samples. Counts may appear as steps, isolated values as points and
series with an unknown period as separate points. Lines between publications guide the eye.
A gap may indicate missing data or a change of matched track. If a plot is empty, check the interval,
hidden series, track states and presence of the object or attribute. Check that the selected condition
and seed include the policy. Read the hint on a disabled option and check the
<a href="#retention">retained data</a>.</p>
<h4>Report processing</h4>
<p>Open the full SQLite recording and choose <strong>+ Chart → Timeline → Report processing</strong>.
Filter by policy, sensor, track or report ID. Include <strong>Rejection</strong> and
<strong>Duplicate</strong> to see those decisions. To find reports without an assigned track,
leave all tracks selected. Use an unambiguous ID to compare the same report across policies.</p>
<ul><li><strong>Observation</strong> marks the origin of the measurement. <strong>Reception</strong>
marks its arrival at the system. The difference includes delivery time.</li>
<li><strong>Incorporation</strong> marks when the policy processes an accepted report. It may wait
after reception. Rejections and duplicates appear at the decision time.</li>
<li><strong>Publication</strong> marks a global state update. A coincident publication tick alone
cannot establish that it includes the report. That requires the report ID in the published track
after incorporation.</li></ul>
<h4>Track life cycle</h4>
<p>Select tracks and events. <strong>Creation</strong> starts a candidate. <strong>Confirmation</strong>
marks when the track meets the confirmation criterion and can be reconstructed from incorporations given
sufficient history. The <strong>First confirmed publication</strong> is the first output showing it
as confirmed. This may occur later. Enable <strong>Published state change</strong> to see observed
transitions. <strong>Expiry</strong> ends that track.</p>
<p><strong>Recovery example.</strong> In the 915 s Cartagena baseline recording, seed 6200, Available
groups at 0.52 s, compare TR003 and TR005 from 190 to 235 s. TR003 expires at 218 s. The new
candidate TR005 starts at 229.214 s and is published as confirmed at 231 s. Compare this with
<strong>Associated track changes</strong> for the service boat (Lancha de servicio).</p>""",
        "metrics": """<h4>GOSPA and its components</h4>
<p>Under <strong>+ Chart → GOSPA</strong>, the time series compares the reference positions at each
publication with those of confirmed tracks, including tracks still in prediction or lost. The total
is in metres. Lower values indicate closer agreement between sets. An empty reference set allows
false tracks to be evaluated. A missing reference leaves GOSPA unavailable.</p>
<p>For α = 2, <strong>GOSPA components</strong> separates three costs. Localisation sums the distances
of valid pairs raised to p. Each unmatched reference incurs an omission and each unmatched estimate
a false track. With p = 2 and a cutoff of 100 m, each penalty is 5,000 m². A pair at or beyond
100 m counts as one omission and one false track. The square root of the sum of all three costs
gives GOSPA at that instant.</p>
<p>In a recording open <strong>GOSPA components</strong>. Use the second selector to keep all three
costs together or isolate the localisation, omission or false track cost for plotting and export.
The unit is metres raised to p (m² for p = 2).</p>
<p>Choose <strong>Missed objects</strong> or <strong>False tracks</strong> to see counts.
In a campaign, <strong>Components (bars)</strong> stacks the selected mean costs. With all three
components on the same valid samples and p = 2, the height is the mean of squared GOSPA.
Squaring the mean GOSPA can give a different result.</p>
<h4>Objects, tracks and error</h4>
<p>A reference object is a vessel in the scenario. A track is an estimate whose ID belongs to one run.
GOSPA solves the assignment at each instant. A vessel can change partners during a crossing or when
tracking expires and starts again. Select the object to follow it across policies. In recordings,
<strong>Associated track changes</strong> counts direct switches and returns with a different ID
per publication. An initial match or a return with the same ID adds no change.</p>
<p><strong>Contribution to error</strong> retains the full-set matches. Select objects and choose
localisation, omission or total cost. In recordings you can see individual contributions and the
mean across selected objects with data. Campaigns sum the costs of selected objects present at
each instant before summarising them. False tracks remain in the separate global residual cost.
Stored matches can reveal omissions even when positions for localisation are missing.</p>
<p>To remove objects and recalculate the assignment, use <a href="#statistics">GOSPA by object selection</a>.</p>
<h4>Age of information (AoI)</h4>
<p>Age in seconds measures time since the observation supporting the available attribute.
Projecting a position advances the estimate while preserving the measurement origin. Choose joint
position, radar position, AIS position, AIS identity or EO/IR classification. Position by sensor type
uses the latest incorporated origin of that type. Choose <strong>Multiple attributes</strong> to
compare update rates.</p>
<p>For estimated tracks, under <strong>Representation</strong>, enable <strong>Individual series</strong>
and <strong>Reconstruct between publications</strong> to see the evolution alongside published points.
This option is off by default. Lines use observation times and recorded incorporation times.
Jumps can fall between publications. This adds no statistical samples. Each source needs reports from
one identifiable run. If timing, incorporations or intermediate reports are missing, use the available
published points. Use the default states or all states of a single track per run. Multiple tracks
produce a reconstructed mean per attribute.</p>
<ul><li><strong>By estimated track</strong> follows the selected ID. Updated, predicted and lost
tracks are eligible by default. Under <strong>States</strong> you can narrow those states or include
candidates.</li>
<li><strong>By reference object</strong> follows the track matched to the object at each publication.
A present object without a match has no age.</li>
<li><strong>Original publication</strong> retrieves the stored mean for the attribute and the original
track population. Identifying which tracks supplied each age requires individual states.</li></ul>
<p>In a recording, <strong>Mean of selected</strong> gives equal weight to eligible members with a valid
age at that publication, per policy and attribute. Zero is a valid age. If all ages are missing, the mean
is undefined. Enable <strong>Show contributors</strong> to see whether a decrease in mean age coincides
with the loss of members that contributed high ages.</p>
<h4>Availability, coverage and contributors</h4>
<p><strong>Contributors</strong> counts members with a valid age. Track or object <strong>availability</strong>
divides this count by the eligible population. <strong>Coverage</strong>, where available, measures
the fraction of eligible objects with a match, even if the attribute is missing. With four present
objects, three matches and two AIS ages, coverage is 75%, availability by object is 50% and there
are two contributors. Without eligible members, the fraction is undefined.</p>
<p>Original availability indicates whether any age for the attribute was available at a publication.
Its time average in a campaign measures the fraction of publications with data. The original summaries
only support inferring contributor counts for joint position, provided the confirmed count and the
availability flag agree.</p>
<h4>Reading an update</h4>
<p>In the 915 s Cartagena baseline recording, seed 6200, Available groups at 0.52 s,
choose <strong>AoI over time → EO/IR classification</strong>, by estimated track, TR002 only,
individual series. From 58 to 60 s the tender (Auxiliar en convoy) shows ages of 7, 8 and 2 s.
The EO/IR report observed at 58 s arrives at 58.745739 s. The published point at 59 s still uses
the origin at 51 s. The reconstructed line jumps when the new measurement is incorporated at 59.265739 s.
The first publication to include it is at 60 s. The age of 2 s is measured from observation.</p>
<p>Check contributors too. In the same recording TR001 and TR004 expire between 910 and 911 s.
The original joint position mean falls from 243.5 to 82.5 s as the count drops from three tracks to one.
The only remaining track, TR002, ages from 81.5 to 82.5 s. The population change explains the falling mean.</p>
<p>If a configuration includes reconstructed evolution, the line shows ageing and the jump when a
more recent observation is incorporated, even between publications. This requires origins,
incorporations and continuous history. If these are missing, use the published samples.
Statistics use the publications and retain their original values.</p>""",
        "statistics": """<h4>Study one seed and compare policies</h4>
<p>Under <strong>Open campaign… → Aggregate results…</strong>, choose <code>campaign-summary.json</code>
with <code>series.csv</code> alongside it. Under <strong>+ Chart → GOSPA → Time series</strong>,
select the Cartagena campaign baseline, seed 6200 and Available groups at 0.52 s.
Click <strong>Apply</strong>. With one seed, the mean equals its value at each valid instant.
Also tick Immediate and apply again to compare both policies on the same capture.</p>
<p>With multiple selections the chart uses the available combinations and keeps scenarios, conditions
and policies separate. Within a condition and seed, each policy processes reports from the same
capture. Changing the condition changes the experiment. Under <strong>⋯ → Chart information</strong>,
check <strong>Statistics</strong>, <strong>Observations</strong> and <strong>Exclusions</strong>.
Check how many seeds contribute to each group before comparing them.</p>
<h4>What goes into each mean?</h4>
<ul><li><strong>Time series</strong> averages seeds with a value at each instant. Their number can vary
over time. Enable <strong>Individual seeds</strong> to see each realisation.</li>
<li><strong>Mean comparison</strong> first summarises the valid publications in the interval for
each seed, then gives equal weight to the seed summaries. Each point represents a group mean.
When seeds are unknown the display identifies summaries by run.</li>
<li>Campaign AoI uses the published mean ages. Publications with ten contributors and with one
contributor carry equal weight within a seed if both have data. Pooling all publications in a single
mean would give more weight to longer runs.</li></ul>
<h4>Spread and uncertainty</h4>
<p>Under <strong>Representation</strong>, choose a measure that fits the question.</p>
<ul><li><strong>P10–P90</strong> spans the central 80% of results across seeds using linearly
interpolated 10th and 90th percentiles. The band describes their spread. On a time series it is
calculated separately at each instant.</li>
<li><strong>Standard deviation</strong> shows the mean plus and minus one sample standard deviation.
The <strong>95% CI</strong> estimates uncertainty in the mean with Student’s t distribution, n − 1
degrees of freedom and standard error s/√n. It requires at least two valid independent seeds.
On a time series each interval applies to a single instant.</li>
<li><strong>Seed distribution (boxes)</strong> requires multiple seeds. The box spans the first
to third quartiles and the inner line marks the median. Whiskers reach the outermost observations
within 1.5 box heights below and above the box edges. Points beyond the whiskers remain in the sample.</li></ul>
<h4>Paired GOSPA differences</h4>
<p>Choose a <strong>Reference policy</strong> and one or more <strong>Compared policies</strong>.
For each scenario, condition and seed with a compatible capture, reference GOSPA is subtracted from
the evaluated policy’s GOSPA at common valid instants. Differences are averaged within each pair
and then across valid pairs. The optional CI uses those per-seed differences. Negative favours
the evaluated policy, positive favours the reference. Zero means equal averages on the common
samples, even if the curves differ.</p>
<p>In the full seed 6200 example with Immediate as reference, Available groups gives about +0.193 m.
Exchanging the policies reverses the sign. One seed describes that particular case.</p>
<h4>Re-evaluate without the anchored merchant vessel</h4>
<p>Open the reference recording or use <strong>Open campaign… → Retained states…</strong> and select
the manifest. Under <strong>Object analysis → GOSPA by object selection</strong>, select the example
condition, seed and policy where displayed. Leave all vessels except the anchored merchant vessel
(Mercante fondeado) ticked under <strong>Objects included in calculation</strong>. Enable the full
and selected set curves. Apply the query to the full interval.</p>
<p>At each publication, the unticked reference and its originally matched estimate, if any, are removed.
Residual false tracks remain. A new assignment is calculated on the remaining sets. The recorded
tracking remains intact. In this example the mean falls from 69.663 to 43.850 m. The difference
reflects the re-evaluation of the set.</p>
<h4>Cutoff sensitivity</h4>
<p>Choose <strong>GOSPA by cutoff distance</strong> with individual reference and estimated positions.
A larger cutoff permits more distant matches and raises the penalty for each omission or false track.
Recordings compare the time series at the selected cutoffs. In campaigns the horizontal axis spans
at least two positive cutoffs in metres for curves. You can add another value and show means or individual seeds.
Compare 50, 75, 100, 150 and 200 m with the original 100 m cutoff. Each case recalculates the
assignment with fixed p and α, preserving the original tracking.</p>
<p>With retained states, select cutoff sensitivity or GOSPA by object selection. Under
<strong>Representation → Paired differences</strong> select the reference policy, compared policies
and one or more positive cutoffs. Clear <strong>Full-set GOSPA</strong> to compare only the selection.
Each difference is the evaluated policy minus the reference for the same condition, seed and cutoff.
Negative values mean lower GOSPA for the evaluated policy. You can enable the 95% confidence interval,
choose the figure symbol and show values in the figure.</p>""",
    },
}
