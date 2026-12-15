# How it works

**English** | [한국어](how-it-works.ko.md)

Part 1 describes how Studio One talks to the CS18AI. Part 2 describes how SoySauce Link reproduces that on
Studio Pro 8. Everything here was learned by watching the network traffic of Studio One 7.2.3 and the console,
and by measuring on hardware. The raw notes (Korean) are in [protocol-notes.md](protocol-notes.md).

## 1. How Studio One talks to the CS18AI

The console speaks UCNet. The DAW is the server, the console is the client.

### Discovery (UDP 47809, broadcast)

- Each side announces itself with `DA`: a name, a kind and an id. The DAW sends
  `Studio One/7.2.3.108761 macOS Arm64`, kind `DAW`, `<id>.studioapp7` and the host name. The two header bytes carry
  the DAW's TCP port. The console announces `StudioLive CS18 AI`, kind `AUD`.
- `DL` says "leaving" (sent four times). `NO` asks everyone to announce.
- The console accepts DAWs up to Studio One 7.2.3. It ignores the announcement of Studio Pro 8.
- The user picks the DAW on the console once; after that the console reconnects by itself. The DAW keeps the same
  id across restarts.

### Session (TCP)

The console connects to the DAW's TCP port and sends `UM` (its UDP port) and `JM Subscribe`
(`clientInternalName` is `professorx`). Then it sends `KA` keep-alives about every 1.5 s.

Every frame is `"UC" 00 01 | length u16 LE | type (2 ASCII) | body`, and the body starts with 4 bytes of
direction tags.

| Type | Content |
|---|---|
| `JM` | u32 length + JSON (`Subscribe`, `SubscriptionReply`, `InvokeCommand`) |
| `ZM` | u32 length + zlib JSON (`Synchronize`, `AdviseCommands`, `UpdateTimeContext`) |
| `CK` | a `ZM` cut into chunks of 16256 bytes: offset, total, size, data |
| `PV` | parameter path, NUL, float (a value) |
| `PS` | parameter path, NUL, string |
| `PE` | the console began (`02 00`) or ended (`00 00`) touching a control |
| `TC`, `BO` | loop range, event lists (markers) |

The DAW answers `Subscribe` with: the command list (`AdviseCommands`, 51 categories), the time context, `TC`, four
`BO` lists, a first `Synchronize`, and `SubscriptionReply` last. After a song has loaded it sends the full
`Synchronize` again.

### State and edits

