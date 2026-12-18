"use strict";

const SAMPLE_RATE = 44100;
const MAX_SAMPLE_SECONDS = 5;
const MAX_SAMPLE_FRAMES = SAMPLE_RATE * MAX_SAMPLE_SECONDS;
const MAX_UPLOAD_BYTES = 5 * 1024 * 1024;
const MAX_BARS = 32;
const MIN_BPM = 40;
const MAX_BPM = 240;
const STEPS_PER_BAR = 16;
const STATE_KEY = "lovemusic.web-sequencer.v1";
const DATABASE_NAME = "lovemusic-web-sequencer";
const DATABASE_VERSION = 1;
const SAMPLE_STORE = "pad-samples";

const PADS = [
  { key: "A", name: "Kick", file: "01_Kick.wav" },
  { key: "Z", name: "Snare", file: "02_Snare.wav" },
  { key: "E", name: "Hat fermé", file: "03_Hat_Ferme.wav" },
  { key: "R", name: "Hat ouvert", file: "04_Hat_Ouvert.wav" },
  { key: "T", name: "Clap", file: "05_Clap.wav" },
  { key: "Q", name: "Basse C1", file: "06_Bass_C1.wav" },
  { key: "S", name: "Basse C2", file: "07_Bass_C2.wav" },
  { key: "D", name: "Lead C4", file: "08_Lead_C4.wav" },
  { key: "F", name: "Riser", file: "09_Riser.wav" },
];

const elements = {
  readyStatus: document.getElementById("ready-status"),
  statusDot: document.querySelector(".status-dot"),
  appStatus: document.getElementById("app-status"),
  tempo: document.getElementById("tempo"),
  tempoValue: document.getElementById("tempo-value"),
  measureCount: document.getElementById("measure-count"),
  currentMeasure: document.getElementById("current-measure"),
  livePlay: document.getElementById("live-play"),
  liveStop: document.getElementById("live-stop"),
  livePosition: document.getElementById("live-position"),
  padSelect: document.getElementById("pad-select"),
  sampleSource: document.getElementById("sample-source"),
  padGain: document.getElementById("pad-gain"),
  padGainValue: document.getElementById("pad-gain-value"),
  padPitch: document.getElementById("pad-pitch"),
  padPitchValue: document.getElementById("pad-pitch-value"),
  importSample: document.getElementById("import-sample"),
  sampleFile: document.getElementById("sample-file"),
  recordSample: document.getElementById("record-sample"),
  stopRecording: document.getElementById("stop-recording"),
  stepGrid: document.getElementById("step-grid"),
  createTrack: document.getElementById("create-track"),
  stopPlayback: document.getElementById("stop-playback"),
  downloadWav: document.getElementById("download-wav"),
  renderInfo: document.getElementById("render-info"),
};

const padSamples = new Array(PADS.length).fill(null);
const sampleBytes = new Map();
const padGains = new Array(PADS.length).fill(1);
const padPitch = new Array(PADS.length).fill(0);

let bpm = 120;
let bars = 4;
let currentBar = 0;
let currentStep = 0;
let pattern = makePattern(bars);
let audioContext = null;
let playbackNode = null;
let recording = null;
let recordingStream = null;
let recordingTimer = null;
let recordingPad = null;
let recordingCancelled = false;
let isRendering = false;
let wavUrl = null;
let databasePromise = null;
let livePlaying = false;
let liveStarting = false;
let liveGeneration = 0;
let liveTimer = null;
let liveNextTime = 0;
let liveNextPosition = null;
let liveResumePosition = null;
let livePlayhead = null;
let liveEvents = [];
let liveCompressor = null;
const liveSources = new Set();
const liveBuffers = new Array(PADS.length).fill(null);

function clamp(value, minimum, maximum) {
  return Math.max(minimum, Math.min(maximum, value));
}

function makePattern(measureCount) {
  return Array.from(
    { length: measureCount },
    () => Array.from({ length: PADS.length }, () => Array(STEPS_PER_BAR).fill(false)),
  );
}

function setStatus(message, isError = false) {
  elements.appStatus.textContent = message;
  elements.appStatus.classList.toggle("is-error", isError);
}

function setReady(message, ready = false) {
  elements.readyStatus.textContent = message;
  elements.statusDot.classList.toggle("is-ready", ready);
}

function getAudioContext() {
  const AudioContextClass = window.AudioContext || window.webkitAudioContext;
  if (!AudioContextClass) {
    throw new Error("Ce navigateur ne prend pas en charge l'audio Web.");
  }
  if (!audioContext) {
    audioContext = new AudioContextClass({ sampleRate: SAMPLE_RATE });
  }
  return audioContext;
}

