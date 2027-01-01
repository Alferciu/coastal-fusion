# Documentación · Coastal Fusion 0.6.6

[Inicio en español](../README.md) · [English overview](../README.en.md) · [Galería](GALLERY.md) · [Primera publicación](../CHANGELOG.md)

## Elegir un recorrido

| Objetivo | Punto de entrada |
|---|---|
| Probar el programa | [Inicio rápido](INICIO_RAPIDO.md) · [Quick start](QUICK_START.md) · [User guide](USER_GUIDE.md) |
| Explorar un escenario | [Demostración de seis embarcaciones, 180 s](DEMONSTRATION.md) · [Evaluación integral, 290 s](EVALUACION_INTEGRAL.md) |
| Entender un informe | [Arquitectura y temporización](ARCHITECTURE.md) · [Mensajes SAPIENT](SAPIENT_SUBSET.md) · [Parámetros científicos](SCIENTIFIC_PARAMETERS.md) |
| Analizar una grabación | [Espacio de trabajo](STUDY_WORKSPACE.md) · [Reproducción y métricas](ANALYSIS.md) · [Análisis posterior](POSTHOC_ANALYSIS.md) |
| Diseñar un experimento | [Método y poblaciones](EXPERIMENTS.md) · [Ejecución y recuperación de lotes](BATCH_RESULTS.md) · [Conservación y formato CFC](COMPACT.md) |
| Contrastar políticas | [Análisis de campañas](CAMPAIGN_ANALYSIS.md) · [Contrato de datos y estadística](ANALYSIS_CONTRACT.md) |
| Repetir el estudio de 915 s | [Protocolo de Cartagena](REPRODUCIBILIDAD.md) · [Escenario](reproduction/cartagena_evaluacion_definitiva.json) · [Argumentos](reproduction/cartagena-066.json) |
| Preparar una figura | [Compositor](FIGURE_COMPOSER.md) · [Mapas y capas](FIGURE_MAPS.md) · [Formatos de salida](FIGURE_FORMATS.md) |
| Revisar la implementación | [Pruebas y compilación](VALIDATION.md) · [Geografía y atlas](LOCAL_GEOGRAPHY.md) · [Limitaciones](LIMITATIONS.md) · [Atribuciones](ATTRIBUTIONS.md) · [Licencia](../LICENSE.es.md) · [Terceros](../THIRD_PARTY_NOTICES.md) |

## Qué archivo abrir

- **SQLite** conserva el detalle necesario para inspeccionar informes y reconstruir la evolución entre publicaciones.
- **CFC** permite estudiar estados de publicación conservados. Para reconstruir decisiones a partir de mensajes originales hace falta la grabación completa.
- **Campaña** requiere conservar juntos `campaign-summary.json` y `series.csv`. Para consultas por objeto o por estado, mantén también las capturas correspondientes.
- **Figura editable** requiere su receta JSON y el acceso a las fuentes identificadas en ella. Conserva los archivos exportados junto a la receta si quieres verificar sus huellas.

La ayuda local se abre con **F1**. La interfaz y la ayuda permiten trabajar en español e inglés. Los recorridos de inicio y reproducción están en español y las referencias técnicas se mantienen principalmente en inglés.
