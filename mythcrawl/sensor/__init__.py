"""In-page DOM sensor script loader."""

from pathlib import Path

DOM_SENSOR_PATH = Path(__file__).parent / "dom_sensor.js"


def load_dom_sensor_script() -> str:
    return DOM_SENSOR_PATH.read_text(encoding="utf-8")