function restoreSettings() {
  try {
    const saved = JSON.parse(localStorage.getItem(STATE_KEY) || "null");
    if (!saved || typeof saved !== "object") return;

    bpm = clamp(Number(saved.bpm) || 120, MIN_BPM, MAX_BPM);
    bars = clamp(Math.round(Number(saved.bars) || 4), 1, MAX_BARS);
    currentBar = clamp(Math.round(Number(saved.currentBar) || 0), 0, bars - 1);
    currentStep = clamp(Math.round(Number(saved.currentStep) || 0), 0, STEPS_PER_BAR - 1);
    if (Array.isArray(saved.gains)) {
      saved.gains.slice(0, PADS.length).forEach((value, index) => {
        padGains[index] = clamp(Number(value) || 0, 0, 2);
      });
    }
    if (Array.isArray(saved.pitch)) {
      saved.pitch.slice(0, PADS.length).forEach((value, index) => {
        padPitch[index] = clamp(Number(value) || 0, -12, 12);
      });
    }
    pattern = makePattern(bars);
    if (Array.isArray(saved.pattern)) {
      for (let bar = 0; bar < Math.min(bars, saved.pattern.length); bar += 1) {
        for (let pad = 0; pad < PADS.length; pad += 1) {
          for (let step = 0; step < STEPS_PER_BAR; step += 1) {
            pattern[bar][pad][step] = Boolean(saved.pattern[bar]?.[pad]?.[step]);
          }
        }
      }
    }
  } catch (error) {
    setStatus(`Réglages locaux ignorés : ${error.message}`, true);
  }
}

function saveSettings() {
  try {
    localStorage.setItem(
      STATE_KEY,
      JSON.stringify({ bpm, bars, currentBar, currentStep, gains: padGains, pitch: padPitch, pattern }),
    );
  } catch (error) {
    setStatus(`Impossible de sauvegarder les réglages locaux : ${error.message}`, true);
  }
}

function renderPadOptions() {
  elements.padSelect.replaceChildren();
  PADS.forEach((pad, index) => {
    const option = document.createElement("option");
    option.value = String(index);
    option.textContent = `${pad.name} [${pad.key}]`;
    elements.padSelect.append(option);
  });
}

function selectedPadIndex() {
  return clamp(Number(elements.padSelect.value) || 0, 0, PADS.length - 1);
}

function updatePadControls() {
  const index = selectedPadIndex();
  elements.padGain.value = String(padGains[index]);
  elements.padGainValue.value = `${Math.round(padGains[index] * 100)} %`;
  elements.padPitch.value = String(padPitch[index]);
  elements.padPitchValue.value = padPitch[index] === 0
    ? "0 demi-ton"
    : `${padPitch[index] > 0 ? "+" : ""}${padPitch[index]} demi-ton`;
  elements.sampleSource.textContent = `Source : ${padSamples[index]?.source || "son intégré"}`;
  elements.sampleSource.title = elements.sampleSource.textContent;
}

function updateTransport() {
  elements.tempo.value = String(bpm);
  elements.tempoValue.value = String(bpm);
  elements.measureCount.textContent = String(bars);
  elements.currentMeasure.textContent = `Mesure ${currentBar + 1} / ${bars}`;
  document.getElementById("remove-measure").disabled = bars <= 1;
  document.getElementById("add-measure").disabled = bars >= MAX_BARS;
  renderGrid();
}

function renderGrid() {
  const fragment = document.createDocumentFragment();
  const corner = document.createElement("div");
  corner.className = "grid-corner";
  corner.textContent = "PISTE / TOUCHE";
  corner.setAttribute("role", "columnheader");
  fragment.append(corner);

  for (let step = 0; step < STEPS_PER_BAR; step += 1) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = `step-number${step === currentStep ? " is-selected" : ""}${step > 0 && step % 4 === 0 ? " is-beat" : ""}`;
    button.textContent = String(step + 1).padStart(2, "0");
    button.dataset.step = String(step);
    button.setAttribute("role", "columnheader");
    button.setAttribute("aria-label", `Sélectionner le pas ${step + 1}`);
    fragment.append(button);
  }

  PADS.forEach((pad, row) => {
    const label = document.createElement("div");
    label.className = "pad-label";
    label.setAttribute("role", "rowheader");
    label.innerHTML = `<span class="pad-key">${pad.key}</span><strong>${pad.name}</strong>`;
    fragment.append(label);
    for (let step = 0; step < STEPS_PER_BAR; step += 1) {
      const active = pattern[currentBar][row][step];
      const button = document.createElement("button");
      button.type = "button";
      button.className = [
        "step-cell",
        active ? "is-on" : "",
        step === currentStep ? "is-selected" : "",
        step > 0 && step % 4 === 0 ? "is-beat" : "",
      ].filter(Boolean).join(" ");
      button.dataset.row = String(row);
      button.dataset.step = String(step);
      button.setAttribute("role", "gridcell");
      button.setAttribute("aria-label", `${pad.name}, pas ${step + 1}${active ? ", actif" : ", vide"}`);
      button.setAttribute("aria-pressed", String(active));
      fragment.append(button);
    }
  });

  elements.stepGrid.replaceChildren(fragment);
  updatePlayhead();
}

