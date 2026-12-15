"""The name the console's DAW list shows for this computer's bridge.

The console lists every DAW as "Studio One <version> <system> <IP> <name>" and cuts the line at its width, so about
18 letters of the name show. The default tells a Mac from a Windows PC ("SoySauce Mac", "SoySauce Windows"); with two
bridges of one kind, each computer gets its own name in the setup window (stored in settings.json in the support
folder, which the bridge reads at start). `--host-name` of the bridge still overrides it.
"""
import json
import os
import re

import sysdirs

SHOWN = 18                       # about what the console shows; longer works but is cut
LIMIT = 30                       # what is accepted


def default():
    return "SoySauce Windows" if sysdirs.is_windows() else "SoySauce Mac"


def path():
    return os.path.join(sysdirs.support_dir(), "settings.json")


def clean(text):
    """One line of plain text, at most LIMIT letters."""
    return re.sub(r"\s+", " ", re.sub(r"[\x00-\x1f\x7f]", " ", text or "")).strip()[:LIMIT].strip()


def _read():
    try:
        with open(path(), encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def get():
    return clean(_read().get("display_name", "")) or default()


def save(name):
    """Remember name (an empty one, or the default, goes back to the default). Returns the name in use."""
    name = clean(name)
    data = _read()
    if not name or name == default():
        data.pop("display_name", None)
    else:
        data["display_name"] = name
    os.makedirs(os.path.dirname(path()), exist_ok=True)
    with open(path(), "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    return name or default()
