# SoySauce Link

**English** | [한국어](README.ko.md)

Use a PreSonus StudioLive CS18AI as a control surface for Fender Studio Pro 8 on macOS and (experimental) Windows,
and, experimentally, for Universal Audio LUNA on macOS.

The CS18AI talks UCNet to its DAW and works natively only with Studio One up to 7.2.3. SoySauce Link plays the DAW's
part on the network, announcing itself to the console as Studio One 7.2.3, and talks to Studio Pro through a custom
control surface device and a virtual MIDI port. Console firmware is not touched. How both sides work is described in
[docs/how-it-works.md](docs/how-it-works.md).

Unofficial project, not affiliated with PreSonus or Fender.

## Features

- Faders, pan, mute, solo, select, record arm, track names and colours, layers (tracks, FX, buses, outputs)
- Transport, markers, send mixes (Mix 1–8), automation modes
- Option + rewind / forward: one bar back or forward; held, it winds
- Insert list, plug-in windows, plug-in knobs and bypass
- Level meters and gain reduction meters

## Limitations

- No cue mixes (Mix 9–16), no "all sends off" button, at most 8 sends per track, at most 128 tracks.
- In Touch mode the console fader returns after about 0.8–1.0 s (about 0.1 s with Studio One).
- The console cannot show purple well; such tracks get the nearest colour it can show.
- If Studio Pro crashes, the console may keep showing its last state.
- Windows support is experimental: it has been tried on one Windows 10 computer. It needs loopMIDI and does not add Studio Pro's device entry for you (see below). LUNA is macOS only.

## LUNA (experimental, macOS only)

SoySauce Link can drive LUNA instead of Studio Pro. It shows LUNA virtual Mackie Control surfaces, so nothing is
installed into LUNA. Choose it in the setup window, or later from the menu bar icon under **DAW**, together with the
number of tracks (8 to 48).

Then, once:

1. In LUNA > Settings > Controllers add one Mackie Control per 8 tracks, with input and output `SoySauce MCU 1`,
   `SoySauce MCU 2` and so on, in that order. Leave "Extender" and "Focus Module" unticked on these and turn "Bank to
   selected track" off. LUNA lays all such surfaces side by side in slot order as one long surface, which is how the
   console gets tracks 1-8, 9-16 and so on.
   Another controller (a jog wheel unit, for example) needs "Focus Module" ticked, or a slot after the SoySauce ones:
   otherwise it takes eight tracks out of the middle. LUNA has 6 slots in all, so one other controller leaves 40 tracks.
2. On the console leave Mixer Control at None and pick this computer's entry in Software Control.

LUNA's main output strip ("Show Main track") becomes the console's Main fader, not one more track.

Works: track names, faders, pan, mute, solo, select, record arm, transport, level meters. Not available over Mackie
Control: inserts and plug-in knobs, sends, markers, track colours, gain reduction. Track names are cut to 7 letters.
The top of the console's fader (printed +10) is LUNA's +12 dB; up to the +5 mark the scale matches.

## Requirements

- StudioLive CS18AI on the same subnet as the computer
- macOS (tested on 27.3) with the Command Line Tools (`xcode-select --install`)
- Fender Studio Pro 8. Knob layouts are copied from its `UCNET Remote` surface settings.

## Requirements on Windows (experimental)

- Windows 10 or 11 and [loopMIDI](https://www.tobias-erichsen.de/software/loopmidi.html) with two ports named exactly
  `CS18AI to DAW` and `CS18AI from DAW`. Windows cannot create virtual MIDI ports without a driver, and loopMIDI is the
  free one; it is not included.
- `SoySauceLink-Setup.exe` has Python inside. Open it: a window with Install and Uninstall buttons (it can also install loopMIDI with winget). `SoySauceLink-Setup.exe --cli` is the same as a menu in a console, with the self-test. It is not signed,
  so SmartScreen says "unknown publisher" the first time: More info > Run anyway. To build it yourself:
  `py -3 tools\build_windows.py`. Without the .exe: Python 3.8 or newer and `py -3 install.py install`.
- Run the self-test first (menu item 4, or `py -3 tools\win_selftest.py`). It checks the folders, the two ports and the
  network and prints a report.

## Install

Quit Studio Pro first.

**From the disk image.** The image is not signed, so macOS blocks a double-click on files from a download. Either
run `xattr -d com.apple.quarantine ~/Downloads/SoySauceLink-<version>.dmg` once before opening it, or on macOS 14 and older right-click
`SoySauce Link Setup.app` and choose Open. If macOS still refuses (macOS 15 and later no longer has right-click >
Open for unsigned apps), open the app once, close the message, then press "Open Anyway" in System Settings > Privacy &
Security. The app is a window with Install and Uninstall buttons (`Setup.command` next to it is the same as a menu in
Terminal). Or skip all that and run
`/usr/bin/python3 "/Volumes/SoySauce Link/SoySauce Link Setup.app/Contents/Resources/SoySauceLink/install.py" install`
in Terminal.

**From source.**

```bash
python3 install.py install      # add --dry-run to preview; `status` shows what is installed
```

On Windows open `SoySauceLink-Setup.exe` and choose Install, or run `py -3 install.py install` from the unpacked release (no disk image); it needs the two loopMIDI ports and
starts the bridge at login with a tray icon, and you add the external device in Studio Pro yourself (receive port
`CS18AI to DAW`, send port `CS18AI from DAW`). On macOS both ways copy the device files, create the knob mapping, add the external device `CS18AI` (both ports `CS18AI`) to Studio Pro's
device list after backing up its settings file, and register the menu bar app and login item. Then, by hand:

1. Allow local network access when asked (and removable volumes if your songs are on an external disk).
2. Start Studio Pro and check that Preferences > External Devices lists `CS18AI`.
3. On the console, select this computer's entry in the DAW list: `SoySauce Mac` or `SoySauce Windows` unless you changed the name. The setup window has a "Name on the console" field for that; give each computer its own name when two bridges of one kind share a network (the console also shows each one's IP). Only one of them can be connected to the console at a time.

Turn off any other bridge or daemon that claims the CS18AI. For a step-by-step install and the developer notes, see
[mcu/README.md](mcu/README.md).

## Uninstall

Quit Studio Pro, then open `SoySauce Link Setup.app` and press Uninstall (or double-click `Uninstall SoySauce Link.command` in
`~/Applications` after installing), or run `python3 install.py uninstall`. One run removes everything: the menu bar app, login item, program
copy, settings, logs, the device files and mapping, and the `CS18AI` entry in Studio Pro's device list. Backups of
Studio Pro's settings file are kept.

## License

MIT ([LICENSE](LICENSE)). The terms for the name, symbol and icons, and the trademark and protocol notices, are in
[NOTICE.md](NOTICE.md).