function updatePlayhead() {
  elements.stepGrid.querySelectorAll(".is-playing").forEach((item) => item.classList.remove("is-playing"));
  if (!livePlayhead || livePlayhead.bar !== currentBar) return;
  elements.stepGrid.querySelectorAll(`[data-step="${livePlayhead.step}"]`)
    .forEach((item) => item.classList.add("is-playing"));
}

function toggleStep(row, step) {
  pattern[currentBar][row][step] = !pattern[currentBar][row][step];
  currentStep = step;
  renderGrid();
  setStatus(`${PADS[row].name} ${pattern[currentBar][row][step] ? "ajouté" : "retiré"} — mesure ${currentBar + 1}, pas ${step + 1}.`);
  saveSettings();
}

function moveMeasure(direction) {
  currentBar = (currentBar + direction + bars) % bars;
  updateTransport();
  saveSettings();
}

function changeBarCount(change) {
  const nextBars = clamp(bars + change, 1, MAX_BARS);
  if (nextBars === bars) return;
  if (nextBars > bars) {
    pattern.push(...makePattern(nextBars - bars));
  } else {
    pattern.length = nextBars;
  }
  bars = nextBars;
  currentBar = Math.min(currentBar, bars - 1);
  updateTransport();
  saveSettings();
}

function getDatabase() {
  if (!("indexedDB" in window)) {
    return Promise.reject(new Error("Le stockage local des échantillons n'est pas disponible."));
  }
  if (!databasePromise) {
    databasePromise = new Promise((resolve, reject) => {
      const request = indexedDB.open(DATABASE_NAME, DATABASE_VERSION);
      request.onupgradeneeded = () => {
        if (!request.result.objectStoreNames.contains(SAMPLE_STORE)) {
          request.result.createObjectStore(SAMPLE_STORE, { keyPath: "padIndex" });
        }
      };
      request.onsuccess = () => resolve(request.result);
      request.onerror = () => reject(request.error || new Error("Impossible d'ouvrir le stockage local."));
    });
  }
  return databasePromise;
}

function transactionComplete(transaction) {
  return new Promise((resolve, reject) => {
    transaction.oncomplete = resolve;
    transaction.onerror = () => reject(transaction.error || new Error("Erreur de stockage local."));
    transaction.onabort = () => reject(transaction.error || new Error("Enregistrement local annulé."));
  });
}

async function saveCustomSample(index) {
  const sample = padSamples[index];
  if (!sample?.custom) return;
  const database = await getDatabase();
  const transaction = database.transaction(SAMPLE_STORE, "readwrite");
  transaction.objectStore(SAMPLE_STORE).put({
    padIndex: index,
    source: sample.source,
    data: sample.data.buffer.slice(
      sample.data.byteOffset,
      sample.data.byteOffset + sample.data.byteLength,
    ),
  });
  await transactionComplete(transaction);
}

async function restoreCustomSamples() {
  try {
    const database = await getDatabase();
    const transaction = database.transaction(SAMPLE_STORE, "readonly");
    const request = transaction.objectStore(SAMPLE_STORE).getAll();
    const saved = await new Promise((resolve, reject) => {
      request.onsuccess = () => resolve(request.result);
      request.onerror = () => reject(request.error || new Error("Impossible de lire les sons enregistrés."));
    });
    saved.forEach((record) => {
      if (
        Number.isInteger(record.padIndex)
        && record.padIndex >= 0
        && record.padIndex < PADS.length
        && record.data instanceof ArrayBuffer
      ) {
        const data = new Float32Array(record.data);
        if (data.length > 0 && data.length <= MAX_SAMPLE_FRAMES) {
          padSamples[record.padIndex] = { data, source: record.source || "son personnalisé", custom: true };
        }
      }
    });
  } catch (error) {
    setStatus(`Stockage des sons personnalisés indisponible : ${error.message}`, true);
  }
}

