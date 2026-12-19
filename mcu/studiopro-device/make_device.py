#!/usr/bin/env python3
"""Generate the "PreSonus CS18AI" Studio Pro surface device.

One device on one MIDI port ("CS18AI") carries the whole mixer, the selected channel's
inserts, the focused plug-in's parameters, transport and markers. The files go to
surface/ next to this script; copy them to Studio Pro's "User Devices" folder.

DAW -> bridge: SysEx F0 7D 43 18 <text> F7, text = "<control>=<value>", every UTF-16
code unit as three 7-bit bytes.

Bridge -> DAW (measured in Studio Pro 8.2: NRPN values are not scaled, SysEx does not
reach the parameters):
  switches            CC value 0 / 127, channel = kind, number = strip
  actions             one CC, channel = kind, number = index, value = carrier + 1 (+ 64 every
                      other time, so that it always differs: the DAW reports changes, and it may
                      look at a value late, so a pulse back to 0 can be missed)
  faders, pans, knobs an action that aims a carrier at the target, then pitch bend on that
                      carrier's MIDI channel (16 carriers, one per finger). A carrier is an alias
                      of the target parameter, so the DAW scales the value itself. A value equal
                      to the last one is ignored: send a neighbour first.
(Notes on other channels than 1 are not matched, and Invoke does not pass arguments for them.)
"""
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "surface")

CLASS_ID = "{C518A100-18C5-4F0A-9B16-0C5181AAD001}"
CHANNELS, OUTPUTS, INSERTS, KNOBS, MARKERS = 128, 16, 16, 25, 32
BAR_BACK, BAR_FWD = MARKERS + 2, MARKERS + 3        # on the marker channel, after next / previous marker
TYPED = (("b", 32, "kAudioBus"), ("f", 32, "kAudioFX"), ("v", 16, "kAudioVCA"))    # banks that tell the type
SYSEX_HEADER = [0x7D, 0x43, 0x18]
# meters: F0 7D 43 19 <block> then 64 levels of two 7-bit bytes (0..16383), slot = strip * 2 + side,
# strips 0..127 = all channels, 128..143 = outputs. Gain reduction follows the levels, one value per
# strip from REDUCTION_AT: how much is taken off, 16383 = all of it.
REDUCTION_AT = 2 * (128 + 16)
METER_HEADER = [0x7D, 0x43, 0x19]
METER_BLOCK = 64

# MIDI channels (0-based) of the bridge -> DAW messages
CC_MUTE, CC_SOLO, CC_SELECT, CC_ARM = 1, 2, 3, 4
CC_OUT_MUTE, CC_OUT_SOLO, CC_OUT_SELECT, CC_MISC = 5, 6, 7, 8
MISC_BYPASS, MISC_INSERTS_ALL, MISC_INSERT_BYPASS = 0, 1, 16             # CC numbers on CC_MISC
CC_AUTO = 15                        # automation mode of channel <number>: value / 127 is the mode, 0..1
OUT_AUTO = 32                       # automation mode of output n: CC number OUT_AUTO + n on CC_OUT_MUTE
ACT_OPEN, ACT_VOLUME, ACT_PAN, ACT_OUT, ACT_MARKER, ACT_TRANSPORT = 0, 9, 10, 11, 12, 13
ACT_TOUCH = 14
BYPASS_ON, BYPASS_OFF = 32, 64                                           # CC numbers on ACT_OPEN, + slot
OUT_KNOB, ACT_REFRESH = 32, 127                                          # CC numbers on ACT_OUT / ACT_OPEN
CARRIERS = 16
# Sends: SEND_SLOTS per channel. They have their own carriers (the last SEND_CARRIERS), and one aim
# address per channel whose value says which: carrier + 4 * slot + 32 * (0 level, 1 mute).
SEND_SLOTS, SEND_CARRIERS = 8, 4
SEND_AIM = [(13, 8 + i) if i < 112 else (14, 16 + i - 112) for i in range(128)]     # (MIDI channel, CC)
RESEND_CHANNEL = CC_MISC
RESEND_CC = 90                                                           # on RESEND_CHANNEL: report all again
TRANSPORT = ("start", "stop", "record", "loop", "rewind", "fastForward", "returnToZero")


