// The device script's meter packing and re-send request, against stubs.
"use strict";
const fs = require("fs");
const path = require("path");

const sent = [];
const buffer = { data: [], begin(h) { this.data = [0xF0].concat(h); }, push(b) { this.data.push(b); }, end() { this.data.push(0xF7); } };
const PreSonus = {
    ControlHandler: class {},
    ControlValue: { kDisabled: 1 },
    ControlSurfaceDevice: class {
        onInit(h) { this.hostDevice = h; this.sysexSendBuffer = buffer; this.midiOutConnected = true; }
        addHandler(h) { h.device = this; handlers[h.name] = h; }
        sendSysex(b) { sent.push(b.data.slice()); }
        onMidiEvent() { return false; }
    },
};
const handlers = {};
const source = fs.readFileSync(path.join(__dirname, "surface", "CS18AIDevice.js"), "utf8").replace(/^include_file.*$/gm, "");
const device = new Function("PreSonus", source + "; return createCS18AIDeviceInstance;")(PreSonus)();
let asked = 0;
device.onInit({ invalidateAll: () => asked++ });

let failed = 0;
const check = (ok, what) => { console.log((ok ? "ok   " : "FAIL: ") + what); failed += ok ? 0 : 1; };
handlers["a_ml[3]"].sendValue(0.5);
handlers["o_mr[1]"].sendValue(1.0);
device.onIdle(1000);
const block = b => sent.find(m => m[4] === b);
const level = (m, i) => (m[5 + 2 * i] << 7) | m[6 + 2 * i];
check(sent.length === 2 && block(0) && level(block(0), 6) === 8192, "strip 4 left is level 6 of block 0");
const slot = (128 + 1) * 2 + 1;
check(block(Math.floor(slot / 64)) && level(block(Math.floor(slot / 64)), slot % 64) === 16383, "output 2 right is slot " + slot);
sent.length = 0;
device.onIdle(1100);
check(sent.length === 0, "nothing sent while nothing changes");
handlers["a_ml[3]"].sendValue(0.25);
device.onIdle(1110);
check(sent.length === 0, "not more often than every 30 ms");
device.onIdle(1140);
check(sent.length === 1, "and then the changed block");
sent.length = 0;
handlers["a_red[2]"].sendValue(0, 1);                   // no dynamics on this channel
handlers["a_red[3]"].sendValue(0.9, 0);
device.onIdle(1200);
const red = 2 * (128 + 16), blockOf = block(Math.floor((red + 3) / 64));
check(blockOf && level(blockOf, (red + 3) % 64) === 1638 && level(blockOf, (red + 2) % 64) === 0,
      "gain reduction is what is taken off; a disabled strip has none");
check(device.onMidiEvent(0xB8, 90, 127) === true && asked === 1, "the bridge can ask for everything again");
process.exit(failed ? 1 : 0);