async function preloadSampleBytes() {
  const loaded = await Promise.all(PADS.map(async (pad) => {
    const response = await fetch(`assets/${pad.file}`);
    if (!response.ok) throw new Error(`Impossible de charger ${pad.name}.`);
    sampleBytes.set(pad.file, await response.arrayBuffer());
  }));
  return loaded.length;
}

function audioBufferToMono(buffer) {
  const sourceRate = buffer.sampleRate;
  const sourceFrames = Math.min(buffer.length, Math.ceil(MAX_SAMPLE_SECONDS * sourceRate));
  const outputFrames = Math.min(
    MAX_SAMPLE_FRAMES,
    Math.max(1, Math.floor(sourceFrames * SAMPLE_RATE / sourceRate)),
  );
  const channels = Array.from({ length: buffer.numberOfChannels }, (_, index) => buffer.getChannelData(index));
  const mono = new Float32Array(outputFrames);

  for (let frame = 0; frame < outputFrames; frame += 1) {
    const sourcePosition = frame * sourceRate / SAMPLE_RATE;
    const left = Math.floor(sourcePosition);
    const right = Math.min(left + 1, sourceFrames - 1);
    const fraction = sourcePosition - left;
    let value = 0;
    channels.forEach((channel) => {
      value += channel[left] + (channel[right] - channel[left]) * fraction;
    });
    mono[frame] = value / channels.length;
  }
  return mono;
}

async function ensurePadSample(index, context) {
  if (padSamples[index]) return padSamples[index];
  const bytes = sampleBytes.get(PADS[index].file);
  if (!bytes) throw new Error(`Le son intégré ${PADS[index].name} n'est pas disponible.`);
  const decoded = await context.decodeAudioData(bytes.slice(0));
  if (padSamples[index]) return padSamples[index];
  padSamples[index] = {
    data: audioBufferToMono(decoded),
    source: "son intégré",
    custom: false,
  };
  return padSamples[index];
}

function nextLivePosition(position) {
  const step = (position.step + 1) % STEPS_PER_BAR;
  return { bar: (position.bar + (step === 0 ? 1 : 0)) % bars, step };
}

function liveBuffer(index, context) {
  const sample = padSamples[index];
  if (!sample) return null;
  if (liveBuffers[index]?.sample !== sample) {
    const buffer = context.createBuffer(1, sample.data.length, SAMPLE_RATE);
    buffer.copyToChannel(sample.data, 0);
    liveBuffers[index] = { sample, buffer };
  }
  return liveBuffers[index].buffer;
}

function scheduleLiveStep(position, time, context) {
  pattern[position.bar].forEach((row, index) => {
    if (!row[position.step]) return;
    const buffer = liveBuffer(index, context);
    if (!buffer) return;
    const source = context.createBufferSource();
    const gain = context.createGain();
    const rate = 2 ** (padPitch[index] / 12);
    source.buffer = buffer;
    source.playbackRate.value = rate;
    gain.gain.value = padGains[index];
    source.connect(gain);
    gain.connect(liveCompressor);
    liveSources.add(source);
    source.onended = () => {
      liveSources.delete(source);
      source.disconnect();
      gain.disconnect();
    };
    source.start(time, 0, Math.min(buffer.duration, MAX_SAMPLE_SECONDS * rate));
  });
}

function tickLive() {
  if (!livePlaying) return;
  const context = getAudioContext();
  const now = context.currentTime;
  if (liveNextTime < now - 0.2) liveNextTime = now + 0.02;
  while (liveNextTime < now + 0.06) {
    liveNextPosition.bar %= bars;
    const position = { ...liveNextPosition };
    scheduleLiveStep(position, liveNextTime, context);
    liveEvents.push({ ...position, time: liveNextTime });
    liveNextPosition = nextLivePosition(position);
    liveNextTime += 60 / bpm / 4;
  }
  while (liveEvents.length && liveEvents[0].time <= now) {
    livePlayhead = liveEvents.shift();
    liveResumePosition = nextLivePosition(livePlayhead);
    elements.livePosition.textContent = `Lecture : mesure ${livePlayhead.bar + 1} / ${bars} · pas ${livePlayhead.step + 1}`;
    updatePlayhead();
  }
}