def build():
    controls, outputs, actions, meters, reductions = [], [], [], [], []
    all_map, out_map, typed_maps, insert_map, focus_map, global_map, transport_map = [], [], [], [], [], [], []

    def output(name, kind=None):
        outputs.append(name)
        attr = ' type="%s"' % kind if kind else ""
        controls.append('<Control name="%s"%s options="transmit"/>' % (name, attr))

    def receive(name, message, kind=None):
        attr = ' type="%s"' % kind if kind else ""
        controls.append('<Control name="%s"%s options="receive">\n\t\t\t%s\n\t\t</Control>' % (name, attr, message))

    def cc(channel, number):
        return '<MidiMessage status="Controller" address="%d" channel="%d"/>' % (number, channel)

    def action(name, channel, number, method, index=0):
        """A CC that makes the component call method(index)."""
        receive(name, cc(channel, number))
        param = "act%d" % len(actions)
        actions.append([param, method, index])
        global_map.append('<Value control="%s" param="%s"/>' % (name, param))

    def text(name, param, rows):
        output(name, "textdisplay")
        rows.append('<String control="%s" param="%s"/>' % (name, param))

    def strip(prefix, i, rows, switches, auto):
        output("%s_auto[%d]" % (prefix, i))
        receive("%s_in_auto[%d]" % (prefix, i), cc(*auto))
        rows.append('<Value control="%s_auto[%d]" param="automationMode"/>' % (prefix, i))
        rows.append('<Value control="%s_in_auto[%d]" param="automationMode"/>' % (prefix, i))
        for side, (field, param) in enumerate((("ml", "level1"), ("mr", "level2"))):
            name = "%s_%s[%d]" % (prefix, field, i)
            meters.append(name)                     # in slot order: a then o, left then right
            controls.append('<Control name="%s" options="transmit fastupdate"/>' % name)
            rows.append('<Value control="%s" param="%s"/>' % (name, param))
        name = "%s_red[%d]" % (prefix, i)
        reductions.append(name)                 # in strip order: a then o
        controls.append('<Control name="%s" options="transmit fastupdate"/>' % name)
        rows.append('<Value control="%s" param="reduction"/>' % name)
        output("%s_stereo[%d]" % (prefix, i))
        rows.append('<Value control="%s_stereo[%d]" param="stereo"/>' % (prefix, i))
        for field, param in (("label", "label"), ("num", "number")):
            text("%s_%s[%d]" % (prefix, field, i), param, rows)
        output("%s_color[%d]" % (prefix, i), "rgb")
        rows.append('<PlainValue control="%s_color[%d]" param="color"/>' % (prefix, i))
        for field, param, channel in (("vol", "volumeFader", None), ("pan", "pan", None)) + switches:
            output("%s_%s[%d]" % (prefix, field, i))
            rows.append('<Value control="%s_%s[%d]" param="%s"/>' % (prefix, field, i, param))
            if channel is not None:
                receive("%s_in_%s[%d]" % (prefix, field, i), cc(channel, i))
                rows.append('<Value control="%s_in_%s[%d]" param="%s"/>' % (prefix, field, i, param))

    for i in range(CHANNELS):
        rows = []
        strip("a", i, rows, (("mute", "mute", CC_MUTE), ("solo", "solo", CC_SOLO), ("sel", "selected", CC_SELECT),
                             ("arm", "recordArmed", CC_ARM)), (CC_AUTO, i))
        all_map.append((i, rows))
        action("aim_vol[%d]" % i, ACT_VOLUME, i, "onVolume", i)
        action("aim_pan[%d]" % i, ACT_PAN, i, "onPan", i)
        action("aim_snd[%d]" % i, SEND_AIM[i][0], SEND_AIM[i][1], "onSend", i)
        rows.append('<Bank target="Sends" name="SendsBankElement">')
        for slot in range(SEND_SLOTS):
            k = i * SEND_SLOTS + slot
            rows.append("\t<Strip>")
            port = []
            text("snd_port[%d]" % k, "sendPort", port)
            rows += ["\t\t" + r for r in port]
            for name, param in (("snd_level[%d]" % k, "sendLevelSlider"), ("snd_mute[%d]" % k, "sendMute")):
                output(name)
                rows.append('\t\t<Value control="%s" param="%s"/>' % (name, param))
            if k == 0:              # to compare the two level parameters on the real DAW
                output("sdiag")
                rows.append('\t\t<Value control="sdiag" param="sendlevel"/>')
            rows.append("\t</Strip>")
        rows.append("</Bank>")
    for i in range(OUTPUTS):
        rows = []
        strip("o", i, rows, (("mute", "mute", CC_OUT_MUTE), ("solo", "solo", CC_OUT_SOLO),
                             ("sel", "selected", CC_OUT_SELECT), ("arm", "recordArmed", None)), (CC_OUT_MUTE, OUT_AUTO + i))
        out_map.append((i, rows))
        action("aim_ovol[%d]" % i, ACT_OUT, i, "onOutputVolume", i)
    for prefix, size, _ in TYPED:
        entries = []
        for i in range(size):
            rows = []
            for field, param in (("label", "label"), ("num", "number")):
                text("%s_%s[%d]" % (prefix, field, i), param, rows)
            entries.append((i, rows))
        typed_maps.append((prefix, size, entries))

    # the selected channel and its inserts (names and bypass through the component's aliases)
    for field, param in (("label", "label"), ("num", "number")):
        text("focus_%s" % field, param, focus_map)
    for i in range(INSERTS):
        text("ins_name[%d]" % i, "iname%d" % i, global_map)
        output("ins_bypass[%d]" % i)
        receive("ins_in_bypass[%d]" % i, cc(CC_MISC, MISC_INSERT_BYPASS + i))
        global_map += ['<Value control="ins_bypass[%d]" param="ibypass%d"/>' % (i, i),
                       '<Value control="ins_in_bypass[%d]" param="ibypass%d"/>' % (i, i)]
        action("ins_open[%d]" % i, ACT_OPEN, i, "onOpenInsert", i)
        action("ins_on[%d]" % i, ACT_OPEN, BYPASS_ON + i, "onBypassOn", i)
        action("ins_off[%d]" % i, ACT_OPEN, BYPASS_OFF + i, "onBypassOff", i)
        insert_map.append((i, []))

    # the selected channel's "all inserts off" switch (the component's alias)
    output("insall")
    receive("insall_in", cc(CC_MISC, MISC_INSERTS_ALL))
    global_map += ['<Value control="insall" param="insall"/>', '<Value control="insall_in" param="insall"/>']

    # the focused plug-in
    for n in range(KNOBS):
        text("p_title[%d]" % n, "ptitle%d" % n, global_map)
        text("p_text[%d]" % n, "pvalue%d" % n, global_map)
        output("p_val[%d]" % n)
        global_map.append('<Value control="p_val[%d]" param="pvalue%d"/>' % (n, n))
        # bound by the generic mapping, declared like FaderPort's mappable controls
        outputs.append("p%d" % n)
        controls.append('<Control name="p%d" type="fader" options="transmit receive public pageable"/>' % n)
        action("aim_knob[%d]" % n, ACT_OUT, OUT_KNOB + n, "onKnob", n)
    for field in ("device", "folder", "class"):
        text("fx_%s" % field, "fx%s" % field, global_map)
    # the plug-in in focus by name, as the Motion and ATOM controllers read it
    output("fx_editor", "textdisplay")
    global_map.append('<using device="Editor">\n\t<String control="fx_editor" param="focusDeviceName"/>\n</using>')
    output("fx_bypass")
    receive("fx_in_bypass", cc(CC_MISC, MISC_BYPASS))
    global_map += ['<Value control="fx_bypass" param="fxbypass"/>', '<Value control="fx_in_bypass" param="fxbypass"/>']

    # values in, diagnostics out, re-connect on request
    for c in range(CARRIERS):
        receive("carrier%d" % c, '<MidiMessage status="#E0" channel="%d"/>' % c, "fader")
        receive("touch%d" % c, cc(ACT_TOUCH, c))        # automation touch on the carrier's target
        global_map += ['<Value control="carrier%d" param="target%d"/>' % (c, c),
                       '<Touch control="touch%d" param="target%d"/>' % (c, c)]
    text("dbg", "dbg", global_map)
    action("refresh", ACT_OPEN, ACT_REFRESH, "onRefresh")

    for i in range(MARKERS):
        receive("marker[%d]" % i, cc(ACT_MARKER, i), "trigger")
        global_map.append('<Command control="marker[%d]" command.category="Marker" command.name="Recall Marker %d"/>'
                          % (i, i + 1))

    for i, (name, command) in enumerate((("marker_next", "Goto Next Marker"), ("marker_prev", "Goto Previous Marker"))):
        receive(name, cc(ACT_MARKER, MARKERS + i), "trigger")
        global_map.append('<Command control="%s" command.category="Marker" command.name="%s"/>' % (name, command))
    for name, number, command in (("bar_back", BAR_BACK, "Rewind Bar"), ("bar_fwd", BAR_FWD, "Forward Bar")):
        receive(name, cc(ACT_MARKER, number), "trigger")
        global_map.append('<Command control="%s" command.category="Transport" command.name="%s"/>' % (name, command))

    for i, name in enumerate(TRANSPORT):
        output("t_%s" % name)
        receive("t_in_%s" % name, cc(ACT_TRANSPORT, i), "trigger")
        transport_map.append('<Value control="t_%s" param="%s"/>' % (name, name))
        if name in ("rewind", "fastForward"):
            transport_map.append('<Touch control="t_in_%s" param="%s"/>' % (name, name))
        elif name == "returnToZero":
            transport_map.append('<Push control="t_in_%s" param="%s"/>' % (name, name))
        else:
            transport_map.append('<Toggle control="t_in_%s" param="%s"/>' % (name, name))

    assert len(meters) == REDUCTION_AT
    lines = lambda rows, tabs: "".join("\t" * tabs + r + "\n" for r in rows)

    def strips(entries, hook, tabs):
        pad = "\t" * tabs
        return "".join('%s<Strip onConnect="%s">\n%s%s</Strip>\n' % (pad, hook % i, lines(rows, tabs + 1), pad)
                       for i, rows in entries)

    def bank(name, size, body):
        return '\t\t\t<PlacementBank target="RemoteAllBank" pagesize="%d" name="%s">\n%s\t\t\t</PlacementBank>\n' % (
            size, name, body)

    banks = bank("AllBank", CHANNELS, strips(all_map, "onConnectChannel(%d)", 4))
    banks += bank("OutBank", OUTPUTS, strips(out_map, "onConnectOutput(%d)", 4))
    banks += "".join(bank("Bank_%s" % prefix, size, strips(entries, "onConnectTyped(%d)", 4))
                     for prefix, size, entries in typed_maps)

    surface = '''<?xml version="1.0" encoding="UTF-8"?>
<!-- Generated by make_device.py; do not edit. -->
<ControlSurface>
	<Controls>
%s	</Controls>
	<Mappings>
		<GenericMapping>
			<Bank onConnect="onConnectPlugMapping">
%s			</Bank>
		</GenericMapping>
		<Global>
%s		</Global>
		<DeviceMapping device="MixerConsole" name="MixerMapping">
%s			<ScrollBank target="FollowBank" pagesize="1" name="FocusBankElement">
				<Strip onConnect="onConnectFocusChannel">
%s					<Bank target="Inserts" name="InsertsBankElement">
%s					</Bank>
				</Strip>
			</ScrollBank>
		</DeviceMapping>
		<DeviceMapping device="TransportPanel">
%s		</DeviceMapping>
	</Mappings>
</ControlSurface>
''' % (lines(controls, 2),
       lines(['<Strip name="p%d" onConnect="onConnectKnob(%d)"/>' % (n, n) for n in range(KNOBS)], 4),
       lines(global_map, 3), banks, lines(focus_map, 5), strips(insert_map, "onConnectInsert(%d)", 6),
       lines(transport_map, 3))

    device = '''<?xml version="1.0" encoding="UTF-8"?>
<DeviceDefinition vendor="PreSonus" name="CS18AI" classID="%s" category="Surface"
                  nativeCode="JSControlSurfaceDevice"
                  classFile="CS18AIDevice.js" classFile.functionName="createCS18AIDeviceInstance"
                  surfaceFile="CS18AI.surface.xml" surfacePlacementSize="16"
                  scriptFile="CS18AIComponent.js" scriptFile.functionName="createCS18AIComponentInstance"
                  globalMappingPageCount="1" autoMappingSupported="1"
                  hostDataFile="PreSonus CS18AI.surfacedata"/>
''' % CLASS_ID

    device_js = '''// Generated by make_device.py; do not edit.
include_file("resource://com.presonus.musicdevices/sdk/midiprotocol.js");
include_file("resource://com.presonus.musicdevices/sdk/controlsurfacedevice.js");

const kOutputs = %s;
const kHeader = %s;
const kResendStatus = %d, kResendNumber = %d;
const kMeters = %s;
const kMeterHeader = %s, kMeterBlock = %d, kMeterPeriod = 30;     // ms
const kReductionAt = %d;                                          // first gain reduction slot

// every transmitting control reports "<name>=<value>" as SysEx
class CS18AIOutput extends PreSonus.ControlHandler {
    constructor(name) {
        super();
        this.name = name;
    }
    sendValue(value, flags) {
        this.device.report(this.name, value);
    }
}

// levels change far too often for one message each: collected, sent in blocks from onIdle
class CS18AIMeter extends PreSonus.ControlHandler {
    constructor(name, slot) {
        super();
        this.name = name;
        this.slot = slot;
    }
    sendValue(value, flags) {
        this.device.level(this.slot, value);
    }
}

// "reduction" is the gain left (1 = untouched); a strip without dynamics reports it as disabled
class CS18AIReduction extends PreSonus.ControlHandler {
    constructor(name, slot) {
        super();
        this.name = name;
        this.slot = slot;
    }
    sendValue(value, flags) {
        let disabled = (flags & PreSonus.ControlValue.kDisabled) != 0;
        this.device.level(this.slot, disabled ? 0 : 1 - value);
    }
}

class CS18AIDevice extends PreSonus.ControlSurfaceDevice {
    onInit(hostDevice) {
        super.onInit(hostDevice);
        for (let i = 0; i < kOutputs.length; i++)
            this.addHandler(new CS18AIOutput(kOutputs[i]));
        this.levels = [];
        this.dirty = [];
        this.lastMeters = 0;
        for (let i = 0; i < kMeters.length; i++) {
            this.levels[i] = 0;
            let Handler = i < kReductionAt ? CS18AIMeter : CS18AIReduction;
            this.addHandler(new Handler(kMeters[i], i));
        }
    }
    report(name, value) {
        if (!this.midiOutConnected)
            return;
        let text = name + "=" + String(value);
        let buffer = this.sysexSendBuffer;
        buffer.begin(kHeader);
        let count = Math.min(text.length, 160);
        for (let i = 0; i < count; i++) {
            let c = text.charCodeAt(i);
            buffer.push((c >> 14) & 0x7F);
            buffer.push((c >> 7) & 0x7F);
            buffer.push(c & 0x7F);
        }
        buffer.end();
        this.sendSysex(buffer);
    }
    level(slot, value) {
        let q = Math.max(0, Math.min(16383, Math.round(Number(value) * 16383))) || 0;
        if (q != this.levels[slot]) {
            this.levels[slot] = q;
            this.dirty[Math.floor(slot / kMeterBlock)] = true;
        }
    }
    onIdle(time) {
        if (!this.midiOutConnected || !this.levels || time - this.lastMeters < kMeterPeriod)
            return;
        this.lastMeters = time;
        for (let b = 0; b * kMeterBlock < this.levels.length; b++) {
            if (!this.dirty[b])
                continue;
            this.dirty[b] = false;
            let buffer = this.sysexSendBuffer;
            buffer.begin(kMeterHeader);
            buffer.push(b);
            for (let i = b * kMeterBlock; i < (b + 1) * kMeterBlock; i++) {
                let q = i < this.levels.length ? this.levels[i] : 0;
                buffer.push(q >> 7);
                buffer.push(q & 0x7F);
            }
            buffer.end();
            this.sendSysex(buffer);
        }
    }
    // the bridge only hears changes: it asks for everything when it starts
    onMidiEvent(status, data1, data2) {
        if (status == kResendStatus && data1 == kResendNumber) {
            this.hostDevice.invalidateAll();
            for (let b = 0; b * kMeterBlock < this.levels.length; b++)
                this.dirty[b] = true;
            return true;
        }
        return super.onMidiEvent(status, data1, data2);
    }
    onMidiOutConnected(state) {
        super.onMidiOutConnected(state);
        if (state)
            this.hostDevice.invalidateAll();
    }
}

function createCS18AIDeviceInstance() {
    return new CS18AIDevice();
}
''' % (json.dumps(outputs), json.dumps(SYSEX_HEADER), 0xB0 | RESEND_CHANNEL, RESEND_CC,
       json.dumps(meters + reductions), json.dumps(METER_HEADER), METER_BLOCK, REDUCTION_AT)

    component_js = '''// Generated by make_device.py; do not edit.
include_file("resource://com.presonus.musicdevices/sdk/controlsurfacecomponent.js");

const kKnobs = %d, kInserts = %d;
const kActions = %s;      // [parameter, method, index]
const kCarriers = %d, kSendCarriers = %d;

class CS18AIComponent extends PreSonus.ControlSurfaceComponent {
    // Script errors are reported through the "dbg" control instead of stopping the set-up.
    attempt(what, fn) {
        try {
            fn();
        }
        catch (e) {
            if (this.dbg)
                this.dbg.string = what + ": " + String(e);
        }
    }
    onInit(hostComponent) {
        super.onInit(hostComponent);
        let paramList = hostComponent.paramList;
        this.dbg = paramList.addString("dbg");
        this.connects = { channel: 0, output: 0, focus: 0, insert: 0, knob: 0 };
        this.applied = "";
        this.targets = [];
        for (let c = 0; c < kCarriers; c++)
            this.targets[c] = paramList.addAlias("target" + c);
        this.actions = {};
        for (let i = 0; i < kActions.length; i++) {
            paramList.addFloat(0, 1, kActions[i][0]);      // a switch would round the value away
            this.actions[kActions[i][0]] = kActions[i];
        }
        this.titles = [];
        this.values = [];
        for (let n = 0; n < kKnobs; n++) {
            this.titles[n] = paramList.addAlias("ptitle" + n);
            this.values[n] = paramList.addAlias("pvalue" + n);
        }
        this.insNames = [];
        this.insBypass = [];
        for (let i = 0; i < kInserts; i++) {
            this.insNames[i] = paramList.addAlias("iname" + i);
            this.insBypass[i] = paramList.addAlias("ibypass" + i);
        }
        let fx = {};
        for (let name of ["device", "folder", "class", "bypass"])
            fx[name] = paramList.addAlias("fx" + name);
        let root = hostComponent.model.root;
        this.attempt("mixer", () => {
            let mixer = root.find("MixerMapping");
            this.allBank = mixer.find("AllBank");
            this.outBank = mixer.find("OutBank");
            this.focus = mixer.find("FocusBankElement").getElement(0);
            this.inserts = this.focus.find("InsertsBankElement");
            this.outBank.selectBank(PreSonus.MixerConsoleBankID.kAudioOutput);
            mixer.find("Bank_b").selectBank(PreSonus.MixerConsoleBankID.kAudioBus);
            mixer.find("Bank_f").selectBank(PreSonus.MixerConsoleBankID.kAudioFX);
            mixer.find("Bank_v").selectBank(PreSonus.MixerConsoleBankID.kAudioVCA);
        });
        this.fx = fx;
        this.insAll = paramList.addAlias("insall");
        this.attempt("plug-in", () => this.generic = root.getGenericMapping().getElement(0));
        this.connectAll();
    }
    connectKnob(n) {
        let element = this.generic ? this.generic.find("p" + n) : null;
        if (!element || !this.titles || !this.titles[n])
            return;
        element.connectAliasParam(this.titles[n], PreSonus.ParamID.kTitle);
        element.connectAliasParam(this.values[n], PreSonus.ParamID.kValue);
    }
    connectInsert(i) {
        let element = this.inserts ? this.inserts.getElement(i) : null;
        if (!element || !this.insNames || !this.insNames[i])
            return;
        element.connectAliasParam(this.insNames[i], PreSonus.ParamID.kInsertName);
        element.connectAliasParam(this.insBypass[i], "@owner/bypass");
    }
    connectFocus() {
        if (this.focus && this.insAll)
            this.focus.connectAliasParam(this.insAll, PreSonus.ParamID.kInsertBypass);
        if (!this.generic || !this.fx)
            return;
        this.generic.connectAliasParam(this.fx.device, PreSonus.ParamID.kFocusDeviceFullName);
        this.generic.connectAliasParam(this.fx.folder, PreSonus.ParamID.kFocusDeviceFolder);
        this.generic.connectAliasParam(this.fx.class, PreSonus.ParamID.kFocusDeviceClassName);
        this.generic.connectAliasParam(this.fx.bypass, PreSonus.ParamID.kFocusBypass);
    }
    setBypass(index, value) {
        let insert = this.inserts.getElement(index);
        insert.setParamValue("@owner/bypass", value);
        insert.setParamValue("bypass", value);
        this.connectInsert(index);
    }
    onBypassOn(index) {
        this.setBypass(index, 1);
    }
    onBypassOff(index) {
        this.setBypass(index, 0);
    }
    connectAll() {
        this.attempt("focus", () => this.connectFocus());
        for (let i = 0; i < kInserts; i++)
            this.attempt("insert " + i, () => this.connectInsert(i));
        for (let n = 0; n < kKnobs; n++)
            this.attempt("knob " + n, () => this.connectKnob(n));
    }
    onConnectChannel(index) {
        if (this.connects)
            this.connects.channel++;
    }
    onConnectOutput(index) {
        if (this.connects)
            this.connects.output++;
    }
    onConnectTyped(index) {
    }
    onConnectFocusChannel() {
        if (this.connects)
            this.connects.focus++;
        this.connectAll();
    }
    onConnectInsert(index) {
        if (this.connects)
            this.connects.insert++;
        this.attempt("insert " + index, () => this.connectInsert(index));
    }
    onConnectPlugMapping() {
    }
    onConnectKnob(n) {
        if (this.connects)
            this.connects.knob++;
        this.attempt("knob " + n, () => this.connectKnob(n));
    }
    // ---- from the bridge: pitch bend sets the carrier, an action says what it is for
    paramChanged(param) {
        if (param === this.dbg)
            return;
        let action = this.actions ? this.actions[param.name] : null;
        let code = action ? Math.round(param.value * 127) : 0;
        if (code > 0)
            this.attempt(action[1] + " " + action[2], () => this[action[1]](action[2], (code - 1) %% 64));
    }
    aim(carrier, what, element, param) {
        if (!element || !element.isConnected() || !this.targets[carrier])
            return;
        element.connectAliasParam(this.targets[carrier], param);
        this.applied = what;
    }
    onVolume(index, carrier) {
        this.aim(carrier, "volume " + index, this.allBank.getElement(index), PreSonus.ParamID.kVolumeFader);
    }
    onPan(index, carrier) {
        this.aim(carrier, "pan " + index, this.allBank.getElement(index), PreSonus.ParamID.kPan);
    }
    onOutputVolume(index, carrier) {
        this.aim(carrier, "output " + index, this.outBank.getElement(index), PreSonus.ParamID.kVolumeFader);
    }
    onSend(index, code) {
        let carrier = kCarriers - kSendCarriers + (code & 3), slot = (code >> 2) & 7, mute = code >> 5;
        let channel = this.allBank.getElement(index);
        let sends = channel ? channel.find("SendsBankElement") : null;
        this.aim(carrier, "send " + index + "." + slot, sends ? sends.getElement(slot) : null,
                 mute ? PreSonus.ParamID.kSendMute : PreSonus.ParamID.kSendLevelSlider);
    }
    onKnob(n, carrier) {
        this.aim(carrier, "knob " + n, this.generic.find("p" + n), PreSonus.ParamID.kValue);
    }
    onOpenInsert(index) {
        this.attempt("open " + index, () => {
            let insert = this.inserts.getElement(index);
            PreSonus.HostUtils.openEditorAndFocus(this, insert);
            this.dbg.string = "open " + index + " connected=" + insert.isConnected();
        });
    }
    onRefresh() {
        this.connectAll();
        this.attempt("refresh", () => {
            let insert = this.inserts.getElement(0);
            this.dbg.string = "connects " + JSON.stringify(this.connects) + " | focus=" + this.focus.isConnected()
                + " insert0=" + insert.isConnected() + " name=" + String(insert.getParamValue(PreSonus.ParamID.kInsertName))
                + " | " + this.applied + " | hint=" + String(this.generic.remapHint)
                + " p0=" + !!this.generic.find("p0")
                + " | bypass owner=" + String(insert.getParamValue("@owner/bypass")) + " own="
                + String(insert.getParamValue("bypass")) + " focus="
                + String(this.generic.getParamValue(PreSonus.ParamID.kFocusBypass)) + " | " + (new Date()).getTime();
        });
    }
}

function createCS18AIComponentInstance() {
    return new CS18AIComponent();
}
''' % (KNOBS, INSERTS, json.dumps(actions), CARRIERS, SEND_CARRIERS)

    return {"CS18AI.device": device, "CS18AI.surface.xml": surface,
            "CS18AIDevice.js": device_js, "CS18AIComponent.js": component_js}


def main():
    os.makedirs(OUT, exist_ok=True)
    for name, content in build().items():
        with open(os.path.join(OUT, name), "w", encoding="utf-8") as f:
            f.write(content)
        print("%-20s %7d bytes" % (name, len(content)))


if __name__ == "__main__":
    main()
