# Coastal Fusion · Historial de versiones / Changelog

## [0.6.6](https://github.com/Alferciu/coastal-fusion/releases/tag/v0.6.6) · Primera publicación / Initial release

### Español

Coastal Fusion permite simular tráfico marítimo, seguir embarcaciones a partir de informes de radar, AIS y EO/IR y evaluar el resultado frente a una referencia simulada.

- **Simulador.** Edición de escenarios, rutas, sensores y condiciones de observación sobre mapas locales. Coordenadas WGS84, ENU local y UTM.
- **Consola de vigilancia.** Recepción de informes mediante un subconjunto de SAPIENT sobre TCP. Asociación, seguimiento y consulta de la procedencia de cada atributo.
- **Análisis.** Reproducción de grabaciones SQLite y comparación de políticas temporales mediante el error GOSPA y la edad de la información (AoI). Las capturas compactas CFC permiten reevaluar los estados conservados.
- **Experimentos.** Campañas por condiciones y semillas con estadísticas pareadas, selección del nivel de detalle guardado y reanudación a partir de resultados verificados.
- **Figuras.** Composición de mapas y gráficas, configuración editable en JSON y exportación a PDF, SVG, PNG y CSV.

La interfaz y la ayuda están disponibles en español e inglés. La [guía de inicio](docs/INICIO_RAPIDO.md) explica cómo realizar una simulación y abrir los ejemplos de Cartagena. El [protocolo experimental](docs/REPRODUCIBILIDAD.md) incluye el escenario y los argumentos del estudio de 100 semillas.

### English

Coastal Fusion simulates maritime traffic, tracks vessels using radar, AIS and EO/IR reports and evaluates the resulting tracks against a simulated reference.

- **Simulator.** Edit scenarios, routes, sensors and observation conditions on offline maps. Choose WGS84, local ENU or UTM coordinates.
- **Surveillance console.** Receive reports over TCP using a subset of SAPIENT. Inspect associations, tracks and the origin of each attribute.
- **Analysis.** Replay SQLite recordings and compare timing policies using GOSPA and age of information (AoI). Compact CFC captures support re-evaluation of retained states.
- **Experiments.** Run campaigns across conditions and seeds, compare paired results, choose what to save and resume from verified checkpoints.
- **Figures.** Combine maps and charts, save editable JSON configurations and export PDF, SVG, PNG and CSV.

The interface and built-in help are available in English and Spanish. The [quick start](docs/QUICK_START.md) covers simulation and the Cartagena examples. The [study protocol in Spanish](docs/REPRODUCIBILIDAD.md) provides the scenario and arguments for the 100-seed study.