function pauseLive(reset = false) {
  liveGeneration += 1;
  livePlaying = false;
  liveStarting = false;
  clearInterval(liveTimer);
  liveTimer = null;
  liveEvents = [];
  liveSources.forEach((source) => source.stop());
  liveSources.clear();
  if (liveCompressor) {
    liveCompressor.disconnect();
    liveCompressor = null;
  }
  livePlayhead = null;
  if (reset) liveResumePosition = null;
  elements.livePlay.textContent = liveResumePosition ? "▶ Reprendre" : "▶ Lire la boucle";
  elements.livePlay.disabled = isRendering || elements.readyStatus.textContent !== "Sons prêts";
  elements.liveStop.disabled = !liveResumePosition;
  elements.livePosition.textContent = liveResumePosition ? "Boucle en pause" : "Boucle à l’arrêt";
  updatePlayhead();
}

async function startLive() {
  if (livePlaying || liveStarting || isRendering) return;
  const generation = ++liveGeneration;
  liveStarting = true;
  elements.livePlay.disabled = true;
  elements.livePlay.textContent = "Préparation…";
  try {
    stopPlayback();
    const context = getAudioContext();
    await context.resume();
    await Promise.all(PADS.map((_, index) => ensurePadSample(index, context)));
    if (generation !== liveGeneration) return;
    liveCompressor = context.createDynamicsCompressor();
    liveCompressor.threshold.value = -6;
    liveCompressor.ratio.value = 20;
    liveCompressor.connect(context.destination);
    liveNextPosition = liveResumePosition
      ? { bar: liveResumePosition.bar % bars, step: liveResumePosition.step }
      : { bar: currentBar, step: currentStep };
    liveNextTime = context.currentTime + 0.04;
    livePlaying = true;
    liveStarting = false;
    elements.livePlay.disabled = false;
    elements.livePlay.textContent = "⏸ Pause";
    elements.liveStop.disabled = false;
    setStatus("Lecture en boucle — modifie la grille pendant l'écoute.");
    tickLive();
    liveTimer = window.setInterval(() => {
      try {
        tickLive();
      } catch (error) {
        pauseLive();
        setStatus(`Lecture interrompue : ${error.message}`, true);
      }
    }, 25);
  } catch (error) {
    if (generation !== liveGeneration) return;
    pauseLive();
    setStatus(`Lecture impossible : ${error.message}`, true);
  }
}

function transformSample(index) {
  const original = padSamples[index].data;
  const gain = padGains[index];
  const rate = 2 ** (padPitch[index] / 12);
  const outputFrames = padPitch[index] === 0
    ? original.length
    : Math.min(MAX_SAMPLE_FRAMES, Math.max(1, Math.round(original.length / rate)));
  if (gain === 1 && outputFrames === original.length) return original;

  const transformed = new Float32Array(outputFrames);
  for (let frame = 0; frame < outputFrames; frame += 1) {
    const sourcePosition = frame * rate;
    const left = Math.min(Math.floor(sourcePosition), original.length - 1);
    const right = Math.min(left + 1, original.length - 1);
    const fraction = sourcePosition - left;
    transformed[frame] = (original[left] + (original[right] - original[left]) * fraction) * gain;
  }
  return transformed;
}

async function renderSequence() {
  const OfflineContext = window.OfflineAudioContext || window.webkitOfflineAudioContext;
  if (!OfflineContext) throw new Error("Le rendu audio hors ligne n'est pas pris en charge par ce navigateur.");

  const context = getAudioContext();
  await context.resume();
  await Promise.all(PADS.map((_, index) => ensurePadSample(index, context)));
  const processed = PADS.map((_, index) => transformSample(index));
  const stepDuration = 60 / bpm / 4;
  const events = [];
  let duration = bars * STEPS_PER_BAR * stepDuration;

  pattern.forEach((measure, barIndex) => {
    measure.forEach((row, padIndex) => {
      row.forEach((active, step) => {
        if (!active) return;
        const start = (barIndex * STEPS_PER_BAR + step) * stepDuration;
        events.push({ padIndex, start });
        duration = Math.max(duration, start + processed[padIndex].length / SAMPLE_RATE);
      });
    });
  });
  if (events.length === 0) throw new Error("Place au moins un son sur la grille.");

  const frameCount = Math.ceil(duration * SAMPLE_RATE);
  const offline = new OfflineContext(1, frameCount, SAMPLE_RATE);
  const buffers = processed.map((samples) => {
    const buffer = offline.createBuffer(1, samples.length, SAMPLE_RATE);
    buffer.copyToChannel(samples, 0);
    return buffer;
  });
  events.forEach(({ padIndex, start }) => {
    const source = offline.createBufferSource();
    source.buffer = buffers[padIndex];
    source.connect(offline.destination);
    source.start(start);
  });

  const rendered = await offline.startRendering();
  const output = rendered.getChannelData(0);
  let peak = 0;
  for (let index = 0; index < output.length; index += 1) {
    peak = Math.max(peak, Math.abs(output[index]));
  }
  if (peak > 0.95) {
    const gain = 0.95 / peak;
    for (let index = 0; index < output.length; index += 1) output[index] *= gain;
  }
  return rendered;
}

