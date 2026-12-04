"""Read the installation's preserved register map as literal data."""
import ast
from pathlib import Path

MAP_FILENAME = "chameleon_devices.py"
GROUPS = {
    "DIMMER_LIGHTS", "ONOFF_LIGHTS", "MOTION_SENSORS", "OPENING_SENSORS",
    "FANS", "OUTLETS", "THERMOSTATS", "GATES", "SHUTTERS", "BUTTONS",
}


def read_device_map(path: Path) -> dict[str, list[dict]]:
    groups = {}
    for node in ast.parse(path.read_text(encoding="utf-8-sig")).body:
        if not isinstance(node, ast.Assign) or len(node.targets) != 1:
            continue
        target = node.targets[0]
        if isinstance(target, ast.Name) and target.id in GROUPS:
            items = ast.literal_eval(node.value)
            if not isinstance(items, list) or not all(isinstance(item, dict) for item in items):
                raise ValueError(f"{target.id} must be a list of device records")
            groups[target.id] = items
    missing = GROUPS - groups.keys()
    if missing:
        raise ValueError(f"Missing device groups: {', '.join(sorted(missing))}")
    return groups
