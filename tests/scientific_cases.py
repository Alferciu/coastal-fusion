"""Current-format scientific fixtures, separate from ordinary application data."""

from pathlib import Path

from coastal_fusion.config import ScenarioConfig


SCIENTIFIC_FOLDER = Path(__file__).parent / "fixtures" / "scientific"
CORE_CASES = (
    "01_radar.json", "02_radar_ais.json", "03_three_sources.json",
    "04_multiple_vessels.json", "05_outage.json", "06_losses.json",
    "07_delays.json", "08_out_of_sequence.json", "09_empty_scene.json",
)
CASE_FILENAMES = (*CORE_CASES, "v4_harbour.json", "v4_random.json")


def load_case(filename):
    return ScenarioConfig.load(SCIENTIFIC_FOLDER / filename)


def scientific_cases():
    return {config.name: config for config in map(load_case, CASE_FILENAMES)}