function encodeWav(buffer) {
  const samples = buffer.getChannelData(0);
  const wav = new ArrayBuffer(44 + samples.length * 2);
  const view = new DataView(wav);
  const writeText = (offset, text) => {
    for (let index = 0; index < text.length; index += 1) {
      view.setUint8(offset + index, text.charCodeAt(index));
    }
  };
  writeText(0, "RIFF");
  view.setUint32(4, 36 + samples.length * 2, true);
  writeText(8, "WAVE");
  writeText(12, "fmt ");
  view.setUint32(16, 16, true);
  view.setUint16(20, 1, true);
  view.setUint16(22, 1, true);
  view.setUint32(24, SAMPLE_RATE, true);
  view.setUint32(28, SAMPLE_RATE * 2, true);
  view.setUint16(32, 2, true);
  view.setUint16(34, 16, true);
  writeText(36, "data");
  view.setUint32(40, samples.length * 2, true);
  for (let index = 0; index < samples.length; index += 1) {
    const value = clamp(samples[index], -1, 1);
    view.setInt16(44 + index * 2, value < 0 ? value * 0x8000 : value * 0x7fff, true);
  }
  return new Blob([wav], { type: "audio/wav" });
}

function stopPlayback() {
  if (playbackNode) {
    playbackNode.onended = null;
    try {
      playbackNode.stop();
    } catch (_) {
      // The node may already have ended.
    }
    playbackNode.disconnect();
    playbackNode = null;
  }
  elements.stopPlayback.disabled = true;
}

async function createAndPlay() {
  if (isRendering) return;
  isRendering = true;
  pauseLive();
  elements.createTrack.disabled = true;
  elements.createTrack.textContent = "Rendu en cours…";
  elements.renderInfo.textContent = "Préparation des pistes et rendu hors ligne.";
  setStatus("Création du mix — aucun effet ne tourne en continu.");
  try {
    const rendered = await renderSequence();
    stopPlayback();
    const context = getAudioContext();
    if (context.state === "suspended") await context.resume();
    playbackNode = context.createBufferSource();
    playbackNode.buffer = rendered;
    playbackNode.connect(context.destination);
    playbackNode.onended = () => {
      playbackNode?.disconnect();
      playbackNode = null;
      elements.stopPlayback.disabled = true;
      setStatus("Lecture terminée. Tu peux télécharger le WAV.");
    };
    playbackNode.start();
    elements.stopPlayback.disabled = false;

    const blob = encodeWav(rendered);
    if (wavUrl) URL.revokeObjectURL(wavUrl);
    wavUrl = URL.createObjectURL(blob);
    elements.downloadWav.href = wavUrl;
    elements.downloadWav.download = `lovemusic-${bpm}bpm-${bars}bars.wav`;
    elements.downloadWav.classList.remove("is-disabled");
    elements.downloadWav.removeAttribute("aria-disabled");
    elements.renderInfo.textContent = `${(rendered.duration).toFixed(1)} s · WAV mono 44,1 kHz`;
    setStatus("Mix créé et lecture lancée. Le WAV est prêt à télécharger.");
  } catch (error) {
    setStatus(error.message || "Impossible de créer le mix.", true);
    elements.renderInfo.textContent = "Vérifie les sons et les réglages, puis réessaie.";
  } finally {
    isRendering = false;
    elements.livePlay.disabled = false;
    elements.createTrack.disabled = false;
    elements.createTrack.textContent = "Créer et écouter";
  }
}

function populatePadOptions() {
  PADS.forEach((pad, index) => {
    const option = document.createElement("option");
    option.value = String(index);
    option.textContent = `${pad.name} [${pad.key}]`;
    elements.padSelect.append(option);
  });
}

function assignSample(index, data, source, isCustom = true) {
  if (!data.length) throw new Error("Aucun son n'a été détecté dans le fichier.");
  let peak = 0;
  for (let frame = 0; frame < data.length; frame += 1) peak = Math.max(peak, Math.abs(data[frame]));
  if (peak > 0.95) {
    const normalization = 0.95 / peak;
    for (let frame = 0; frame < data.length; frame += 1) data[frame] *= normalization;
  }
  padSamples[index] = { data, source, custom: isCustom };
  liveBuffers[index] = null;
  updatePadControls();
  if (isCustom) {
    saveCustomSample(index).catch((error) => {
      setStatus(`Le son est chargé, mais n'a pas pu être sauvegardé localement : ${error.message}`, true);
    });
  }
  setStatus(`${PADS[index].name} utilise maintenant « ${source} ».`);
}

