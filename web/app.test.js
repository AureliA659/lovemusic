"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

function createSequencer() {
  const starts = [];
  const nodes = [];
  const audio = {
    currentTime: 0,
    destination: {},
    resume: async () => {},
    createBuffer: (_, length) => ({ duration: length / 44100, copyToChannel() {} }),
    createGain: () => ({ gain: { value: 1 }, connect() {}, disconnect() {} }),
    createDynamicsCompressor: () => ({
      threshold: {}, ratio: {}, connect() {}, disconnect() {},
    }),
    createBufferSource: () => {
      const source = {
        playbackRate: { value: 1 },
        connect() {},
        disconnect() {},
        start(time) { starts.push({ time, rate: this.playbackRate.value }); },
        stop() { this.stopped = true; },
      };
      nodes.push(source);
      return source;
    },
  };
  const element = () => ({
    textContent: "",
    disabled: false,
    classList: { toggle() {}, remove() {} },
    querySelectorAll: () => [],
  });
  const elements = new Map();
  const document = {
    getElementById(id) {
      if (!elements.has(id)) elements.set(id, element());
      return elements.get(id);
    },
    querySelector: element,
  };
  const sandbox = vm.createContext({
    document,
    window: { AudioContext: function AudioContext() { return audio; }, setInterval: () => 1 },
    clearInterval() {},
    Float32Array,
    Set,
    Map,
  });
  const source = fs.readFileSync(path.join(__dirname, "app.js"), "utf8").replace(/\binit\(\);\s*$/, "");
  vm.runInContext(source, sandbox);
  const run = (code) => vm.runInContext(code, sandbox);
  run(`
    setReady("Sons prêts", true);
    bars = 1;
    pattern = makePattern(bars);
    for (let i = 0; i < PADS.length; i++) {
      padSamples[i] = { data: new Float32Array(4410), source: "test" };
    }
  `);
  return { audio, starts, nodes, run, elements };
}

test("la boucle répète les notes et applique les changements aux prochains passages", async () => {
  const { audio, starts, run } = createSequencer();
  run("pattern[0][0][0] = true; bpm = 240");
  await run("startLive()");
  assert.equal(starts.length, 1);
  assert.equal(starts[0].rate, 1);

  run("padPitch[0] = 12; pattern[0][1][1] = true");
  audio.currentTime = 0.06;
  run("tickLive()");
  assert.equal(starts.length, 2);

  for (let time = 0.12; time < 1.1; time += 0.03) {
    audio.currentTime = time;
    run("tickLive()");
  }
  assert.equal(starts.length, 4);
  assert.equal(starts[2].rate, 2);
  assert.equal(starts[3].rate, 1);
  assert.ok(Math.abs(starts[2].time - starts[0].time - 1) < 0.001);
});

test("la pause annule les sons programmés et la reprise continue au pas suivant", async () => {
  const { audio, starts, nodes, run, elements } = createSequencer();
  run("pattern[0][0][0] = true; pattern[0][0][1] = true");
  await run("startLive()");
  audio.currentTime = 0.05;
  run("tickLive(); pauseLive()");
  assert.ok(nodes.every((node) => node.stopped));
  assert.equal(elements.get("live-position").textContent, "Boucle en pause");

  await run("startLive()");
  assert.equal(starts.length, 2);
  assert.equal(run("liveNextPosition.step"), 2);
  run("pauseLive(true)");
  assert.equal(elements.get("live-position").textContent, "Boucle à l’arrêt");
});

test("la timeline assemble les patterns répétés dans l'ordre choisi", () => {
  const { run } = createSequencer();
  const result = run(`
    bpm = 120;
    const intro = {
      id: "intro",
      name: "Intro",
      bars: 1,
      pattern: makePattern(1),
    };
    const drop = {
      id: "drop",
      name: "Drop",
      bars: 2,
      pattern: makePattern(2),
    };
    intro.pattern[0][0][0] = true;
    drop.pattern[0][1][4] = true;
    patterns = [intro, drop];
    arrangement = ["intro", "drop", "intro"];
    buildSequenceEvents(PADS.map(() => new Float32Array(10)), true);
  `);

  assert.equal(result.events.length, 3);
  assert.equal(result.events[0].start, 0);
  assert.ok(Math.abs(result.events[1].start - 2.5) < 0.001);
  assert.ok(Math.abs(result.events[2].start - 6) < 0.001);
  assert.ok(result.duration >= 8);
  assert.equal(run("liveResumePosition"), null);
});

test("la timeline globale expose les mesures et convertit le temps visible", () => {
  const { run } = createSequencer();
  const result = run(`
    bpm = 120;
    patterns = [
      { id: "a", name: "A", bars: 2, pattern: makePattern(2) },
      { id: "b", name: "B", bars: 1, pattern: makePattern(1) },
    ];
    arrangement = ["a", "b", "a"];
    timelineZoom = 2;
    timelineDuration = arrangementTotalBars() * 16 * 60 / bpm / 4;
    timelineViewStart = 2;
    const clips = arrangementClips();
    ({
      bars: arrangementTotalBars(),
      starts: clips.map((clip) => clip.startBar),
      center: timelineXToTime(100, 200),
    });
  `);

  assert.equal(result.bars, 5);
  assert.deepEqual(Array.from(result.starts), [0, 2, 3]);
  assert.ok(Math.abs(result.center - 4.5) < 0.001);
});

test("les raccourcis suivent la disposition AZERTY ou QWERTY", () => {
  const { run } = createSequencer();
  const result = run(`
    keyboardLayout = "azerty";
    const azerty = PADS.map(padShortcut).join("");
    keyboardLayout = "qwerty";
    const qwerty = PADS.map(padShortcut).join("");
    ({ azerty, qwerty });
  `);

  assert.equal(result.azerty, "AZERTQSDF");
  assert.equal(result.qwerty, "AWERTSDFG");
});
