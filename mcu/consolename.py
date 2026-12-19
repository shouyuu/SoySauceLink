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


DEFAULTS = ("SoySauce Mac", "SoySauce Windows", "SoySauce LUNA")
DAWS = ("studiopro", "mcu")
UNITS = (1, 6)                    # LUNA takes up to six Mackie Control units: 48 tracks


def default():
    if daw() == "mcu":
        return "SoySauce LUNA"
    return "SoySauce Windows" if sysdirs.is_windows() else "SoySauce Mac"


def daw():
    """Which DAW the bridge talks to: "studiopro" (its own device) or "mcu" (a Mackie Control surface, LUNA)."""
    value = _read().get("daw", "studiopro")
    return value if value in DAWS else "studiopro"


def units():
    """How many Mackie Control units the bridge makes (8 tracks each)."""
    try:
        return max(UNITS[0], min(UNITS[1], int(_read().get("mcu_units", UNITS[1]))))
    except (TypeError, ValueError):
        return UNITS[1]


def save_daw(choice, count=None):
    data = _read()
    if choice not in DAWS:
        raise ValueError("unknown DAW %r" % choice)
    if choice == "studiopro":
        data.pop("daw", None)
    else:
        data["daw"] = choice
    if count is not None:
        data["mcu_units"] = max(UNITS[0], min(UNITS[1], int(count)))
    os.makedirs(os.path.dirname(path()), exist_ok=True)
    with open(path(), "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)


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
    if not name or name in DEFAULTS:                  # a default (of either DAW) follows the DAW, it is not stored
        data.pop("display_name", None)
    else:
        data["display_name"] = name
    os.makedirs(os.path.dirname(path()), exist_ok=True)
    with open(path(), "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    return name or default()