async function importSample(file) {
  if (file.size > MAX_UPLOAD_BYTES) {
    throw new Error("Le fichier dépasse la limite de 5 Mo; choisis un extrait audio plus court ou léger.");
  }
  const context = getAudioContext();
  const decoded = await context.decodeAudioData(await file.arrayBuffer());
  const data = audioBufferToMono(decoded);
  assignSample(selectedPadIndex(), data, file.name);
}

async function startRecording() {
  if (!navigator.mediaDevices?.getUserMedia || !window.MediaRecorder) {
    setStatus("L'enregistrement micro nécessite un navigateur récent et une page servie en HTTPS ou sur localhost.", true);
    return;
  }
  elements.recordSample.disabled = true;
  try {
    recordingPad = selectedPadIndex();
    recordingCancelled = false;
    recordingStream = await navigator.mediaDevices.getUserMedia({ audio: true });
    const preferredType = ["audio/webm;codecs=opus", "audio/ogg;codecs=opus"]
      .find((type) => MediaRecorder.isTypeSupported(type));
    recording = preferredType ? new MediaRecorder(recordingStream, { mimeType: preferredType }) : new MediaRecorder(recordingStream);
    const chunks = [];
    recording.ondataavailable = (event) => {
      if (event.data.size) chunks.push(event.data);
    };
    recording.onstop = async () => {
      clearTimeout(recordingTimer);
      recordingTimer = null;
      recordingStream?.getTracks().forEach((track) => track.stop());
      recordingStream = null;
      elements.recordSample.disabled = false;
      elements.stopRecording.disabled = true;
      if (recordingCancelled) {
        recording = null;
        return;
      }
      try {
        const blob = new Blob(chunks, { type: recording.mimeType || "audio/webm" });
        const context = getAudioContext();
        const decoded = await context.decodeAudioData(await blob.arrayBuffer());
        const data = audioBufferToMono(decoded);
        assignSample(recordingPad, data, "Enregistrement micro");
      } catch (error) {
        setStatus(`Impossible de traiter l'enregistrement : ${error.message}`, true);
      } finally {
        recording = null;
        recordingPad = null;
      }
    };
    recording.start(200);
    elements.stopRecording.disabled = false;
    setStatus(`Enregistrement micro pour ${PADS[recordingPad].name} — arrêt automatique dans ${MAX_SAMPLE_SECONDS} s.`);
    recordingTimer = window.setTimeout(stopRecording, MAX_SAMPLE_SECONDS * 1000);
  } catch (error) {
    recordingStream?.getTracks().forEach((track) => track.stop());
    recordingStream = null;
    recording = null;
    recordingPad = null;
    elements.recordSample.disabled = false;
    elements.stopRecording.disabled = true;
    setStatus(`Impossible d'accéder au microphone : ${error.message}`, true);
  }
}

function stopRecording(cancel = false) {
  clearTimeout(recordingTimer);
  recordingTimer = null;
  if (!recording || recording.state !== "recording") return;
  recordingCancelled = cancel;
  recording.stop();
  elements.stopRecording.disabled = true;
  if (!cancel) setStatus("Enregistrement arrêté — ajout du son à la piste…");
}

function updateSelectedPad(value) {
  const index = Number(value);
  if (!Number.isInteger(index) || index < 0 || index >= PADS.length) return;
  elements.padSelect.value = String(index);
  updatePadControls();
}

