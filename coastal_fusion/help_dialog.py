"""Bilingual help for the current three-workspace desktop."""
from html import escape
from math import ceil

from PySide6 import QtCore, QtGui, QtSvg, QtWidgets

from .help_charts import CHART_HELP
from .i18n import language, register_translations, signals, tr


register_translations({"Contents": "Índice", "Search help": "Buscar en la ayuda",
                       "Next match": "Siguiente coincidencia", "No matches in help": "Sin coincidencias en la ayuda"})

# Small outline glyphs on the same 24-unit grid, adapted to the text colour.
_SECTIONS = (
    ("simulator", "Simulador y creación de escenarios", "Simulator and scenario creation",
     "M3 13h18l-3 5H7l-4-5Zm5 0V8h8v5m-6-5V5h4v3M3 21h18"),
    ("policies", "Modos de funcionamiento y políticas temporales", "Operating modes and timing policies",
     "M12 3a9 9 0 1 1 0 18 9 9 0 0 1 0-18Zm0 4v5l3 2"),
    ("map", "Mapa y herramientas", "Map and tools",
     "m3 5 6-2 6 2 6-2v16l-6 2-6-2-6 2V5Zm6-2v16m6-14v16"),
    ("sources", "Fuentes e Inspector", "Sources and Inspector",
     "M12 3a9 9 0 1 1 0 18 9 9 0 0 1 0-18Zm0 4a5 5 0 1 0 5 5m-5 0 7-7m-7 7h.01"),
    ("maintenance", "Seguimiento y mantenimiento de trazas", "Tracking and track maintenance",
     "M5 18l6-9 4 4 4-7M5 17a1 1 0 1 0 0 2 1 1 0 1 0 0-2Zm6-9a1 1 0 1 0 0 2 1 1 0 1 0 0-2Zm"
     "4 4a1 1 0 1 0 0 2 1 1 0 1 0 0-2Zm4-7a1 1 0 1 0 0 2 1 1 0 1 0 0-2Z"),
    ("recordings", "Grabaciones y almacenamiento", "Recordings and storage",
     "M5 6q0-3 7-3t7 3q0 3-7 3T5 6Zm0 0v12q0 3 7 3t7-3V6M5 12q0 3 7 3t7-3"),
    ("analysis", "Análisis y comparación de variantes", "Analysis and variant comparison",
     "M3 4v16h18M6 16l4-6 4 3 6-7M6 12l4 4 4-5 6 3"),
    ("metrics", "Métricas: GOSPA y AoI", "Metrics: GOSPA and AoI",
     "M6 3h12v18H6V3Zm3 4h6v3H9V7Zm0 7h1m4 0h1m-6 3h1m4 0h1"),
    ("study", "Análisis científico y selecciones", "Scientific analysis and selections",
     "M4 4v16h17M7 16l5-6 4 3 4-8M7 7h1"),
    ("statistics", "Poblaciones, intervalos y sensibilidad", "Populations, intervals and sensitivity",
     "M3 19h18M6 16V9h3v7zm5 0V4h3v12zm5 0v-5h3v5z"),
    ("figures", "Composición, recetas y exportación", "Composition, recipes and export",
     "M3 4h18v16H3zM3 10h18M11 10v10"),
    ("retention", "Campañas y conservación de datos", "Campaigns and data retention",
     "M4 5h16v5H4zM4 14h16v5H4zM7 7h2M7 16h2"),
    ("batch-runs", "Ejecución por lotes", "Batch execution",
     "m3 7 9-4 9 4-9 4-9-4Zm0 5 9 4 9-4M3 17l9 4 9-4"),
    ("windows", "Ventanas, paneles y atajos", "Windows, panels and shortcuts",
     "M3 4h18v16H3V4Zm0 5h18m-6 0v11M6 6.5h2"),
)