`Synchronize` is the whole state of the DAW as one tree: `transport`, `mixer` (`channel/chN`, `sub/chN`, `main/ch1`,
`listen/ch1`, `input/chN`, `focus`), `controls` (`p0`–`p24`: the console's 16 knobs and 9 buttons), `surface`
(the focused plug-in), `document`, and more. Each strip holds `label`, `color`, `volume`, `pan`, `mute`, `solo`,
`selected`, `recordArmed`, `automationMode`, `inserts/slotK`, `sends/slotM` and so on. Values are floats from 0 to 1.

After that, only changes travel, as `PV` and `PS` with the same paths, in both directions.

- Console to DAW: `PE` begins a touch, a stream of `PV` follows, `PE` ends it. A fader, for example, is
  `mixer/channel/ch3/volume`. Transport keys are `transport/start`, `transport/stop`, and so on.
- DAW to console: the DAW **echoes every `PV` it receives**; this is what keeps a motor fader where the hand put it.
  Changes made in the DAW use the same messages.
- `automationMode`: 0 off, 0.25 read, 0.5 touch, 0.75 latch, 1.0 write.

### Plug-ins, markers and commands

- Opening an insert: the console sends `PV …/inserts/slotK/edit = 1` and `JM InvokeCommand` (`Select Client`). The
  DAW opens the plug-in, answers `edit = 1`, sets `PS surface/focusDeviceName` and the other `surface/focus*` values,
  `PV surface/focusBypass`, and fills `controls/pN` with `title`, `text` and `value`. The console draws the knob
  screens from those.
- Knobs are `PE`/`PV controls/pN/value`; bypass is `PV …/inserts/slotK/bypass`.
- Markers: the DAW sends the list as a `BO` event list. The console calls `InvokeCommand` with `Recall Marker N` or
  `Goto Previous/Next Marker`.

### UDP (DAW to console)

The DAW sends from the same UDP socket that announces, and the header port equals the TCP port.

- `MS`, about 30 times a second: level meters (name `\0\0\0\0`) and gain reduction (`Redu`), one value per strip.
  A reduction LED step is 1000 = 2 dB.
- `TC`: the song position while playing. `MB`: an activity flag.

## 2. How SoySauce Link does it on Studio Pro 8

Studio Pro 8 has no UCNet support, so the bridge plays the DAW's part and translates to what Studio Pro offers: a
control surface device and MIDI.

```
CS18AI <-- UCNet over the LAN --> bridge (cs18bridge.py) <-- virtual MIDI "CS18AI" --> Studio Pro device "PreSonus > CS18AI"
```

### Console side

`cs18bridge.py` (on top of `fakedaw/fakedaw.py`) announces itself exactly as Studio One 7.2.3, answers `Subscribe`
in Studio One's order, builds the `Synchronize` tree from what Studio Pro reports, and echoes every `PV`. It keeps one
copy of the state: console edits go to Studio Pro, and Studio Pro's changes go to the console as `PV`/`PS`. It sends
the meters over UDP.

### Studio Pro side: a custom device

`mcu/studiopro-device/make_device.py` generates a JavaScript control surface device (`PreSonus > CS18AI`,
4 files copied to `User Devices`). It cannot use the usual MIDI controller mapping, so it works like this:

- **Studio Pro to bridge.** The device uses a bank that holds all channels at once, so every track, FX channel and bus
  arrives together with its full name. Each control is reported as `name=value` in a SysEx message, only when it
  changes. The track type is found with banks filtered by type.
- **Bridge to Studio Pro.** Switches are MIDI CCs (0 or 127). Continuous values go through *carriers*: 16 device
  parameters, one per MIDI channel, which the device connects to the target (a fader, a knob) and which the bridge
  moves with pitch bend. Studio Pro ignores a repeated value, so the bridge sends a neighbouring value first.
  An action is a CC whose value differs every time.
- **Re-connect.** Insert names and knob aliases have to be connected again after the channel or plug-in changes. The
  bridge asks the device to refresh when the selection changes and once a second to notice added inserts.

### Plug-ins

The plug-in that has the focus is read from the `Editor` device (`focusDeviceName`). The console's knobs `p0`–`p24`
are mapped by `tools/fp16_map.py --cs18ai`, which copies the knob layout the console already has for every plug-in
from Studio Pro's `UCNET Remote` surface data into `PreSonus CS18AI.surfacedata`. Opening a slot makes the device
focus that insert, so its parameters show up on the knobs; bypass works on the focused plug-in. Studio Pro cuts insert
names to 10 characters, so the bridge restores the full names from the list of Studio Pro's built-in plug-ins that
ships with it (`mcu/builtin-plugins.json`, written by `tools/make_builtin_plugins.py`), and from an optional list of the
plug-ins installed on the computer.

### Windows

Windows cannot create a virtual MIDI port from a program, so the bridge opens two loopMIDI ports that the user creates:
`CS18AI to DAW` (the bridge writes, Studio Pro receives) and `CS18AI from DAW` (Studio Pro sends, the bridge reads). The
bridge talks to them with WinMM through `ctypes` (`mcu/winmidi.py`); everything above that layer is the same as on macOS.
It starts at login from the user's Run key, and `install.py uninstall` asks it to leave through a stop file so the
console is told goodbye.

### Meters

The device reports Studio Pro's meter values every 30 ms. The bridge converts them to dB and then to the console's LED
steps (the channel meters are compressed, the main meter is linear from -60 to +6 dB). Gain reduction is linear in
dB over 144 dB in Studio Pro; the console value is dB × 500.

### Keeping both sides consistent

- A value the console just moved is not overwritten by Studio Pro's echo for 0.6 s.
- A strip's values wait 30 ms before they are sent, and are dropped if the strip no longer shows the same track,
  so tracks that are added, removed or moved do not write values to the wrong fader.
- Studio Pro's order of strips is: tracks, FX, buses, then the outputs with Main last. The bridge works out where the
  tracks end from that.
- When Studio Pro closes a song or quits, the strips go empty. The bridge zeroes the meters, and after 2 s it sends
  `DL` four times and drops the connection, as Studio One does.

### Where it differs from Studio One

After a fader is let go in Touch mode, Studio One's value ramp moves the console fader in about 0.1 s. With the bridge
the fader moves after about 0.8–1.0 s, although the bridge sends the same messages at the same times. The cause is
not found. What was ruled out is listed in the last section of [protocol-notes.md](protocol-notes.md).
