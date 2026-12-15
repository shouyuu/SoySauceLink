// Runs the generated component against stubs that keep Studio Pro's parameter types:
// addParam makes a switch (a value from a CC becomes 0 or 1), addFloat keeps it.
"use strict";
const fs = require("fs");
const path = require("path");

const calls = [];
const param = (name, type) => ({
    name, v: 0, string: "",
    get value() { return this.v; },
    set value(x) { this.v = type === "switch" ? (x > 0.5 ? 1 : 0) : x; },
});
const params = {};
const make = type => name => params[name] = param(name, type);
const paramList = { addString: make("string"), addAlias: make("alias"), addParam: make("switch"),
                    addFloat: (min, max, name) => make("float")(name) };
const element = what => ({
    isConnected: () => true,
    getParamValue: () => "x",
    setParamValue() {},
    connectAliasParam(alias, name) { if (alias.name.startsWith("target")) calls.push(what + " " + name + " -> " + alias.name); },
    find: n => element(n),
    getElement: i => element(what + "[" + i + "]"),
    selectBank() {},
});
const PreSonus = { ControlSurfaceComponent: class { onInit() {} }, ParamID: { kVolumeFader: "volumeFader", kPan: "pan", kValue: "value" },
                   MixerConsoleBankID: {}, PropertyID: {}, HostUtils: { openEditorAndFocus: (c, e) => calls.push("open") } };
const source = fs.readFileSync(path.join(__dirname, "surface", "CS18AIComponent.js"), "utf8").replace(/^include_file.*$/gm, "");
const component = new Function("PreSonus", source + "; return createCS18AIComponentInstance;")(PreSonus)();
component.onInit({ paramList, model: { root: { find: n => ({ find: m => element(m) }), getGenericMapping: () => element("generic") } } });

// what the bridge sends: CC value = carrier + 1, plus 64 every other time
function cc(method, index, value) {
    const action = Object.values(component.actions).find(a => a[1] === method && a[2] === index);
    params[action[0]].value = value / 127;
    component.paramChanged(params[action[0]]);
}
let failed = 0;
const check = (ok, what) => { console.log((ok ? "ok   " : "FAIL: ") + what); failed += ok ? 0 : 1; };
for (const carrier of [0, 1, 7, 15]) {
    for (const value of [carrier + 1, carrier + 65]) {
        calls.length = 0;
        cc("onVolume", 3, value);
        check(calls.length === 1 && calls[0].endsWith("volumeFader -> target" + carrier),
              "volume of strip 4 aimed with carrier " + carrier + " (CC " + value + ")");
    }
}
calls.length = 0;
cc("onPan", 5, 3);
cc("onOpenInsert", 1, 65);
check(calls.join("; ").includes("pan -> target2") && calls.includes("open"), "pan and opening an insert");
process.exit(failed ? 1 : 0);