_HELP = {
    "es": {
        **CHART_HELP["es"],
        "figures": """<h4>Preparar y ordenar los paneles</h4>
<ol><li>En <strong>+ Gráfica</strong> elige la magnitud, los datos y el intervalo. Pulsa
<strong>Añadir</strong>. Para revisar una curva, usa <strong>⋯ → Configurar</strong> y
<strong>Aplicar</strong>. Espera al resultado y pulsa <strong>Componer y exportar…</strong>.</li>
<li>En <strong>Gráficas incluidas</strong> marca las que quieras publicar. Usa las flechas o Alt + ↑/↓
para ordenarlas. <strong>+ Añadir gráfica</strong> abre otra vista de la misma fuente.</li>
<li>En <strong>Distribución</strong> elige las columnas y si un panel ocupa toda la fila.
Define el tamaño en milímetros. En <strong>Títulos → Gráfica</strong> elige el panel, nómbralo
y edita aparte el título y el subtítulo de la figura.</li></ol>
<h4>Insertar un mapa junto a las curvas</h4>
<p>Parte de una grabación SQLite completa. Los estudios de campaña y los compactos permiten componer
curvas, pero el mapa necesita la grabación. En el compositor de esa grabación sigue estos pasos.</p>
<ol><li>Elige <strong>+ Añadir gráfica → Mapa y escenario → Mapa de análisis</strong>.
Selecciona la política y pulsa <strong>Aplicar</strong>. En <strong>Capas</strong> activa las
posiciones estimadas, la referencia grabada y los rastros. Elige trazas y objetos.</li>
<li>En <strong>Rastros</strong> prueba 20 s de duración y 1 s de paso. Aplica, encuadra con la
rueda y el arrastre y pulsa <strong>Añadir</strong>. Coloca el mapa encima de las curvas.</li>
<li>Selecciona el mapa en la lista y pulsa <strong>Configurar mapa…</strong>. Ajusta el instante
o el muestreo. En <strong>Ajustar etiquetas</strong> elige un elemento, activa <strong>Fijar centro
de etiqueta</strong> e indica porcentajes desde la izquierda y desde arriba. Confirma con
<strong>Aplicar al mapa</strong>. Conserva los créditos. Prueba el <a href="#analysis">cruce a los 81 s</a>.</li></ol>
<h4>Vincular ejes y configurar leyendas</h4>
<ul><li>Para alinear GOSPA y AoI, elige una columna y <strong>Alinear áreas de trazado</strong>.
En <strong>Ejes y escalas</strong> selecciona cada curva y escribe el mismo nombre en
<strong>Grupo temporal</strong>. Deben compartir intervalo. Conserva sus escalas verticales en metros
y segundos. Para comparar mapas usa <strong>Grupo de encuadre</strong>. Vacía el campo para desvincular.</li>
<li>En <strong>Ajustes avanzados… → Ejes del panel</strong> edita inicio y fin, mínimo y máximo
en las unidades originales y título de la magnitud, según la vista. Los límites afectan al grupo
vinculado. Un <strong>Grupo de escala</strong> común enlaza magnitudes compatibles.
<strong>Ajustar a los datos</strong> y <strong>Escala automática</strong> restablecen los ejes.
El encuadre conserva la consulta original.</li>
<li>En <strong>Distribución y estilo</strong> ajusta <strong>Marcas objetivo por eje</strong> para
la figura. La graduación se adapta al espacio. Ajusta margen, separación, paleta y grosores.
Separa los pesos de las columnas con espacios.</li>
<li>En <strong>Apariencia → Estilo de las series…</strong> ajusta las curvas.
En <strong>Leyenda → Personalizar leyenda…</strong> elige <strong>Por atributo de AoI</strong>
para combinar marcador y línea de cada atributo. Renombra, agrupa u oculta entradas sin quitar datos.
Comparte leyendas coincidentes o restablece las entradas originales.</li></ul>
<h4>Señalar una medida, un umbral o un episodio</h4>
<p>En <strong>Títulos → Gráfica</strong> elige una curva temporal y pulsa <strong>Anotar…</strong>.
Confirma la marca, revisa la vista previa y usa <strong>Editar…</strong> o <strong>Quitar</strong> para corregirla.</p>
<ul><li><strong>Llamada con flecha.</strong> En el <a href="#metrics">ejemplo de clasificación de TR002</a>
escribe 60 en <strong>Instante (s)</strong>, 2 en <strong>Y original</strong> y «Clase actualizada» en
<strong>Etiqueta</strong>. Desplaza el texto con Δx y Δy en puntos. La flecha señala la publicación.
Para ver el salto anterior, activa <strong>Representación → Series individuales → Reconstruir entre
publicaciones</strong> en la gráfica de AoI por traza antes de componer.</li>
<li><strong>Muestra publicada</strong> obtiene el valor de la serie en un instante con dato.
Para <strong>Texto libre</strong> escribe instante, ordenada y etiqueta.
Para una <strong>Referencia horizontal</strong> introduce el umbral en las unidades originales.</li>
<li>Con <strong>Instante</strong> marca un segundo de simulación. Para un <strong>Intervalo sombreado</strong>
introduce el inicio y un fin posterior. Para señalar una decisión, incluye la cronología y elige
<strong>Acontecimiento registrado → Registro</strong>. Activa <strong>También en el grupo temporal</strong>
para extender el instante, intervalo o acontecimiento a las gráficas vinculadas.</li></ul>
<h4>Guardar, recuperar y exportar</h4>
<ol><li>Ajusta tipografía, fondo y altura relativa de las filas. El zoom de la vista previa conserva
el tamaño de salida. Revisa <strong>Avisos</strong> y amplía la figura si hay recortes.</li>
<li><strong>Guardar configuración…</strong> (Ctrl+S) escribe una receta JSON con el diseño, las selecciones
y las huellas de las fuentes. Conserva también los datos. En otra sesión usa <strong>Abrir figura guardada…</strong>.
Si cambia la ruta, localiza el mismo archivo. Un archivo modificado puede fallar la comprobación de identidad.
Dentro del estudio, <strong>Volver a las gráficas</strong> permite salir del editor y
<strong>Configuración → Retomar composición</strong> recupera la composición abierta.</li>
<li>En <strong>Exportación</strong> selecciona PDF vectorial, SVG, PNG o CSV de datos.
Puedes acompañar la imagen con los datos en CSV y el JSON editable. Espera a que se actualice la
vista previa, pulsa el botón de exportación, elige un nombre libre y comprueba la confirmación.</li></ol>""",
        "retention": """<p>Desde <strong>Herramientas → Campaña experimental…</strong> elige el escenario,
una carpeta nueva con permiso de escritura, semillas, condiciones, políticas y perfil. Las listas usan
espacios y los parámetros del ejecutor usan punto decimal. Pulsa <strong>Comprobar plan</strong>.
Revisa el número de capturas, variantes y excepciones antes de confirmar la ejecución.</p>
<p>El manifiesto <code>campaign-summary.json</code> describe las ejecuciones y enlaza sus archivos.
Conserva la carpeta con <code>series.csv</code> para consultar las métricas publicadas. Elige el perfil
según las preguntas que quieras responder después.</p>
<ul><li><strong>Series y resúmenes.</strong> Conserva resultados por publicación y metadatos de campaña.
Permite estadísticas, gráficas y comparaciones compatibles. Las medias no permiten reconstruir posiciones.</li>
<li><strong>Estados compactos por publicación.</strong> Añade archivos <code>.cfc</code> con estados,
edades, parejas y referencias para atribución y reevaluación. Abre los archivos desde
<strong>Análisis → Abrir captura compacta…</strong> o compara varios archivos con
<strong>Abrir campaña… → Comparar capturas…</strong>. Es el perfil predeterminado para lotes nuevos. Faltan los mensajes originales, las covarianzas y la cronología causal entre publicaciones.</li>
<li><strong>SQLite completo.</strong> Conserva la grabación detallada para inspección, reproducción de
resultados y mapas. Elígelo para seguir un informe desde la observación hasta la publicación,
reconstruir AoI entre publicaciones o examinar las covarianzas. La creación de un compacto
también necesita espacio temporal.</li>
<li><strong>Mixto.</strong> Para conservar la semilla 41 en todas las condiciones, incluye 41 en el plan,
elige compactos y escribe 41 en <strong>Semillas completas (todas las condiciones)</strong>.
Para una sola condición usa
<code>41:baseline</code> en las excepciones por condición. Las demás capturas siguen el perfil seleccionado.
En <strong>Abrir campaña… → Estados conservados…</strong> elige <code>campaign-summary.json</code> para consultar solo las capturas con estados.
Conserva el manifiesto con sus archivos e incluye cada ejecución una sola vez.</li></ul>
<p>Para interrumpir, pulsa <strong>Pausar tras las capturas activas</strong> y espera la confirmación.
Conserva la carpeta entera. Para continuar elige <strong>Reanudar lote guardado</strong> y la carpeta original.
Se comprueba el plan y se reutiliza el trabajo verificado. Si hay un error de integridad, revisa el registro
y recupera los archivos correspondientes antes de volver a intentarlo.</p>""",
        "simulator": """<p>En <strong>Simulador</strong>, selecciona un escenario de la lista o usa
<strong>Abrir otro escenario…</strong> para elegir un archivo. En Configuración puedes cambiar la carpeta de
escenarios o perfiles. Edita el escenario desde Edición o desde Archivo → Parámetros del escenario….
Al crear el primer objeto, el centro geográfico visible fija la referencia local. Cargar un escenario conserva
su referencia. Vista → Ir a puerto o zona… cambia el encuadre del mapa.</p>
<p>Configura las posiciones y el movimiento de las embarcaciones. Activa la recepción en Consola y pulsa Iniciar
en Simulador. Durante la ejecución puedes consultar los valores. Los campos estructurales quedan en lectura.
Detener devuelve el Simulador a la escena inicial editable. La Consola y la grabación conservan los resultados.
Reiniciar recupera las condiciones iniciales.</p>
<h4>Embarcaciones y rutas</h4>
<p><strong>Añadir embarcación</strong> y <strong>F5</strong> abren el mismo formulario con el Simulador detenido.
Si activas <strong>Dibujar velocidad inicial</strong>, arrastra con el botón central para definir rumbo y velocidad
y confirma con el derecho. La longitud de la flecha usa el horizonte de vectores de Preferencias. Un arrastre nulo fija
velocidad cero y Escape cancela. <strong>Editar vector de velocidad</strong> aplica el gesto a una embarcación existente
y conserva su posición y ruta. Una ruta activa o una orden en t = 0 pueden determinar el movimiento al iniciar.</p>
<ul>
<li><strong>Puntos de paso.</strong> En Rutas, selecciona una embarcación. La tabla muestra las coordenadas y la velocidad
del tramo que llega a cada punto. El mapa muestra la ruta. Al llegar al último punto, la embarcación se detiene, continúa recto
o vuelve al primer punto, según la opción seleccionada. Aplicar velocidad permite elegir toda la ruta o solo los tramos
seleccionados. Si la embarcación está detenida, indica una velocidad para poder confirmar la ruta.
Vaciar ruta pide confirmación y elimina sus puntos de paso.</li>
<li><strong>Maniobras temporizadas.</strong> Rutas muestra los instantes y las órdenes de la embarcación seleccionada,
con el rumbo y la velocidad cuando están especificados. Puedes editar esta programación desde la misma pestaña.</li>
<li><strong>Movimiento libre.</strong> Rutas muestra el rumbo y la velocidad iniciales de las embarcaciones sin puntos de
paso ni maniobras. El ruido del movimiento libre puede alterar la trayectoria mientras navegan sin una ruta activa.</li>
</ul>
<p><strong>Visibilidad de rutas</strong> controla qué rutas y trayectorias nominales se dibujan.
Puedes verlas todas, solo la seleccionada u ocultarlas.</p>
<h4>Programar maniobras en Rutas</h4>
<p>Con el Simulador detenido, selecciona una embarcación y pulsa <strong>Añadir maniobra…</strong>. Elige la acción
y el instante en segundos simulados. Para cambiar o quitar una orden, selecciona su fila y pulsa
<strong>Editar maniobra…</strong> o <strong>Eliminar maniobra</strong>.</p>
<ul>
<li><strong>Rumbo guiado</strong> fija un rumbo objetivo y permite elegir una velocidad o mantener la del instante de la maniobra.</li>
<li><strong>Detenerse</strong> ordena reducir la velocidad a cero.</li>
<li><strong>Ir al punto</strong> usa coordenadas locales Este/Norte y permite detenerse al llegar. Con velocidad
automática se usa la mayor entre la velocidad actual y 5 m/s, sujeta al límite del escenario.</li>
<li><strong>Velocidad directa</strong> fija velocidad y rumbo en el instante programado. Se utiliza para embarcaciones
sin ruta por puntos de paso.</li>
</ul>
<p>Las órdenes guiadas respetan los límites de movimiento del escenario y pueden convivir con una ruta por puntos.
Los puntos guían hasta la primera orden que toma el control. Deshacer y Rehacer incluyen los cambios de programación.
Usa <strong>Archivo → Guardar escenario como…</strong> para guardar el resultado.</p>
<p>Cuando está disponible, la línea discontinua de la escena preparada muestra la trayectoria nominal hasta la
duración configurada. La previsión se calcula sin ruido de movimiento y la trayectoria recorrida durante la simulación
puede diferir.</p>
<p>Las opciones AIS habituales son A, B SO, B CS y Sin AIS. En Embarcaciones → Ajustes avanzados,
<strong>Usar cadencia del receptor</strong> activa el intervalo definido en Sensores → Cadencia experimental (s).</p>""",
        "policies": """<h4>Recepción y procesamiento</h4>
<p>La Consola escucha en <code>127.0.0.1</code>. Acepta el Simulador y otras fuentes SAPIENT que se ejecuten
en el mismo equipo. Con la recepción detenida, elige la política en Configuración → Configuración avanzada de la Consola….
La selección se aplica al activar la recepción, incluso con el Simulador ya en marcha. La grabación guarda la política
y su parámetro, si corresponde.</p>
<ul>
<li><strong>Inmediato.</strong> Incorpora los informes completos y admisibles sin espera programada.</li>
<li><strong>Por grupos disponibles.</strong> Espera al cierre de la ventana receptora, de 0,52 s por defecto,
desde que se recibe completo el primer informe admisible del grupo.</li>
<li><strong>Por ciclos.</strong> Acumula los informes hasta el límite del intervalo configurado, de 5 s por defecto.</li>
</ul>
<h4>Qué se publica cada segundo</h4>
<p>La <strong>observación</strong> es el instante de medida en el sensor. La <strong>recepción</strong> ocurre al completar la lectura del informe. La <strong>incorporación</strong> ocurre
cuando el seguimiento utiliza una observación admisible según la política elegida. En cada <strong>publicación</strong>,
la Consola presenta sus estimaciones de traza para ese instante, incluso cuando entre publicaciones no se han incorporado
medidas nuevas. En ese caso puede publicar la posición proyectada de las trazas que siguen vigentes.
Las tres políticas publican cada segundo con independencia de cuándo incorporen los informes.</p>
<h4>¿Qué ejemplo de Cartagena elegir?</h4>
<ul><li>Para practicar, abre la demostración instalada de seis embarcaciones (180 s, semilla 42)
o el ejercicio integral de cuatro (290 s, semilla 6017). Cambiar la semilla conserva las rutas y la duración.</li>
<li>Para el estudio de 915 s usa <code>cartagena_evaluacion_definitiva.json</code>,
disponible en <code>docs/reproduction</code> del repositorio.
Este escenario define el ejercicio. Para ver los resultados ya obtenidos abre en
<a href="#analysis">Análisis</a> la grabación SQLite de referencia de la condición base, semilla 6200.
Los compactos opcionales 6201 y 6202 permiten comparar otros dos casos de la misma condición.</li>
<li>La campaña estadística completa abarca 100 semillas (6200–6299), cinco condiciones y seis variantes.
Para consultarla necesitas el manifiesto y las series del estudio completo. Los tres ejemplos solo cubren
tres capturas.</li></ul>
<p><strong>Ejemplo en directo.</strong> Con ambos servicios detenidos, abre el escenario de Cartagena
de 915 s en Simulador. En <strong>Escenario → Semilla aleatoria</strong> escribe 6200, confirma con Tab y
mantén la duración definida de 915 s. Conserva el archivo original sin guardar cambios. Elige Modo pruebas,
Por grupos disponibles y una espera de 0,52 s. Activa la recepción antes de iniciar la simulación.
La semilla se aplica a la generación aleatoria. El modo normal usa el reloj real y puede cambiar los instantes
de recepción. Para leer tiempos exactos de una evaluación abre su SQLite en Análisis.</p>
<p>En <strong>modo normal</strong>, cada segundo de publicación corresponde a un segundo de tiempo real.
En <strong>Modo pruebas</strong> corresponde a un segundo del reloj simulado. Por ejemplo, a 10× los instantes
de publicación siguen separados por 1 s simulado y el reloj intenta avanzar 10 s simulados por cada segundo real.
Activa Modo pruebas desde Simulador con los servicios detenidos para elegir 1×, 2×, 5× o 10×. La Consola indica el modo activo.</p>
<p><strong>Pausar experimento</strong> (F6), disponible en Herramientas y en la barra del experimento, congela
el reloj compartido, el mantenimiento y las métricas. Al continuar, se excluye el tiempo de pausa.
En Modo pruebas la velocidad elegida gobierna la emisión y el mantenimiento posterior. Si el Simulador termina o se detiene,
la Consola activa sigue mostrando ese mantenimiento y permite pausarlo. Las fuentes independientes mantienen su reloj de
recepción. <strong>Detener recepción</strong> cierra la grabación y detiene su reloj.</p>
<p><strong>Duración definida</strong> termina en el límite configurado. <strong>Continua</strong> avanza hasta
Detener. <strong>Repetir escenario</strong> arranca otra ejecución desde las condiciones iniciales. Cambiar la repetición
durante la ejecución afecta al siguiente final. Las velocidades físicas se conservan al acelerar el reloj.</p>""",
        "map": """<p>El atlas de península, Baleares, Canarias y enclaves e islas del norte de África funciona sin Internet.
El detalle depende de la fuente y la zona. La cartografía sirve de contexto visual y queda fuera de los cálculos de navegación,
oclusión y cobertura. Al desplazar o ampliar la vista se conservan las posiciones. Las coordenadas WGS84 se convierten
al plano ENU del escenario y su origen permanece fijo.</p>
<p>En <strong>Preferencias de presentación</strong> elige WGS84 (latitud y longitud), ENU
(este y norte respecto al origen local) o UTM (zona, hemisferio N/S, este y norte en metros).
Introduce los valores en el formato seleccionado.</p>
<p>El botón <strong>A</strong> ajusta la vista. Ayuda → Créditos y licencias… amplía la atribución.
En Consola, <strong>L</strong> permite mostrar u ocultar la leyenda. Si el mapa queda pequeño,
abre la leyenda completa y permite cambiar la preferencia. En <a href="#analysis">Análisis</a>,
usa <strong>Ajustar</strong> y la opción de leyenda de <strong>Capas</strong>.</p>
<p><strong>Detalle de trayectoria</strong>, en Preferencias de presentación, ajusta el intervalo visual de 1 a 10 s.
A 1 s se dibujan todos los puntos de la ventana. Con intervalos mayores se dibujan menos vértices y se mantienen los extremos y cortes.</p>
<p>En rutas, líneas y polígonos, el botón izquierdo añade puntos. Un clic derecho breve o Intro confirma y Escape cancela.
Para un círculo, fija el centro con el botón izquierdo, mueve el cursor para definir el radio y confirma con el derecho o Intro.
Supr elimina la selección cuando no estás dibujando. Las anotaciones son visuales. Puedes crearlas desde Herramientas en Consola
o desde su pestaña en Simulador. Edita y arrastra las embarcaciones con el Simulador detenido.</p>
<p>El contorno discontinuo de cobertura permanece durante la ejecución y la pausa. En edición, seleccionar un sensor añade
sombreado. Alt+arrastre orienta su sector. Los tiradores de borde ajustan simétricamente la apertura, incluso desde 360 grados.
Un clic en el fondo deselecciona. La cobertura geométrica solo indica el área que el sensor puede observar.</p>
<p>Las embarcaciones magenta representan la realidad simulada. Cada rayo EO/IR mantiene el acimut recibido y, si está asociado,
termina cerca de la posición estimada. Cuando falta una estimación se usa una marca corta de dirección. Selecciona la marca
o el rayo para consultar el informe.</p>""",
        "sources": """<p><strong>Último informe</strong> muestra cuándo se recibió la última detección admitida.
El Inspector distingue ese instante del origen temporal de cada valor. La posición, la identidad AIS y la clasificación EO/IR
envejecen desde la observación que aportó cada dato.</p>
<p>El <strong>Resumen</strong> reúne posición, movimiento, atributos y fuentes de la traza. La incertidumbre indicada
es la desviación típica horizontal en el eje mayor, en metros. Consulta la ayuda del estado para conocer su causa
y el detalle técnico para ver los plazos de cada fuente.</p>
<p>En <strong>Informes</strong>, haz doble clic en una fila o pulsa Intro para consultar los tiempos de
procesamiento y los datos derivados. <strong>Ver mensaje original…</strong> abre el contenido SAPIENT.
La ayuda de cada valor conserva los segundos exactos.
<strong>Clase AIS</strong> muestra A, B SO o B CS cuando consta en los datos recibidos. El MMSI, la clase AIS,
el estado de navegación y la clasificación EO/IR se presentan como atributos distintos.</p>""",
        "maintenance": """<p>El mantenimiento de cada fuente cuenta desde el origen de la última medida incorporada.
Con radar, por defecto Actualizada se mantiene hasta 3 barridos, LOST empieza a los 4 y DROP se ejecuta al superar 5.
Cada radar utiliza su propio periodo de barrido. AIS sigue su cadencia esperada, limitada a 180 s. Predicción empieza
al superar un intervalo y LOST al alcanzar el tercero. LOST concede hasta 10 s de gracia por defecto,
con un máximo de un intervalo esperado. Si se desconoce el periodo se usa un plazo de respaldo finito.</p>
<ul>
<li><strong>Actualizada</strong> indica que alguna aportación sigue dentro del plazo esperado. Se puede publicar una posición
proyectada entre observaciones, por ejemplo durante la espera normal de un AIS lento.</li>
<li><strong>Predicción</strong> indica que se ha superado el plazo esperado y se sigue publicando la posición proyectada.</li>
<li><strong>LOST</strong> es la fase final recuperable y también publica la proyección. Un informe compatible y admisible
recibido completo dentro del plazo, incluido el límite, puede recuperar el número de traza aunque se incorpore después.</li>
<li><strong>DROP</strong> elimina la traza definitivamente. La X gris señala el lugar de eliminación durante 5 s por defecto
y queda fuera de GOSPA. Selecciona la X para consultar la eliminación.</li>
</ul>
<p>En Predicción y LOST el mapa indica el tiempo transcurrido desde la última observación cinemática incorporada.
Al proyectar la posición se conserva el origen de la observación.</p>""",
        "recordings": """<p>En modo normal se abre una grabación continua al activar la recepción. En Modo pruebas se
graba un SQLite por ejercicio. Consulta la carpeta activa y las grabaciones de la Consola en
<strong>Configuración → Grabaciones y almacenamiento…</strong>.</p>
<ul>
<li><code>recordings/Individuales</code> es la carpeta predeterminada de las grabaciones individuales.
<strong>Abrir grabación…</strong> parte de <code>recordings</code> y admite archivos de otras ubicaciones.</li>
<li><code>recordings/Lotes</code> es la carpeta predeterminada de los lotes. Conserva juntos los archivos de cada lote.
Análisis admite también lotes en otras ubicaciones.</li>
</ul>
<p>En una instalación independiente, la aplicación guarda los datos en <code>CoastalFusion-data</code>,
junto al ejecutable o en la raíz del repositorio si se ejecuta desde las fuentes. Si defines
<code>COASTAL_FUSION_DATA_DIR</code>, se utiliza la carpeta indicada por esa variable.</p>
<p><strong>Eliminar grabación…</strong> pide confirmación antes de borrar definitivamente un SQLite cerrado
y sus archivos auxiliares.</p>""",
        "analysis": """<h4>¿Qué archivo necesito?</h4>
<p>Elige la fuente según la pregunta. Abre <strong>+ Gráfica</strong>, selecciona el tipo de análisis,
revisa los filtros y confirma la selección. Consulta los <a href="#metrics">indicadores</a>
y <a href="#statistics">estadísticos</a> antes de <a href="#figures">componer la figura</a>.</p>
<p>En ventanas estrechas los botones se abrevian a <strong>Grabación…</strong>, <strong>Compacta…</strong>,
<strong>Campaña…</strong>, <strong>Figura…</strong>, <strong>Componer…</strong> y <strong>Ajustes</strong>.
Pulsa Ctrl+F para buscar un término en esta ayuda e Intro para pasar a la coincidencia siguiente.</p>
<ul>
<li><strong>Abrir grabación…</strong> lee un SQLite con publicaciones. Úsalo para reproducir una ejecución,
inspeccionar informes, explicar decisiones y consultar el mapa. Una grabación de evaluación puede contener
varias políticas para la misma entrada. Una grabación de la Consola refleja la política que estaba activa.</li>
<li><strong>Abrir captura compacta…</strong> abre un archivo <code>.cfc</code> en la vista de campaña.
Permite estudiar estados publicados. Para investigar la llegada de un mensaje concreto abre el SQLite completo.</li>
<li><strong>Abrir campaña… → Resultados agregados…</strong> para estudiar la campaña completa.
Selecciona uno o varios manifiestos <code>campaign-summary.json</code> junto a sus archivos
<code>series.csv</code>. Por ejemplo, compara dos políticas sobre 100 semillas con
<a href="#statistics">diferencias pareadas</a>, incluso si solo se conservaron las series.</li>
<li><strong>Abrir campaña… → Estados conservados…</strong> para reevaluar GOSPA, por ejemplo con otra
distancia de corte o excluyendo el mercante fondeado. Elige un manifiesto. Solo entran las ejecuciones
con estados SQLite o CFC. En un lote de series con una sola excepción SQLite, solo esa captura aporta estados.</li>
<li><strong>Abrir campaña… → Comparar capturas…</strong> para reunir archivos concretos sin manifiesto.
Selecciona varios SQLite o CFC, por ejemplo los compactos 6201 y 6202 para comparar GOSPA.
Incluye cada ejecución una sola vez. Consulta los <a href="#retention">perfiles de conservación</a>.</li>
<li><strong>Abrir figura guardada…</strong> recupera una composición a partir de su configuración JSON y sus fuentes.
Un JSON de escenario se abre en el Simulador.</li>
</ul>
<p>Cambia de estudio con el selector de fuentes. <strong>Cerrar fuente</strong> retira el estudio activo
y conserva los archivos. Guarda antes las configuraciones que quieras reutilizar. Si una opción está
deshabilitada, consulta su explicación al pasar el puntero. Una serie agregada puede contener GOSPA total
sin incluir las posiciones necesarias para repetir la asignación.</p>
<h4>Reproducir e inspeccionar</h4>
<p>En una grabación usa el deslizador, el inicio, la velocidad y la pausa. En pausa, las flechas avanzan
o retroceden una publicación. <strong>Tablas</strong> permite consultar métricas, informes, eventos y
continuidad. Comprueba la variante de las tablas al comparar varias curvas.
<strong>Configuración → Exportar tablas…</strong> guarda los datos de grabación.</p>
<p>En una curva temporal de grabación mueve el puntero para leer valores. Un clic detiene la reproducción
y selecciona la última publicación hasta ese instante. Si sales de la gráfica se recupera el cursor de reproducción.
Entre publicaciones puede faltar una muestra. Tras el fin de la referencia pueden seguir publicándose
estimaciones sin valor de GOSPA. En las curvas de campaña un clic fija la lectura y no hay reproductor.</p>
<p>Usa la rueda sobre las curvas para ampliar y arrastra horizontalmente para desplazarte.
El doble clic recupera el intervalo de vista. <strong>Ajustar</strong> restablece el encuadre.
En una grabación, <strong>⋯ → Ver toda la grabación</strong> incluye el tramo final del registro.
En <strong>Configuración</strong> elige segundos o minutos y segundos. <strong>Vincular ejes temporales</strong>
sincroniza las vistas compatibles. El zoom deja intacto el intervalo de cálculo.
<strong>Mostrar u ocultar lateral</strong> recupera los controles de la vista actual.</p>
<h4>Mapa, capas e Inspector</h4>
<p>Con un SQLite abierto, elige <strong>+ Gráfica → Mapa y escenario → Mapa de análisis</strong>.
Elige primero la política y pulsa <strong>Aplicar</strong>. Al cambiar de política se renueva la selección
de entidades. Después elige <strong>Capas</strong>, <strong>Trazas</strong> y <strong>Objetos</strong>
y aplica los cambios. La rueda amplía el mapa y el botón izquierdo permite arrastrarlo.
Selecciona un símbolo o etiqueta para abrir el Inspector. Repite el clic si coinciden varios símbolos.
Un clic en el fondo borra la selección. <strong>← Gráficas</strong> vuelve al estudio.</p>
<ul>
<li><strong>Posiciones estimadas</strong> muestra las trazas del seguimiento. <strong>Referencia grabada</strong>
muestra las posiciones simuladas. Los rastros unen posiciones anteriores de cada tipo. En <strong>Rastros</strong>,
<strong>Duración</strong> determina cuánto pasado se incluye y <strong>Paso</strong> espacia los puntos dibujados.
<strong>Vectores</strong> fija el horizonte de velocidad y <strong>Observaciones</strong> la ventana de recepción
para las capas radar, AIS y EO/IR. Una dirección EO/IR indica un acimut. La cobertura configurada es geométrica.</li>
<li><strong>Correspondencias GOSPA y distancias</strong> muestra las parejas de la evaluación.
Si acotas la vista a una traza confirmada y un objeto presentes, también puedes medir su separación
aunque no formen pareja. Filtrar el mapa conserva la asignación original.</li>
<li><strong>Rutas nominales</strong> requiere la planificación válida guardada en la grabación, con condiciones
iniciales e instrucciones suficientes. Es el recorrido previsto sin ruido. Disponer de posiciones de referencia
o de un escenario externo con el mismo nombre no basta para habilitarlo. <strong>Programa del escenario</strong>
lleva los intervalos y las maniobras al compositor si hay instrucciones temporizadas registradas.</li>
</ul>
<h4>Ejemplo de cruce</h4>
<p>Abre la grabación SQLite de Cartagena de 915 s, condición base y semilla 6200.
En el mapa elige Grupos disponibles de 0,52 s y sitúa el reproductor en 81 s (01:21). Conserva TR002,
TR003 y TR004 junto al auxiliar, la lancha y el pesquero. Activa los rastros estimados y de referencia,
por ejemplo de 20 s con paso de 1 s. Aplica, ajusta el encuadre y comprueba las parejas antes de exportar.</p>""",
        "windows": """<p><strong>Vista → Ventanas</strong> desacopla o reacopla Simulador y Análisis.
Cerrar una ventana secundaria devuelve su espacio a la ventana principal. Para mover un panel acoplable,
arrastra el título. Un doble clic permite volver a acoplarlo. La X lo oculta y <strong>Vista → Paneles</strong>
lo recupera. En Análisis usa <strong>Configuración → Mostrar u ocultar lateral</strong> para el editor
y <strong>← Gráficas</strong> para salir del mapa.</p>
<ul>
<li><strong>F1</strong> abre la ayuda y <strong>F5</strong> abre el formulario de embarcación en edición.</li>
<li><strong>F6</strong> pausa o reanuda el experimento compartido. La reproducción de Análisis usa su propia pausa.</li>
<li><strong>Ctrl+Z</strong> deshace y <strong>Ctrl+Y</strong> o <strong>Ctrl+Mayús+Z</strong> rehacen los cambios editables.</li>
<li><strong>Intro</strong> confirma un dibujo abierto, <strong>Escape</strong> lo cancela y <strong>Supr</strong> elimina
la selección si no se está dibujando.</li>
</ul>""",
    },
    "en": {
        **CHART_HELP["en"],
        "figures": """<h4>Prepare and arrange panels</h4>
<ol><li>In <strong>+ Chart</strong> choose the quantity, data and interval. Click <strong>Add</strong>.
To revise an existing curve, choose <strong>⋯ → Configure</strong> and <strong>Apply</strong>.
Wait for the result, then choose <strong>Compose and export…</strong>.</li>
<li>Under <strong>Included charts</strong> select the charts to publish. Use the arrows or Alt + ↑/↓
to reorder them. <strong>+ Add chart</strong> opens another view of the same source.</li>
<li>In <strong>Layout</strong> choose the columns and whether a panel spans a full row.
Set the size in millimetres. Under <strong>Titles → Chart</strong> select a panel, give it a name
and edit the figure title and subtitle separately.</li></ol>
<h4>Insert a map alongside the curves</h4>
<p>Start from a full SQLite recording. Campaign studies and compact captures support chart compositions,
but the map requires the recording. In that recording's composer, follow these steps.</p>
<ol><li>Choose <strong>+ Add chart → Map and scenario → Analysis map</strong>. Select the policy and
click <strong>Apply</strong>. Under <strong>Layers</strong> enable estimated positions, recorded
reference and trails. Select tracks and objects.</li>
<li>Under <strong>Trails</strong> try a duration of 20 s and an interval of 1 s. Apply, frame the scene
by scrolling and dragging and click <strong>Add</strong>. Move the map above the curves.</li>
<li>Select the map in the list and click <strong>Map settings…</strong>. Adjust the time or sampling.
Under <strong>Adjust labels</strong> select an item, check <strong>Pin label centre</strong> and enter
percentages from the left and top. Confirm with <strong>Apply to map</strong>. Keep the credits.
Try the <a href="#analysis">crossing at 81 s</a>.</li></ol>
<h4>Link axes and configure legends</h4>
<ul><li>To align GOSPA and AoI, choose one column and <strong>Align plot areas</strong>.
Under <strong>Axes and scales</strong> select each curve and enter the same <strong>Time group</strong>
name. Their intervals must match. Keep their respective vertical scales in metres and seconds.
To compare maps use <strong>Map frame group</strong>. Clear the field to unlink.</li>
<li>In <strong>Advanced settings… → Panel axes</strong> edit start and end, minimum and maximum
in original units and the value axis title as available. Limits apply to the linked group.
A shared <strong>Scale group</strong> links compatible quantities. <strong>Fit data</strong> and
<strong>Automatic scale</strong> reset the axes. Framing preserves the original query.</li>
<li>In <strong>Layout and style</strong> set <strong>Target ticks per axis</strong> for the figure.
Tick density adapts to the available space. Adjust margins, gaps, palette and line width.
Separate column weights with spaces.</li>
<li>Use <strong>Appearance → Series style…</strong> to adjust curves.
Under <strong>Legend → Customize legend…</strong> choose <strong>By AoI attribute</strong> to combine
each attribute's marker and line. Rename, group or hide entries while keeping all data.
Share matching legends or reset the original entries.</li></ul>
<h4>Mark a measurement, threshold or episode</h4>
<p>Under <strong>Titles → Chart</strong> select a time plot and click <strong>Annotate…</strong>.
Confirm the annotation, review the preview and use <strong>Edit…</strong> or <strong>Remove</strong> to correct it.</p>
<ul><li><strong>Arrow callout.</strong> In the <a href="#metrics">TR002 classification example</a>
enter 60 for <strong>Time (s)</strong>, 2 for <strong>Source Y</strong> and “Classification refreshed”
for <strong>Label</strong>. Move the text using Δx and Δy in points. The arrow marks the publication.
To see the earlier jump, enable <strong>Representation → Individual series → Reconstruct between
publications</strong> in the AoI chart by estimated track before composing.</li>
<li><strong>Published sample</strong> takes the value of a series at a time with data.
For <strong>Text</strong> enter time, ordinate and label. For a <strong>Horizontal reference</strong>
enter the threshold in the original units.</li>
<li>Use <strong>Time marker</strong> to mark a simulation time in seconds. For a <strong>Shaded interval</strong>
enter a start and a later end. To mark a decision, include the timeline and choose
<strong>Recorded event → Record</strong>. Enable <strong>Also in linked time group</strong> to
extend the marker, interval or event to linked charts.</li></ul>
<h4>Save, reopen and export</h4>
<ol><li>Adjust type size, background and relative row heights. Preview zoom leaves the output size
unchanged. Check <strong>Warnings</strong> and increase the figure size if anything is clipped.</li>
<li><strong>Save configuration…</strong> (Ctrl+S) writes a JSON recipe with the layout, selections
and source fingerprints. Keep the original data too. In another session use <strong>Open saved figure…</strong>.
If a file moved, locate the same file. A changed file can fail the identity check.
Within a study, <strong>Back to charts</strong> leaves the editor and
<strong>Settings → Resume composition</strong> returns to the open composition.</li>
<li>In <strong>Export</strong> select vector PDF, SVG, PNG or data-only CSV. You can include
CSV data and editable JSON with an image. Wait for the preview to update, press the export button,
choose an unused name and check the confirmation.</li></ol>""",
        "retention": """<p>Open <strong>Tools → Experimental campaign…</strong>. Choose the scenario, a new writable
folder, seeds, conditions, policies and retention profile. Separate values with spaces and use decimal points
for runner parameters. Press <strong>Check plan</strong>. Review the capture, variant and exception counts
before confirming a run.</p>
<p>The <code>campaign-summary.json</code> manifest describes the runs and links their files.
Keep the folder with <code>series.csv</code> to read published metrics. Choose a profile based on the
questions you want to answer later.</p>
<ul><li><strong>Series and summaries.</strong> Saves publication results and campaign metadata for
statistics, plots and compatible comparisons. Averages cannot recover individual positions.</li>
<li><strong>Compact publication states.</strong> Adds <code>.cfc</code> files with states, ages,
matches and references for attribution and re-evaluation. This is the default for new batches. Use
<strong>Analysis → Open compact capture…</strong> or <strong>Open campaign… → Compare captures…</strong> for multiple files.
Raw reports, covariances and the causal sequence between publications require a detailed recording.</li>
<li><strong>Full SQLite.</strong> Keeps the detailed recording for inspection, playback and maps.
Choose this to follow a report from observation through publication, reconstruct AoI between
publications or examine covariances. Generating a compact package also needs temporary storage.</li>
<li><strong>Mixed.</strong> To keep seed 41 in full for every condition, include 41 in the plan, choose
compact states and enter 41 under <strong>Full seeds (all conditions)</strong>. For a single condition enter
<code>41:baseline</code> in the condition exceptions. The other captures follow the selected profile.
In <strong>Open campaign… → Retained states…</strong> choose <code>campaign-summary.json</code> to inspect only runs with saved states.
Keep the manifest with its files and include each run only once.</li></ul>
<p>Press <strong>Pause after active captures</strong> and wait for confirmation. Keep the entire folder.
Choose <strong>Resume saved batch</strong> and the original folder. The runner checks the plan and reuses
verified work. If an integrity check fails, inspect the log and recover the corresponding files before retrying.</p>""",
        "simulator": """<p>In <strong>Simulator</strong>, choose a scenario from the list or use
<strong>Open another scenario…</strong> to select a file. In Settings, you can change the scenario or profile folder.
Edit the scenario from Edit or from File → Scenario parameters…. Creating the first object fixes the local reference
at the visible geographic centre. Loading a scenario retains its reference. View → Go to port or area… changes the viewport.</p>
<p>Set the vessel positions and movement. Activate reception in Console and click Start in Simulator. While the
simulation runs, you can inspect values. Structural fields are read-only. Stop restores the editable initial scene.
Console and the recording retain their results. Restart restores the initial conditions.</p>
<h4>Vessels and routes</h4>
<p><strong>Add vessel</strong> and <strong>F5</strong> open the same form while Simulator is stopped.
With <strong>Draw initial velocity</strong> enabled, drag with the middle button to set course and speed,
then confirm with the right button. The arrow length follows the vector horizon in Preferences. A zero drag
sets zero speed and Escape cancels. <strong>Edit velocity vector</strong> applies the same gesture to an existing vessel
and retains its position and route. An active route or an order at t = 0 can determine the initial movement.</p>
<ul>
<li><strong>Waypoints.</strong> In Routes, select a vessel. The table shows the coordinates and the speed on the leg
approaching each waypoint. The map shows the route. At the final waypoint, the vessel stops, continues straight or returns to
the first point, according to the selected option. Apply speed changes either the whole route or the selected legs.
If the vessel is stopped, specify a route speed before confirming. Clear route asks for confirmation and removes the waypoints.</li>
<li><strong>Timed manoeuvres.</strong> Routes shows the selected vessel's scheduled times and commands, with course
and speed where specified. You can edit the programme on the same tab.</li>
<li><strong>Free movement.</strong> Routes shows initial course and speed for vessels without waypoints or manoeuvres.
Free-motion noise can change the trajectory while they sail without an active route.</li>
</ul>
<p><strong>Route visibility</strong> controls which routes and nominal paths appear on the map.
Show all, only the selected vessel, or hide them.</p>
<h4>Schedule manoeuvres in Routes</h4>
<p>With Simulator stopped, select a vessel and click <strong>Add manoeuvre…</strong>. Choose the action and its time
in simulated seconds. To change or remove a command, select its row and click <strong>Edit manoeuvre…</strong>
or <strong>Remove manoeuvre</strong>.</p>
<ul>
<li><strong>Guided course</strong> sets a target heading and lets you choose a speed or keep the speed at the manoeuvre time.</li>
<li><strong>Stop</strong> commands a reduction to zero speed.</li>
<li><strong>Move to point</strong> uses local east/north coordinates and can stop on arrival. Automatic speed is the
higher of the current speed and 5 m/s, subject to the scenario's limit.</li>
<li><strong>Direct velocity</strong> sets speed and heading at the scheduled instant. Use it for vessels without a waypoint route.</li>
</ul>
<p>Guided commands follow the scenario's movement limits and can coexist with a waypoint route. Waypoints guide the vessel
until the first command takes control. Undo and Redo include schedule changes. Use <strong>File → Save scenario as…</strong>
to save the result.</p>
<p>When available, the dashed line in the prepared scene shows the nominal path up to the configured duration.
The preview is calculated without movement noise and the path travelled during the simulation can differ.</p>
<p>Ordinary AIS equipment choices are A, B SO, B CS and No AIS. Under Vessels → Advanced vessel settings,
<strong>Use receiver timing</strong> enables the interval defined under Sensors → Experimental interval (s).</p>""",
        "policies": """<h4>Reception and processing</h4>
<p>Console listens on <code>127.0.0.1</code>. It accepts the Simulator and other SAPIENT sources running on the same computer.
With reception stopped, choose a policy in Settings → Advanced Console settings…. The selection applies when you
activate reception, even if Simulator is already running. The recording stores the policy and any applicable parameter.</p>
<ul>
<li><strong>Immediate.</strong> Incorporates complete, admissible reports without a scheduled wait.</li>
<li><strong>By available groups.</strong> Waits for the receiver window to close, 0.52 s by default, from complete
reception of the first admissible report in the group.</li>
<li><strong>By cycles.</strong> Collects reports until the configured batching interval ends, 5 s by default.</li>
</ul>
<h4>What is published each second</h4>
<p><strong>Observation</strong> is the sensor measurement time. <strong>Reception</strong> occurs when the receiver finishes reading the report. <strong>Incorporation</strong> occurs
when tracking uses an admissible observation under the selected policy. At each <strong>publication</strong>, Console
presents its track estimates for that instant, including when no new measurements have been incorporated since the previous
publication. In that case it can publish a projected position for tracks that are still valid. All three policies publish
once a second, independently of when reports are incorporated.</p>
<h4>Which Cartagena example should I choose?</h4>
<ul><li>For practice, open the bundled six-vessel demonstration (180 s, seed 42)
or the four-vessel integrated exercise (290 s, seed 6017). Changing the seed preserves routes and duration.</li>
<li>For the 915 s study use <code>cartagena_evaluacion_definitiva.json</code>
from the <code>docs/reproduction</code> folder in the repository.
This scenario defines the exercise. To inspect existing results open the baseline reference SQLite
recording for seed 6200 in <a href="#analysis">Analysis</a>. Optional compact captures 6201 and
6202 let you compare two other cases under the same condition.</li>
<li>The full statistical campaign covers 100 seeds (6200–6299), five conditions and six variants.
To study it you need the manifest and series for the whole study. The three examples cover only
three captures.</li></ul>
<p><strong>Live example.</strong> With both services stopped, open the 915 s Cartagena scenario
in Simulator. In <strong>Scenario → Random seed</strong> enter 6200, confirm with Tab and retain the
fixed duration of 915 s. Leave the original file unchanged. Choose Test mode, By available groups
and a 0.52 s wait. Start reception before starting the simulation. The seed controls random generation.
Normal mode uses wall time, so reception times may differ. Open the evaluation SQLite in Analysis
to inspect the exact recorded times.</p>
<p>In <strong>normal mode</strong>, each publication second is a second of real time. In <strong>Test mode</strong>,
it is a second of the simulated clock. For example, at 10×, publications are still 1 s apart in simulated time
and the clock aims to advance 10 simulated seconds per real second. Enable Test mode in Simulator while the services
are stopped to select 1×, 2×, 5× or 10×. Console indicates the active mode.</p>
<p><strong>Pause experiment</strong> (F6), in Tools and on the experiment toolbar, freezes the shared clock, maintenance
and metrics. Continuing excludes paused time. In Test mode, the chosen speed controls transmissions and the post-run
maintenance. When Simulator ends or is stopped, an active Console continues to show maintenance and lets you pause it.
Independent sources keep their reception clock. <strong>Stop reception</strong> closes the recording and stops its clock.</p>
<p><strong>Defined duration</strong> ends at the configured limit. <strong>Continuous</strong> advances until Stop.
<strong>Repeat scenario</strong> starts a new execution from the initial conditions. Changing repetition during execution
affects its next end. Clock acceleration leaves physical speeds unchanged.</p>""",
        "map": """<p>The atlas of Iberia, the Balearic and Canary Islands, and North African enclaves and islands works
offline. Detail depends on the source and area. Map data provides visual context, separate from navigation,
occlusion and coverage calculations. Pan and zoom leave positions unchanged. WGS84 coordinates convert to the scenario's
ENU plane, whose origin remains fixed.</p>
<p>In <strong>Presentation preferences</strong>, choose WGS84 (latitude and longitude), ENU
(east and north relative to the local origin) or UTM (zone, hemisphere N/S, easting and northing in metres).
Enter values in the selected format.</p>
<p>The <strong>A</strong> button fits the view. Help → Map credits and licences… expands attribution.
In Console, <strong>L</strong> shows or hides the legend. On a small map it opens the full legend and lets you
change the preference. In <a href="#analysis">Analysis</a>, use <strong>Fit</strong> and the legend option under
<strong>Layers</strong>.</p>
<p><strong>Trajectory detail</strong>, in Presentation preferences, sets the visual interval from 1 to 10 s.
At 1 s all points in the window are visible. Larger values draw fewer vertices while retaining ends and breaks.</p>
<p>For routes, lines and polygons, left-click adds points. Short right-click or Enter confirms, and Escape cancels.
For a circle, left-click the centre, move to set the radius, then right-click or press Enter.
Delete removes a selection when no drawing is pending. Annotations are visual. Create them from Tools in Console
or from their tab in Simulator. Edit and drag vessels while Simulator is stopped.</p>
<p>Dashed coverage outlines remain visible while running or paused. In editing, selecting a sensor adds shading.
Alt+drag changes its heading. Selected edge handles adjust the aperture symmetrically, including from 360 degrees.
Clicking the background deselects. Geometric coverage indicates the area the sensor can observe.</p>
<p>Magenta vessels represent simulated reality. Each EO/IR ray keeps the received azimuth and, if associated,
ends near the estimated position. A short direction mark is used when an estimate is unavailable. Select the ray or mark
to see the report.</p>""",
        "sources": """<p><strong>Last report</strong> shows when the latest admitted detection was received.
Inspector separates this instant from the origin of each value. Position, AIS identity and EO/IR classification each age
from the observation that supplied the data.</p>
<p><strong>Overview</strong> brings together the track position, motion, attributes and sources.
The displayed uncertainty is the horizontal major-axis standard deviation in metres. Use the state help to see its cause
and the technical details to inspect each source's deadlines.</p>
<p>In <strong>Reports</strong>, double-click a row or press Enter to inspect processing times and derived data.
<strong>View original message…</strong> opens the SAPIENT content.
The help for each value retains the exact seconds. <strong>AIS class</strong> shows A, B SO or B CS when provided in
received data. MMSI, AIS class, navigation status and EO/IR classification are separate attributes.</p>""",
        "maintenance": """<p>Maintenance for each source starts at the origin of its last incorporated measurement.
For radar, the defaults are Updated through 3 sweeps, LOST at 4 and DROP after 5. Each radar uses its own sweep period.
AIS follows the expected reporting interval, capped at 180 s. Prediction starts after one interval and LOST starts at
the third. LOST grants up to 10 s of grace by default, capped at one expected interval. A finite fallback applies if
the reporting interval is unknown.</p>
<ul>
<li><strong>Updated</strong> means at least one contribution remains within the expected window. A projected position can
be published between observations, for example during the normal wait for a slow AIS report.</li>
<li><strong>Prediction</strong> means the expected update is overdue and the projected position is still published.</li>
<li><strong>LOST</strong> is the final recoverable phase and also publishes the projection. A compatible, admissible report
received in full by the deadline, including the boundary, can recover the same track number even if incorporated later.</li>
<li><strong>DROP</strong> permanently removes the track. The grey X marks the deletion point for 5 s by default
and is excluded from GOSPA. Select it to inspect the deletion.</li>
</ul>
<p>In Prediction and LOST, the map shows how long ago the last incorporated kinematic observation originated.
Projecting the position preserves that origin.</p>""",
        "recordings": """<p>Normal mode starts one continuous recording when reception is activated. Test mode stores one SQLite
per experiment. Find the active folder and Console recordings in <strong>Settings → Recordings and storage…</strong>.</p>
<ul>
<li><code>recordings/Individuales</code> is the default for individual recordings. <strong>Open recording…</strong>
starts in <code>recordings</code> and accepts files from other locations.</li>
<li><code>recordings/Lotes</code> is the default batch folder. Keep each batch's files together.
Analysis also accepts batches from other locations.</li>
</ul>
<p>A standalone installation stores data in <code>CoastalFusion-data</code>, next to the executable
or in the repository root when running from source. If you set <code>COASTAL_FUSION_DATA_DIR</code>,
the application uses the folder specified by that variable.</p>
<p><strong>Delete recording…</strong> asks for confirmation before permanently removing a closed SQLite and its sidecars.</p>""",
        "analysis": """<h4>Which file do I need?</h4>
<p>Choose a source for the question you want to answer. Use <strong>+ Chart</strong>, choose the analysis,
review the filters and confirm the selection. Check the <a href="#metrics">metrics</a> and
<a href="#statistics">statistics</a> before <a href="#figures">composing a figure</a>.</p>
<p>Narrow windows use the short labels <strong>Recording…</strong>, <strong>Compact…</strong>,
<strong>Campaign…</strong>, <strong>Figure…</strong>, <strong>Compose…</strong> and <strong>Options</strong>.
Press Ctrl+F to search this help and Enter for the next match.</p>
<ul>
<li><strong>Open recording…</strong> reads a SQLite recording with publications. Use it for playback,
report inspection, processing decisions and maps. An evaluation recording may contain several policies
applied to the same input. A Console recording reflects the active policy.</li>
<li><strong>Open compact capture…</strong> opens one <code>.cfc</code> in the campaign view.
Use it to study published states. Open the full SQLite recording to investigate the arrival of a specific message.</li>
<li><strong>Open campaign… → Aggregate results…</strong> to study the entire campaign.
Choose one or more <code>campaign-summary.json</code> manifests with their <code>series.csv</code> files
alongside them. For example, compare two policies over 100 seeds with
<a href="#statistics">paired differences</a>, even if only series were retained.</li>
<li><strong>Open campaign… → Retained states…</strong> to re-evaluate GOSPA, for instance with a different
cut-off distance or excluding the anchored merchant vessel. Choose one manifest. Only runs with SQLite or
CFC states qualify. In a series batch with a single SQLite exception, only that capture provides states.</li>
<li><strong>Open campaign… → Compare captures…</strong> to combine individual files without a manifest.
Select several SQLite or CFC files, for example compact captures 6201 and 6202 to compare GOSPA.
Include each run only once. Check the <a href="#retention">retention profiles</a>.</li>
<li><strong>Open saved figure…</strong> restores a composition from its JSON configuration and sources.
Open scenario JSON files in Simulator.</li>
</ul>
<p>Switch studies with the source selector. <strong>Close source</strong> removes the active study and keeps
the files. Save any configurations you want to reuse first. Hover over disabled options for an explanation.
An aggregate series can contain total GOSPA without the positions needed to repeat the assignment.</p>
<h4>Play and inspect</h4>
<p>In a recording use the slider, start, speed and pause controls. When paused, step one publication
back or forward. <strong>Tables</strong> shows metrics, reports, events and continuity. Check the table
variant when comparing multiple curves. <strong>Settings → Export tables…</strong> saves recording data.</p>
<p>Move the pointer over a recording time series to read values. Click to pause and select the latest
publication at or before that instant. Leaving the chart restores the playback cursor. Samples may be
absent between publications. Estimates can continue after the reference ends, leaving GOSPA unavailable.
In campaign curves, clicking pins the readout. Campaigns have no playback controls.</p>
<p>Use the wheel over curves to zoom and drag horizontally to pan. Double-click to restore the viewing interval.
<strong>Fit</strong> resets the view. For recordings, <strong>⋯ → Show whole recording</strong> also shows
the final part of the record. In <strong>Settings</strong> choose seconds or minutes and seconds.
<strong>Link time axes</strong> synchronises compatible views. Zoom leaves the calculation interval unchanged.
<strong>Toggle side panel</strong> restores the controls for the current view.</p>
<h4>Map, layers and Inspector</h4>
<p>With a SQLite recording open choose <strong>+ Chart → Map and scenario → Analysis map</strong>.
Choose the policy first and press <strong>Apply</strong>. Changing policy resets the entity selection.
Then select <strong>Layers</strong>, <strong>Tracks</strong> and <strong>Objects</strong> and apply the changes.
Use the wheel to zoom and drag with the left button to pan. Click a symbol or label to open Inspector.
Click again to cycle through overlapping symbols. Click the background to clear the selection.
<strong>← Charts</strong> returns to the study.</p>
<ul>
<li><strong>Estimated positions</strong> shows tracker output. <strong>Recorded reference</strong> shows
simulated positions. Trails link past positions of each kind. Under <strong>Trails</strong>,
<strong>Duration</strong> controls how far back to look and <strong>Interval</strong> spaces the drawn points.
<strong>Vectors</strong> sets the velocity horizon and <strong>Observations</strong> the reception window for
radar, AIS and EO/IR layers. An EO/IR bearing gives an azimuth. Configured coverage is geometric.</li>
<li><strong>GOSPA matches and distances</strong> shows evaluation matches. Select one present confirmed
track and one present object to measure their separation even if unmatched. Map filters preserve the assignment.</li>
<li><strong>Nominal routes</strong> requires a valid recorded plan with sufficient initial conditions and
instructions. It shows intended motion without noise. Reference positions or a separate scenario with a
matching name are insufficient. <strong>Scenario schedule</strong> sends intervals and manoeuvres to the
figure editor when scheduled instructions were recorded.</li>
</ul>
<h4>Crossing example</h4>
<p>Open the 915 s Cartagena baseline SQLite recording for seed 6200.
On the map choose available groups at 0.52 s and seek to 81 s (01:21). Keep TR002, TR003 and TR004
with the tender, service boat and fishing vessel. Enable estimated and reference history, for example
20 s at 1 s intervals. Apply, fit the view and check the matches before exporting.</p>""",
        "windows": """<p><strong>View → Windows</strong> detaches and reattaches Simulator and Analysis.
Closing a secondary window returns its workspace to the main window. Drag the title to move a dockable panel.
Double-click to dock it again. The X hides it and <strong>View → Panels</strong> brings it back.
In Analysis use <strong>Settings → Toggle side panel</strong> for the editor and
<strong>← Charts</strong> to leave the map.</p>
<ul>
<li><strong>F1</strong> opens help and <strong>F5</strong> opens the vessel form while editing.</li>
<li><strong>F6</strong> pauses or resumes the shared experiment. Analysis playback has its own pause.</li>
<li><strong>Ctrl+Z</strong> undoes changes. <strong>Ctrl+Y</strong> or <strong>Ctrl+Shift+Z</strong> redoes them.</li>
<li><strong>Enter</strong> confirms an open drawing, <strong>Escape</strong> cancels it, and <strong>Delete</strong>
removes the selection when no drawing is pending.</li>
</ul>""",
    },
}


