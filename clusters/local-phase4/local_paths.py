"""Read only local directory settings, never source a shell file."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DEFAULTS = {"FORGE_CONFIG_DIR":"~/.config/forge-local-v2",
            "PLATFORM_CACHE":"~/.cache/forge/charts",
            "PHASE4_RENDER_DIR":"~/.local/state/forge/rendered"}


def paths(root=ROOT):
    settings = DEFAULTS.copy()
    source = root/".env"
    if source.is_file():
        for line in source.read_text().splitlines():
            key, sep, value = line.partition("=")
            if sep and key.strip() in settings and value.strip():
                settings[key.strip()] = value.strip().strip("'\"")
    result = {}
    for key, value in settings.items():
        path = Path(os.environ.get(key) or value).expanduser()
        if not path.is_absolute():
            raise ValueError(f"Use an absolute or ~/ path for {key}")
        result[key] = path.resolve()
    return result