function initEvents() {
  elements.tempo.addEventListener("input", () => {
    bpm = Number(elements.tempo.value);
    elements.tempoValue.value = String(bpm);
    saveSettings();
  });
  document.getElementById("add-measure").addEventListener("click", () => changeBarCount(1));
  document.getElementById("remove-measure").addEventListener("click", () => changeBarCount(-1));
  document.getElementById("previous-measure").addEventListener("click", () => moveMeasure(-1));
  document.getElementById("next-measure").addEventListener("click", () => moveMeasure(1));
  document.getElementById("clear-pattern").addEventListener("click", () => {
    pattern = makePattern(bars);
    updateTransport();
    saveSettings();
    setStatus("Grille effacée.");
  });
  elements.padSelect.addEventListener("change", () => updatePadControls());
  elements.padGain.addEventListener("input", () => {
    padGains[selectedPadIndex()] = Number(elements.padGain.value);
    updatePadControls();
  });
  elements.padPitch.addEventListener("input", () => {
    padPitch[selectedPadIndex()] = Number(elements.padPitch.value);
    updatePadControls();
  });
  elements.padGain.addEventListener("change", saveSettings);
  elements.padPitch.addEventListener("change", saveSettings);
  elements.importSample.addEventListener("click", () => elements.sampleFile.click());
  elements.sampleFile.addEventListener("change", async () => {
    const [file] = elements.sampleFile.files;
    elements.sampleFile.value = "";
    if (!file) return;
    try {
      await importSample(file);
    } catch (error) {
      setStatus(`Import impossible : ${error.message}`, true);
    }
  });
  document.getElementById("reset-pad").addEventListener("click", async () => {
    const index = selectedPadIndex();
    padSamples[index] = null;
    liveBuffers[index] = null;
    padGains[index] = 1;
    padPitch[index] = 0;
    updatePadControls();
    saveSettings();
    try {
      await ensurePadSample(index, getAudioContext());
    } catch (error) {
      setStatus(`Impossible de restaurer le son intégré : ${error.message}`, true);
      return;
    }
    try {
      const database = await getDatabase();
      const transaction = database.transaction(SAMPLE_STORE, "readwrite");
      transaction.objectStore(SAMPLE_STORE).delete(index);
      await transactionComplete(transaction);
      setStatus(`${PADS[index].name} restauré avec le son intégré.`);
    } catch (error) {
      setStatus(`${PADS[index].name} restauré pour cette session; stockage local indisponible : ${error.message}`, true);
    }
  });
  elements.recordSample.addEventListener("click", startRecording);
  elements.stopRecording.addEventListener("click", () => stopRecording());
  elements.livePlay.addEventListener("click", () => {
    if (livePlaying) {
      pauseLive();
      setStatus("Boucle en pause.");
    } else {
      startLive();
    }
  });
  elements.liveStop.addEventListener("click", () => {
    pauseLive(true);
    setStatus("Boucle arrêtée. La prochaine lecture commence au curseur.");
  });
  elements.createTrack.addEventListener("click", createAndPlay);
  elements.stopPlayback.addEventListener("click", () => {
    stopPlayback();
    setStatus("Lecture arrêtée.");
  });
  elements.stepGrid.addEventListener("click", (event) => {
    const stepHeader = event.target.closest(".step-number");
    if (stepHeader) {
      currentStep = Number(stepHeader.dataset.step);
      renderGrid();
      saveSettings();
      return;
    }
    const cell = event.target.closest(".step-cell");
    if (cell) toggleStep(Number(cell.dataset.row), Number(cell.dataset.step));
  });
  document.getElementById("add-measure").setAttribute("aria-label", `Ajouter une mesure, maximum ${MAX_BARS}`);
  window.addEventListener("keydown", (event) => {
    if (event.target.matches("input, select, textarea, [contenteditable='true']")) return;
    if (event.key === "ArrowLeft" || event.key === "ArrowRight") {
      event.preventDefault();
      currentStep = (currentStep + (event.key === "ArrowRight" ? 1 : -1) + STEPS_PER_BAR) % STEPS_PER_BAR;
      renderGrid();
      saveSettings();
      return;
    }
    if (event.repeat) return;
    const row = PADS.findIndex((pad) => pad.key.toLowerCase() === event.key.toLowerCase());
    if (row === -1) return;
    event.preventDefault();
    pattern[currentBar][row][currentStep] = !pattern[currentBar][row][currentStep];
    currentStep += 1;
    if (currentStep >= STEPS_PER_BAR) {
      currentStep = 0;
      currentBar = (currentBar + 1) % bars;
    }
    renderGrid();
    saveSettings();
    setStatus(`${PADS[row].name} placé — mesure ${currentBar + 1}, curseur au pas ${currentStep + 1}.`);
  });
  window.addEventListener("blur", stopPlayback);
  document.addEventListener("visibilitychange", () => {
    if (document.hidden && (livePlaying || liveStarting)) {
      pauseLive();
      setStatus("Boucle en pause car la page est masquée.");
    }
  });
  window.addEventListener("pagehide", () => {
    stopRecording(true);
    stopPlayback();
    pauseLive();
  });
}

async function init() {
  restoreSettings();
  populatePadOptions();
  updateTransport();
  updatePadControls();
  initEvents();
  try {
    await preloadSampleBytes();
    await restoreCustomSamples();
    updatePadControls();
    elements.createTrack.disabled = false;
    setReady("Sons prêts", true);
    elements.livePlay.disabled = false;
    setStatus("Prêt — place des sons sur la grille ou utilise les touches AZERTY.");
  } catch (error) {
    setReady("Erreur de chargement des sons");
    setStatus(error.message, true);
  }
}

init();