_SETUP = r"""py -3.14 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt -c constraints-windows.txt"""

_CAMPAIGN = r""".\.venv\Scripts\python.exe -B .\evaluation\evaluate.py .\scenarios\Examples\fast_target_demonstration.json --seeds 41:42 --capture-rate 10 --group-wait 0.52 --cycles 1 2 5 10 --statistics-only --keep-sqlite 41:baseline --output .\results\example-batch"""

_BATCH_CONDITIONS = r""".\.venv\Scripts\python.exe -B .\evaluation\evaluate.py .\scenarios\Examples\fast_target_demonstration.json --seeds 41:42 --condition baseline --condition radar-noise-scale=2 --statistics-only --output .\results\example-conditions"""

_BATCH_RESUME = r""".\.venv\Scripts\python.exe -B .\evaluation\evaluate.py --language {locale} --resume-batch .\results\example-batch"""

_BATCH_TOOLS = r""".\.venv\Scripts\python.exe -B .\evaluation\evaluate.py --language es --help
.\.venv\Scripts\python.exe -B .\evaluation\evaluate.py --language en --help
.\.venv\Scripts\python.exe -B .\main.py analyze-batch .\results\example-batch --output .\results\example-export"""

_BATCH_HELP = {
    'es': """<p>En <strong>Herramientas</strong>, abre
<a href="#retention">Campaña experimental…</a> para revisar, ejecutar o reanudar un plan.
Para automatizarlo desde las fuentes usa <code>python main.py campaign</code> en el entorno del proyecto
o <code>CoastalFusion.exe campaign</code> si utilizas un ejecutable de Windows. Ambos admiten los argumentos del evaluador.
<code>analyze-batch</code> exporta los resultados guardados y <code>run</code> ejecuta un experimento.</p>
<p>Una campaña Monte Carlo repite el escenario con distintas semillas. Para cada condición y semilla,
se captura una sola entrada SAPIENT y se reproduce con Inmediato, Por grupos disponibles y uno o varios
periodos de Por ciclos con fase cero. Las variantes publican en la misma rejilla de 1 s.</p>
<h4>Opción avanzada desde el código fuente</h4>
<p>Abre PowerShell en la carpeta del repositorio. Usa Python 3.14 de 64 bits en Windows.
Si el entorno y las dependencias ya están preparados, pasa directamente al comando de la campaña.</p>
{setup}
<p>Utiliza un escenario JSON propio o uno de los ejemplos incluidos. Prueba primero este ejemplo de 60 s,
con dos semillas y seis variantes. Elige un nombre de carpeta nuevo si repites el comando.</p>
{campaign}
<ul>
<li><code>--seeds</code> acepta semillas individuales y rangos inclusivos como <code>41:42</code>.
<code>--capture-rate</code> fija el factor de aceleración solicitado para la captura.</li>
<li>El evaluador selecciona automáticamente el número de procesos según la CPU, la memoria
y el trabajo pendiente, y puede ajustarlo según el rendimiento. Usa la opción avanzada
<code>--workers N</code> para fijar un límite compartido por todas las condiciones o
<code>--workers 1</code> para ejecutar en serie.</li>
<li><code>--group-wait</code> fija la ventana receptora y <code>--cycles</code> enumera los periodos.
Los tiempos van en segundos y los argumentos numéricos usan punto decimal.</li>
<li>Elige un factor por condición. <code>--radar-noise-scale</code> escala el
ruido radar. <code>--channel-loss-scale</code> escala la probabilidad de pérdida en el canal.
<code>--delivery-delay-offset</code> suma segundos al retardo de entrega. <code>--delivery-jitter-scale</code>
escala solo su variación. <code>--delivery-delay-scale</code> escala el retardo y su variación.
Usa <code>--describe-condition</code> para ver los valores efectivos antes de capturar.</li>
<li><code>--output</code> fija la carpeta del lote. Los lotes nuevos usan compactos por defecto. <code>--retention full</code> conserva todos los SQLite.
Con <code>--recordings</code> puedes indicar un nombre bajo la carpeta de lotes predeterminada,
<code>recordings/Lotes</code>.
<code>--statistics-only</code> conserva las series y el resumen. Repite <code>--keep-sqlite SEMILLA:CONDICIÓN</code>
para conservar las grabaciones completas que elijas en ese modo. <code>baseline</code> identifica la condición base.</li>
<li><code>--capture-only</code> guarda la entrada para procesarla después con <code>--resume SQLITE</code>.
Al reanudar, <code>--retry-variant ID</code> permite repetir una variante. <code>--pilot</code> verifica
una semilla a 1× y 10×, con la opción de reutilizar el control 1× mediante <code>--baseline SQLITE</code>.
<code>--window INICIO:FIN</code> añade un resumen para un intervalo en segundos.</li>
</ul>
<p>Para evaluar varias condiciones con el mismo escenario y las mismas semillas, repite
<code>--condition</code> con <code>baseline</code> o <code>control=valor</code>. Todas las
combinaciones comparten la cola de trabajo y la carpeta de resultados. Elige
las opciones <code>--condition</code> o los controles directos para una sola condición.</p>
{conditions}
<p>Tras una interrupción, reanuda el lote en la misma carpeta. El evaluador conserva las combinaciones
de condición y semilla verificadas y ejecuta las pendientes. Mantén los archivos de trabajo hasta que termine el lote.</p>
{resume}
<p>El evaluador consolida las series en un orden fijo para ejecuciones en serie, en paralelo o reanudadas,
y exporta las tablas y figuras al completar el lote.
Estos comandos muestran la ayuda del evaluador en ambos idiomas y exportan un lote guardado
a una carpeta nueva.</p>
{batch_tools}
<h4>Consultar los resultados</h4>
<p><code>series.csv</code> contiene las métricas por instante. Un campo vacío indica un dato ausente.
<code>campaign-summary.json</code> describe las condiciones, semillas, variantes, parámetros y estado de las ejecuciones.
En <strong>Análisis → Abrir campaña… → Resultados agregados…</strong>, selecciona <code>campaign-summary.json</code>.
Para inspeccionar las trazas e informes de una ejecución, usa <strong>Abrir grabación…</strong> con su SQLite.</p>
<p>La exportación del analizador de lotes incluye estas tablas.</p>
<ul>
<li><strong>Por semilla</strong> muestra un resultado por semilla, condición, variante y métrica.</li>
<li><strong>Medias por variante</strong> resume los resultados de las semillas válidas para cada variante.</li>
<li><strong>Pareados por semilla</strong> resta el valor de la variante de referencia al de la variante evaluada
para la misma semilla y condición. La comparación usa sus instantes válidos comunes.</li>
<li><strong>Resumen pareado</strong> reúne esas diferencias. Un valor negativo de GOSPA indica menor error de
seguimiento en la variante evaluada respecto de la referencia. Consulta el número de pares válidos.</li>
</ul>
<p>Hay dos familias de comparaciones según las variantes disponibles. Si el lote incluye <strong>Inmediato</strong>,
se comparan grupos disponibles y cada periodo de ciclos frente a Inmediato. También se comparan los ciclos
frente a <strong>grupos disponibles</strong> cuando la ventana de agrupación, el periodo y la fase registrados
coinciden con la configuración de referencia del análisis.</p>
<p><strong>Comprueba el sentido de la resta.</strong> En los CSV de comparaciones, consulta la columna
<code>direction</code>. En el manifiesto, el campo
<code>mean_paired_gospa_differences_by_condition</code> usa Grupos menos ciclo.
<code>mean_paired_gospa_differences_from_immediate_by_condition</code> usa variante menos Inmediato.
En la gráfica se resta la política que hayas elegido como referencia.</p>
<p>La <strong>desviación típica muestral</strong> mide cuánto varían los valores de una semilla a otra,
en unidades de la métrica. En el resumen pareado mide la dispersión de las diferencias.
El <strong>intervalo de confianza del 95 %</strong> expresa la precisión con la que las semillas
estiman la media o la diferencia media. Si el intervalo de una diferencia incluye cero, el signo
de la diferencia media queda sin resolver al 95 %. Con una sola semilla o par válido se muestra el
resultado descriptivo y quedan vacíos la desviación típica y el intervalo.</p>
<p>En Análisis elige la magnitud y su representación. Consulta la AoI junto con la disponibilidad para
saber con qué frecuencia hubo datos de edad. Usa <strong>Componer y exportar…</strong> para preparar la figura.</p>
<p>En el repositorio, <code>docs/BATCH_RESULTS.md</code> explica el formato y el método estadístico.</p>""",
    'en': """<p>In <strong>Tools</strong>, open
<a href="#retention">Experimental campaign…</a> to review, run or resume a plan.
For automation, use <code>python main.py campaign</code> in the project environment when running from source
or <code>CoastalFusion.exe campaign</code> with a Windows build. Both accept the evaluator arguments.
<code>analyze-batch</code> exports saved results and <code>run</code> runs one experiment.</p>
<p>A Monte Carlo campaign repeats the scenario with different seeds. For each condition and seed, it captures
one SAPIENT input and replays it with Immediate, By available groups and one or more zero-phase cycle periods.
The variants publish on the same one-second grid.</p>
<h4>Advanced option for source checkouts</h4>
<p>Open PowerShell in the repository folder. Use 64-bit Python 3.14 on Windows.
If you already have the environment and dependencies set up, go straight to the campaign command.</p>
{setup}
<p>Use your own JSON scenario or one of the bundled examples. Start with this 60-second example,
with two seeds and six variants. Choose a new folder name if you repeat the command.</p>
{campaign}
<ul>
<li><code>--seeds</code> accepts individual seeds and inclusive ranges such as <code>41:42</code>.
<code>--capture-rate</code> sets the requested capture speed multiplier.</li>
<li>The evaluator automatically chooses the number of workers based on CPU, memory
and pending work, and can adjust it based on throughput. Use the advanced
<code>--workers N</code> option to set a limit shared across all conditions or
<code>--workers 1</code> for serial execution.</li>
<li><code>--group-wait</code> sets the receiver window and <code>--cycles</code> lists the cycle periods.
Times are in seconds. Use a decimal point in command arguments.</li>
<li>Choose one factor per condition. <code>--radar-noise-scale</code> scales radar
noise. <code>--channel-loss-scale</code> scales channel loss probability. <code>--delivery-delay-offset</code>
adds seconds to delivery delay. <code>--delivery-jitter-scale</code> scales only the variation of that delay.
<code>--delivery-delay-scale</code> scales both delay and variation. Use <code>--describe-condition</code>
to preview the effective values before capturing.</li>
<li><code>--output</code> sets the batch folder. New batches use compact states by default. <code>--retention full</code> keeps every SQLite recording.
With <code>--recordings</code> you can name a folder inside the default batch directory,
<code>recordings/Lotes</code>.
<code>--statistics-only</code> keeps the series and summary. Repeat <code>--keep-sqlite SEED:CONDITION</code>
to keep selected complete recordings in that mode. <code>baseline</code> identifies the unchanged condition.</li>
<li><code>--capture-only</code> saves the input for later processing with <code>--resume SQLITE</code>.
When resuming, <code>--retry-variant ID</code> reruns a variant. <code>--pilot</code> checks one seed at 1×
and 10×, with the option to reuse the 1× control using <code>--baseline SQLITE</code>.
<code>--window START:END</code> adds a summary for a time interval in seconds.</li>
</ul>
<p>To evaluate several conditions with one scenario and seed list, repeat <code>--condition</code>
with <code>baseline</code> or <code>control=value</code>. All pairs share one work queue and results folder.
Choose either repeated <code>--condition</code> options or direct flags for a single condition.</p>
{conditions}
<p>After an interruption, resume the batch in the same folder. The evaluator keeps verified
condition and seed pairs and runs the pending ones. Keep its working files until the batch completes.</p>
{resume}
<p>The evaluator consolidates the series in a fixed order for serial, parallel and resumed runs.
It exports the tables and figures when the batch completes.
These commands show evaluator help in both languages and export a saved batch to
a new folder.</p>
{batch_tools}
<h4>Reading the results</h4>
<p><code>series.csv</code> contains the metrics at each instant. An empty field indicates a missing value.
<code>campaign-summary.json</code> describes the conditions, seeds, variants, parameters and run status.
In <strong>Analysis → Open campaign… → Aggregate results…</strong>, select <code>campaign-summary.json</code>.
To inspect the tracks and reports for a run, use <strong>Open recording…</strong> with its SQLite file.</p>
<p>The batch analyser export includes the following tables.</p>
<ul>
<li><strong>By seed</strong> shows one result per seed, condition, variant and metric.</li>
<li><strong>Means by variant</strong> summarises the valid seed results for each variant.</li>
<li><strong>Paired by seed</strong> subtracts the reference variant's value from the evaluated variant's value
for the same seed and condition. The comparison uses the valid instants shared by both variants.</li>
<li><strong>Paired summary</strong> summarises those differences. A negative GOSPA difference indicates
lower tracking error for the evaluated variant relative to the reference. Check the number of valid pairs.</li>
</ul>
<p>There are two families of comparisons, depending on which variants the batch includes. If the batch includes
<strong>Immediate</strong>, available groups and each cycle period are compared with Immediate. Cycles are also
compared with <strong>available groups</strong> when the recorded grouping window, cycle period and phase match
the analysis reference settings.</p>
<p><strong>Check the subtraction order.</strong> In paired CSV files read the <code>direction</code> column.
In the manifest, <code>mean_paired_gospa_differences_by_condition</code> uses groups minus cycle.
<code>mean_paired_gospa_differences_from_immediate_by_condition</code> uses variant minus Immediate.
The chart subtracts the policy you chose as the reference.</p>
<p>The <strong>sample standard deviation</strong> shows how much the values vary between seeds, in the units
of the metric. In the paired summary it measures the spread of the differences.
The <strong>95% confidence interval</strong> shows how precisely the seeds estimate the mean or mean difference.
If the interval for a difference includes zero, its mean direction is unresolved at the 95% level.
With one valid seed or pair, the table shows the descriptive result and leaves the standard deviation and interval blank.</p>
<p>In Analysis select the quantity and representation. Read AoI alongside availability to see how often
ages were available. Choose <strong>Compose and export…</strong> to prepare the figure.</p>
<p>In the repository, <code>docs/BATCH_RESULTS.md</code> describes the format and statistical method.</p>""",
}


