# SoySauce Link bridge (cs18bridge.py)

**English** | [한국어](README.ko.md)

The bridge program. How it works: [../docs/how-it-works.md](../docs/how-it-works.md). Features and limitations:
[../README.md](../README.md).

## Files

| File | Role |
|---|---|
| `cs18bridge.py` | The bridge: UCNet to the console, MIDI to the Studio Pro device |
| `../fakedaw/fakedaw.py` | UCNet frame handling and the state tree (the bridge builds on it) |
| `studiopro-device/` | The Studio Pro device; `make_device.py` generates the 4 files in `surface/` |
| `app.m`, `app-assets/` | Menu bar app `SoySauce Link` (runs the bridge, on/off, about window) |
| `autostart.py` | Builds the app and registers the login item |
| `coremidi.py`, `fp16plug.py`, `songmarkers.py` | Virtual MIDI port (macOS), plug-in names, markers from the song file |
| `midiport.py`, `midiparse.py`, `sysdirs.py`, `filelock.py` | Platform choice for the MIDI port, MIDI byte parser, folder locations, file lock |
| `winmidi.py`, `winservice.py` | Windows: WinMM ports on two loopMIDI ports, start at login |
| `builtin-plugins.json` | Names and class IDs of Studio Pro's built-in plug-ins (80), used to restore cut insert names |
| `test_cs18.py`, `testkit.py` | Tests with a fake console and a fake DAW |

## Step-by-step install

`python3 ../install.py install` does all of this at once, including the device entry in step 3 and a backup of Studio Pro's
settings file. By hand, with Studio Pro closed:

1. `python3 studiopro-device/make_device.py`, then copy the 4 files of `studiopro-device/surface/` to
   `~/Library/Application Support/Fender/Studio Pro 8/User Devices/`.
2. `python3 ../tools/fp16_map.py --cs18ai` (knob mapping).
3. `python3 cs18bridge.py`; in Studio Pro add `PreSonus → CS18AI` with both ports set to `CS18AI`.
4. On the console, select the DAW `SoySauce Mac` (`SoySauce Windows` on Windows). The name is a setting (`--name` of install.py, or the field in the setup window) so that two bridges on one network can be told apart; `--host-name` of the bridge overrides it.

Options: `--no-plugin-follow`, `--no-markers`, `--recent FILE`, `--port-name NAME`, `--select-only`,
`--meter-log`, `--trace` (log every frame).

## Login item

```
python3 autostart.py install | status | restart | uninstall
```

- The menu bar app `SoySauce Link` (`~/Applications`) starts the bridge at login. Icon: grey off, yellow waiting,
  colour working.
- `install` copies the program files; run it again after editing the source. Building the app needs the Command
  Line Tools.
- `python3 ../install.py uninstall` removes all of it (login item, app, settings, logs, device files, Studio Pro entry).
  After an install, a copy of the uninstaller is kept in `~/Library/Application Support/SoySauce Link/app/`.
- While the login item runs, a second bridge started by hand is refused; run `uninstall` first to use options.
- Log: `~/Library/Logs/SoySauce Link/cs18bridge.log` (rotated at 5 MB; start-up errors in `agent.log`). Routine
  traffic is logged only with `--trace`.

## Tests

```
python3 test_cs18.py                          # the whole bridge, 74 checks, about 2 min, no hardware needed
python3 studiopro-device/test_surface.py      # every message the bridge sends has an input in the device
python3 test_winmidi.py                       # the Windows MIDI port class, with stand-in Windows calls (14 checks)
python3 test_windows_flow.py                  # the Windows install and uninstall flow, faked (19 checks)
node studiopro-device/test_device.js
node studiopro-device/test_component.js
```

After changing the device files, run `test_surface.py` and the JS tests as well.

## Release

`python3 ../tools/make_release.py` builds the folder for GitHub from an allow list and fails if it finds private
values. `python3 ../tools/make_dmg.py` builds the disk image from it.