def _command_block(commands):
    return f'<pre style="white-space: pre-wrap">{escape(commands)}</pre>'

_GLYPH_SIZE = 16


def _heading_image(outline, colour, pixel_ratio):
    drawing = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">'
        f'<path d="{outline}" fill="none" stroke="{colour.name()}" '
        'stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/></svg>'
    )
    renderer = QtSvg.QSvgRenderer(QtCore.QByteArray(drawing.encode("ascii")))
    side = ceil(_GLYPH_SIZE * pixel_ratio)
    image = QtGui.QImage(side, side, QtGui.QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(QtCore.Qt.GlobalColor.transparent)
    with QtGui.QPainter(image) as painter:
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        renderer.render(painter)
    return image


class HelpDialog(QtWidgets.QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setProperty("translation_title", "Help")
        self.resize(850, 680)
        layout = QtWidgets.QVBoxLayout(self)
        search_row = QtWidgets.QHBoxLayout()
        self.search = QtWidgets.QLineEdit()
        self.search.setClearButtonEnabled(True)
        self.next_match = QtWidgets.QPushButton()
        self.next_match.setAutoDefault(False)
        self.feedback = QtWidgets.QLabel()
        self.feedback.setWordWrap(True)
        search_row.addWidget(self.search, 1)
        search_row.addWidget(self.next_match)
        layout.addLayout(search_row)
        layout.addWidget(self.feedback)
        self.feedback.hide()
        self.browser = QtWidgets.QTextBrowser()
        self.browser.setWordWrapMode(QtGui.QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        self.search.returnPressed.connect(self.find_next)
        self.search.textChanged.connect(self.feedback.hide)
        self.next_match.clicked.connect(self.find_next)
        QtGui.QShortcut(QtGui.QKeySequence.StandardKey.Find, self, activated=self.focus_search)
        QtGui.QShortcut(QtGui.QKeySequence.StandardKey.FindNext, self, activated=self.find_next)
        layout.addWidget(self.browser)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Close)
        self.contents_button = buttons.addButton(tr("Contents"), QtWidgets.QDialogButtonBox.ButtonRole.ActionRole)
        self.contents_button.clicked.connect(lambda: self.browser.scrollToAnchor("contents"))
        self.close_button = buttons.button(QtWidgets.QDialogButtonBox.StandardButton.Close)
        # Return belongs to the search field. Neither footer action should consume it.
        for action in (self.close_button, self.contents_button):
            action.setAutoDefault(False)
            action.setDefault(False)
        self.close_button.setProperty("translation_text", "Close")
        buttons.rejected.connect(self.accept)
        layout.addWidget(buttons)
        signals.language_changed.connect(self.retranslate)
        self.browser.ensurePolished()
        self.retranslate()

    def focus_search(self):
        self.search.setFocus()
        self.search.selectAll()

    def find_next(self):
        text = self.search.text().strip()
        if not text:
            self.focus_search()
            return
        document = self.browser.document()
        cursor = document.find(text, self.browser.textCursor().selectionEnd())
        if cursor.isNull():
            cursor = document.find(text)
        self.feedback.setVisible(cursor.isNull())
        if not cursor.isNull():
            self.browser.setTextCursor(cursor)
            self.browser.ensureCursorVisible()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QtCore.QEvent.Type.PaletteChange and hasattr(self, "close_button"):
            self.retranslate()

    def retranslate(self, *_):
        self.setWindowTitle(tr("Help"))
        self.close_button.setText(tr("Close"))
        self.contents_button.setText(tr("Contents"))
        self.search.setPlaceholderText(tr("Search help") + " (Ctrl+F)")
        self.search.setAccessibleName(tr("Search help"))
        self.next_match.setText(tr("Next match"))
        self.feedback.setText(tr("No matches in help"))
        self.feedback.hide()
        scroll = self.browser.verticalScrollBar()
        fraction = scroll.value() / scroll.maximum() if scroll.maximum() else 0.
        spanish = language().startswith("es")
        locale = "es" if spanish else "en"
        bodies = _HELP[locale]
        batch_help = _BATCH_HELP[locale].format(
            setup=_command_block(_SETUP), campaign=_command_block(_CAMPAIGN),
            conditions=_command_block(_BATCH_CONDITIONS), resume=_command_block(_BATCH_RESUME.format(locale=locale)),
            batch_tools=_command_block(_BATCH_TOOLS),
        )

        colour = self.browser.palette().color(QtGui.QPalette.ColorRole.Text)
        document = self.browser.document()
        links = []
        sections = []
        for anchor, es_title, en_title, outline in _SECTIONS:
            title = escape(es_title if spanish else en_title)
            icon = QtCore.QUrl(f"help-icon:{anchor}")
            image = _heading_image(outline, colour, self.browser.devicePixelRatioF())
            document.addResource(QtGui.QTextDocument.ResourceType.ImageResource, icon, image)
            glyph = f'<img src="{icon.toString()}" width="{_GLYPH_SIZE}" height="{_GLYPH_SIZE}">'
            links.append(f'<td width="50%" valign="top"><a href="#{anchor}">{glyph}&nbsp; {title}</a></td>')
            heading = f'<h3><a name="{anchor}"></a>{glyph}&nbsp; {title}</h3>'
            sections.append(heading + (batch_help if anchor == "batch-runs" else bodies[anchor]))
        if len(links) % 2:
            links.append("<td></td>")
        rows = (f"<tr>{first}{second}</tr>" for first, second in zip(links[::2], links[1::2]))
        contents = (f'<h2><a name="contents">Coastal Fusion</a></h2><h3>{tr("Contents")}</h3>'
                    f'<table cellpadding="3" width="100%">{"".join(rows)}</table>')
        style = (f"<style>a:link {{color: {colour.name()};}} "
                 "h3 {margin-top: 20px;} h4 {margin-bottom: 4px;}</style>")
        self.browser.setHtml(style + contents + "".join(sections))
        scroll.setValue(round(fraction * scroll.maximum()))
