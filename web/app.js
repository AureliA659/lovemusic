"use strict";

const SAMPLE_RATE = 44100;
const MAX_SAMPLE_SECONDS = 5;
const MAX_SAMPLE_FRAMES = SAMPLE_RATE * MAX_SAMPLE_SECONDS;
const MAX_UPLOAD_BYTES = 5 * 1024 * 1024;
const MAX_BARS = 32;
const MAX_PATTERNS = 8;
const MIN_BPM = 40;
const MAX_BPM = 240;
const STEPS_PER_BAR = 16;
const STATE_KEY = "lovemusic.web-sequencer.v1";
const DATABASE_NAME = "lovemusic-web-sequencer";
const DATABASE_VERSION = 2;
const SAMPLE_STORE = "pad-samples";
const LIBRARY_STORE = "browser-library";

const PADS = [
  { key: "A", qwertyKey: "Q", name: "Kick", file: "01_Kick.wav" },
  { key: "Z", qwertyKey: "W", name: "Snare", file: "02_Snare.wav" },
  { key: "E", qwertyKey: "E", name: "Hat fermé", file: "03_Hat_Ferme.wav" },
  { key: "R", qwertyKey: "R", name: "Hat ouvert", file: "04_Hat_Ouvert.wav" },
  { key: "T", qwertyKey: "T", name: "Clap", file: "05_Clap.wav" },
  { key: "Q", qwertyKey: "A", name: "Basse C1", file: "06_Bass_C1.wav" },
  { key: "S", qwertyKey: "S", name: "Basse C2", file: "07_Bass_C2.wav" },
  { key: "D", qwertyKey: "D", name: "Lead C4", file: "08_Lead_C4.wav" },
  { key: "F", qwertyKey: "F", name: "Riser", file: "09_Riser.wav" },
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
  createPattern: document.getElementById("create-pattern"),
  patternSelect: document.getElementById("pattern-select"),
  arrangementList: document.getElementById("arrangement-list"),
  arrangementSummary: document.getElementById("arrangement-summary"),
  stopPlayback: document.getElementById("stop-playback"),
  downloadWav: document.getElementById("download-wav"),
  renderInfo: document.getElementById("render-info"),
  downloadForm: document.getElementById("download-form"),
  mediaUrl: document.getElementById("media-url"),
  mediaFormat: document.getElementById("media-format"),
  analyzeMedia: document.getElementById("analyze-media"),
  downloadMedia: document.getElementById("download-media"),
  mediaResult: document.getElementById("media-result"),
  mediaServerStatus: document.getElementById("media-server-status"),
  mediaLibrary: document.getElementById("media-library"),
  refreshLibrary: document.getElementById("refresh-library"),
  sampleEditor: document.getElementById("sample-editor"),
  sampleEditorTitle: document.getElementById("sample-editor-title"),
  sampleEditorMeta: document.getElementById("sample-editor-meta"),
  samplePreview: document.getElementById("sample-preview"),
  sampleStart: document.getElementById("sample-start"),
  sampleStartValue: document.getElementById("sample-start-value"),
  sampleDuration: document.getElementById("sample-duration"),
  sampleDurationValue: document.getElementById("sample-duration-value"),
  sampleGain: document.getElementById("sample-gain"),
  sampleGainValue: document.getElementById("sample-gain-value"),
  samplePitch: document.getElementById("sample-pitch"),
  samplePitchValue: document.getElementById("sample-pitch-value"),
  sampleTargetPad: document.getElementById("sample-target-pad"),
  previewSample: document.getElementById("preview-sample"),
  applyLibrarySample: document.getElementById("apply-library-sample"),
  closeSampleEditor: document.getElementById("close-sample-editor"),
  timelineCanvas: document.getElementById("timeline-canvas"),
  timelineMinimap: document.getElementById("timeline-minimap"),
  timelineViewport: document.getElementById("timeline-viewport"),
  timelineWindow: document.getElementById("timeline-window"),
  timelineZoom: document.getElementById("timeline-zoom"),
  timelineZoomValue: document.getElementById("timeline-zoom-value"),
  timelinePlay: document.getElementById("timeline-play"),
  timelineStop: document.getElementById("timeline-stop"),
  timelineLoop: document.getElementById("timeline-loop"),
  timelinePosition: document.getElementById("timeline-position"),
  timelineSummary: document.getElementById("timeline-summary"),
  timelineSelection: document.getElementById("timeline-selection"),
  keyboardLayout: document.getElementById("keyboard-layout"),
  keyboardShortcuts: document.getElementById("keyboard-shortcuts"),
  importLibraryButton: document.getElementById("import-library-button"),
  libraryFiles: document.getElementById("library-files"),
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
let patterns = [{
  id: "pattern-1",
  name: "Pattern 1",
  bars,
  pattern,
}];
let activePatternId = patterns[0].id;
let arrangement = [activePatternId];
let selectedArrangementIndex = 0;
let nextPatternNumber = 2;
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
let libraryItems = [];
let editingLibraryItem = null;
let timelineZoom = 1;
let timelineViewStart = 0;
let timelineDuration = 0;
let timelineCursor = 0;
let timelineSelectionStart = null;
let timelineSelectionEnd = null;
let timelineDragStart = null;
let timelineLoopSelection = false;
let timelineDirtyTimer = null;
let timelineEnvelope = new Float32Array(0);
let timelinePlaybackStartedAt = 0;
let timelinePlaybackOffset = 0;
let timelinePlaybackFrame = null;
let hasLocalServer = false;
let keyboardLayout = "azerty";
const libraryObjectUrls = new Set();

function clamp(value, minimum, maximum) {
  return Math.max(minimum, Math.min(maximum, value));
}

function arrangementClips() {
  let startBar = 0;
  return arrangement.map((patternId, index) => {
    const item = patterns.find((candidate) => candidate.id === patternId);
    const clip = {
      id: patternId,
      index,
      name: item?.name || "Pattern inconnu",
      startBar,
      bars: item?.bars || 0,
      pattern: item?.pattern || makePattern(1),
    };
    startBar += clip.bars;
    return clip;
  });
}

function arrangementTotalBars() {
  return arrangementClips().reduce((total, clip) => total + clip.bars, 0);
}

function formatTimelineTime(seconds) {
  const minutes = Math.floor(seconds / 60);
  const remainder = seconds - minutes * 60;
  return `${String(minutes).padStart(2, "0")}:${remainder.toFixed(3).padStart(6, "0")}`;
}

function timelineVisibleDuration() {
  return timelineDuration / timelineZoom;
}

function timelineVisibleEnd() {
  return Math.min(timelineDuration, timelineViewStart + timelineVisibleDuration());
}

function timeToTimelineX(seconds, width, height = 0) {
  const visible = Math.max(0.001, timelineVisibleDuration());
  return ((seconds - timelineViewStart) / visible) * width;
}

function timelineXToTime(x, width) {
  return clamp(
    timelineViewStart + (x / width) * timelineVisibleDuration(),
    0,
    timelineDuration,
  );
}

function markTimelineDirty() {
  clearTimeout(timelineDirtyTimer);
  timelineDirtyTimer = window.setTimeout(renderTimeline, 45);
}

function makePattern(measureCount) {
  return Array.from(
    { length: measureCount },
    () => Array.from({ length: PADS.length }, () => Array(STEPS_PER_BAR).fill(false)),
  );
}

function activeProjectPattern() {
  return patterns.find((item) => item.id === activePatternId) || patterns[0];
}

function syncActiveProjectPattern() {
  const active = activeProjectPattern();
  if (!active) return;
  active.bars = bars;
  active.pattern = pattern;
}

function nextPatternId() {
  const used = new Set(patterns.map((item) => item.id));
  let candidate;
  do {
    candidate = `pattern-${nextPatternNumber}`;
    nextPatternNumber += 1;
  } while (used.has(candidate));
  return candidate;
}

function setStatus(message, isError = false) {
  elements.appStatus.textContent = message;
  elements.appStatus.classList.toggle("is-error", isError);
}

async function requestJson(url, options = {}) {
  const response = await fetch(url, options);
  let payload;
  try {
    payload = await response.json();
  } catch (_) {
    throw new Error("Le serveur LoveMusic a renvoyé une réponse invalide.");
  }
  if (!response.ok) throw new Error(payload.error || `Erreur serveur ${response.status}.`);
  return payload;
}

function setMediaResult(message, isError = false) {
  elements.mediaResult.textContent = message;
  elements.mediaResult.classList.toggle("is-error", isError);
}

function formatBytes(bytes) {
  if (bytes < 1024 * 1024) return `${Math.round(bytes / 1024)} Ko`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} Mo`;
}

function selectWorkspace(name) {
  document.querySelectorAll(".workspace-tab").forEach((tab) => {
    const active = tab.dataset.workspace === name;
    tab.classList.toggle("is-active", active);
    tab.setAttribute("aria-selected", String(active));
  });
  document.querySelector(".media-panel").classList.toggle("is-hidden", name !== "media");
  document.querySelectorAll("main > section:not(.intro):not(.media-panel)")
    .forEach((section) => section.classList.toggle("is-hidden", name !== "studio"));
  if (name === "media") loadLibrary();
}

function renderLibrary() {
  elements.mediaLibrary.replaceChildren();
  if (libraryItems.length === 0) {
    const empty = document.createElement("p");
    empty.className = "resource-note";
    empty.textContent = "Aucun fichier dans la bibliothèque. Importe une musique depuis cet appareil.";
    elements.mediaLibrary.append(empty);
    return;
  }
  libraryItems.forEach((item) => {
    const card = document.createElement("article");
    card.className = "media-item";
    const title = document.createElement("h3");
    title.textContent = item.name;
    title.title = item.filename;
    card.append(title);

    const metadata = document.createElement("div");
    metadata.className = "media-item-meta";
    const type = document.createElement("span");
    type.textContent = item.extension?.toUpperCase() || "AUDIO";
    const size = document.createElement("span");
    size.textContent = formatBytes(item.size);
    metadata.append(type, size);
    card.append(metadata);

    const audio = document.createElement("audio");
    audio.controls = true;
    audio.preload = "none";
    audio.src = item.url;
    card.append(audio);

    const actions = document.createElement("div");
    actions.className = "media-item-actions";
    const use = document.createElement("button");
    use.type = "button";
    use.className = "button button-primary";
    use.textContent = "Choisir et modifier";
    use.addEventListener("click", () => loadLibraryTrack(item));
    const download = document.createElement("a");
    download.className = "button button-quiet";
    download.href = item.url;
    download.download = item.filename;
    download.textContent = "Télécharger";
    actions.append(use, download);
    if (item.browserOnly) {
      const remove = document.createElement("button");
      remove.type = "button";
      remove.className = "button button-quiet media-item-delete";
      remove.textContent = "Supprimer";
      remove.addEventListener("click", () => deleteBrowserLibraryItem(item));
      actions.append(remove);
    }
    card.append(actions);
    elements.mediaLibrary.append(card);
  });
}

async function loadLibrary() {
  elements.refreshLibrary.disabled = true;
  libraryObjectUrls.forEach((url) => URL.revokeObjectURL(url));
  libraryObjectUrls.clear();
  let browserItems = [];
  try {
    browserItems = await getBrowserLibraryItems();
  } catch (error) {
    setMediaResult(error.message, true);
  }
  let serverItems = [];
  if (hasLocalServer) {
    try {
      const payload = await requestJson("/api/library");
      serverItems = payload.items || [];
    } catch (error) {
      hasLocalServer = false;
      setMediaResult(`Le serveur local s'est arrêté : ${error.message}`, true);
    }
  }
  libraryItems = [...browserItems, ...serverItems]
    .sort((left, right) => (right.modified || 0) - (left.modified || 0));
  renderLibrary();
  elements.mediaServerStatus.textContent = hasLocalServer
    ? `${libraryItems.length} fichier(s) local(aux)`
    : "Stockage privé dans ce navigateur";
  elements.refreshLibrary.disabled = false;
}

async function getBrowserLibraryItems() {
  const database = await getDatabase();
  const transaction = database.transaction(LIBRARY_STORE, "readonly");
  const request = transaction.objectStore(LIBRARY_STORE).getAll();
  const records = await new Promise((resolve, reject) => {
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error || new Error("Impossible de lire la bibliothèque du navigateur."));
  });
  return records
    .filter((record) => record.blob instanceof Blob)
    .map((record) => {
      const url = URL.createObjectURL(record.blob);
      libraryObjectUrls.add(url);
      return {
        id: record.id,
        name: record.name,
        filename: record.filename,
        extension: record.extension,
        size: record.size,
        modified: record.modified,
        url,
        browserOnly: true,
      };
    });
}

async function importBrowserLibrary(files) {
  const audioFiles = [...files].filter((file) => file.type.startsWith("audio/"));
  if (audioFiles.length === 0) {
    setMediaResult("Choisis au moins un fichier audio.", true);
    return;
  }
  elements.importLibraryButton.disabled = true;
  setMediaResult(`Import de ${audioFiles.length} fichier(s) dans ce navigateur…`);
  try {
    const database = await getDatabase();
    const transaction = database.transaction(LIBRARY_STORE, "readwrite");
    const store = transaction.objectStore(LIBRARY_STORE);
    audioFiles.forEach((file) => {
      const extension = file.name.split(".").pop()?.toLowerCase() || "audio";
      store.put({
        id: `${Date.now()}-${file.name}-${Math.random().toString(36).slice(2)}`,
        name: file.name.replace(/\.[^.]+$/, ""),
        filename: file.name,
        extension,
        size: file.size,
        modified: Date.now(),
        blob: file,
      });
    });
    await transactionComplete(transaction);
    setMediaResult(
      `${audioFiles.length} fichier(s) ajouté(s). Ils restent uniquement dans ce navigateur.`,
    );
    await loadLibrary();
  } catch (error) {
    setMediaResult(`Import impossible : ${error.message}`, true);
  } finally {
    elements.importLibraryButton.disabled = false;
    elements.libraryFiles.value = "";
  }
}

async function deleteBrowserLibraryItem(item) {
  if (!window.confirm(`Supprimer « ${item.filename} » de ce navigateur ?`)) return;
  try {
    const database = await getDatabase();
    const transaction = database.transaction(LIBRARY_STORE, "readwrite");
    transaction.objectStore(LIBRARY_STORE).delete(item.id);
    await transactionComplete(transaction);
    await loadLibrary();
    setMediaResult(`« ${item.filename} » supprimé de la bibliothèque de ce navigateur.`);
  } catch (error) {
    setMediaResult(`Suppression impossible : ${error.message}`, true);
  }
}

async function analyzeMediaUrl() {
  if (!hasLocalServer) {
    setMediaResult(
      "Téléchargement indisponible : lance web_server.py, puis ouvre http://localhost:8000.",
      true,
    );
    return;
  }
  if (!elements.mediaUrl.reportValidity()) return;
  elements.analyzeMedia.disabled = true;
  setMediaResult("Analyse du lien en cours…");
  try {
    const payload = await requestJson("/api/media/info", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ url: elements.mediaUrl.value.trim() }),
    });
    const duration = Math.round(payload.media.duration);
    setMediaResult(
      `${payload.media.title}${payload.media.uploader ? ` — ${payload.media.uploader}` : ""}${duration ? ` · ${Math.floor(duration / 60)}:${String(duration % 60).padStart(2, "0")}` : ""}`,
    );
  } catch (error) {
    setMediaResult(error.message, true);
  } finally {
    elements.analyzeMedia.disabled = false;
  }
}

async function downloadMediaUrl(event) {
  event.preventDefault();
  if (!hasLocalServer) {
    setMediaResult(
      "Téléchargement indisponible : lance web_server.py, puis ouvre http://localhost:8000.",
      true,
    );
    return;
  }
  if (!elements.downloadForm.reportValidity()) return;
  elements.downloadMedia.disabled = true;
  elements.downloadMedia.textContent = "Téléchargement…";
  setMediaResult("Téléchargement en cours. Cela peut prendre plusieurs minutes.");
  try {
    const payload = await requestJson("/api/download", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        url: elements.mediaUrl.value.trim(),
        format: elements.mediaFormat.value,
      }),
    });
    setMediaResult(`« ${payload.item.name} » ajouté à la bibliothèque locale.`);
    await loadLibrary();
  } catch (error) {
    setMediaResult(error.message, true);
  } finally {
    elements.downloadMedia.disabled = false;
    elements.downloadMedia.textContent = "Télécharger";
  }
}

async function loadLibraryTrack(item) {
  try {
    editingLibraryItem = item;
    elements.sampleEditor.classList.remove("is-hidden");
    elements.sampleEditorTitle.textContent = item.name;
    elements.sampleEditorMeta.textContent = "Chargement des informations audio…";
    elements.samplePreview.src = item.url;
    elements.sampleTargetPad.replaceChildren();
    PADS.forEach((pad, index) => {
      const option = document.createElement("option");
      option.value = String(index);
      option.textContent = `${pad.name} [${padShortcut(pad)}]`;
      option.selected = index === selectedPadIndex();
      elements.sampleTargetPad.append(option);
    });
    elements.applyLibrarySample.disabled = true;
    await new Promise((resolve, reject) => {
      const loaded = () => {
        cleanup();
        resolve();
      };
      const failed = () => {
        cleanup();
        reject(new Error(`Impossible de lire les métadonnées de ${item.filename}.`));
      };
      const cleanup = () => {
        elements.samplePreview.removeEventListener("loadedmetadata", loaded);
        elements.samplePreview.removeEventListener("error", failed);
      };
      elements.samplePreview.addEventListener("loadedmetadata", loaded, { once: true });
      elements.samplePreview.addEventListener("error", failed, { once: true });
      elements.samplePreview.load();
    });
    const duration = Number.isFinite(elements.samplePreview.duration)
      ? elements.samplePreview.duration
      : 5;
    elements.sampleStart.max = String(Math.max(0, duration - 0.1));
    elements.sampleStart.value = "0";
    elements.sampleDuration.max = String(Math.min(MAX_SAMPLE_SECONDS, duration));
    elements.sampleDuration.value = String(Math.min(MAX_SAMPLE_SECONDS, duration));
    elements.sampleEditorMeta.textContent =
      `${item.extension.toUpperCase()} · ${duration.toFixed(1)} s · choisis un extrait de 5 s maximum`;
    updateSampleEditorValues();
    elements.applyLibrarySample.disabled = false;
    elements.sampleEditor.scrollIntoView({ behavior: "smooth", block: "center" });
  } catch (error) {
    setMediaResult(error.message, true);
  }
}

function updateSampleEditorValues() {
  const start = Number(elements.sampleStart.value);
  const durationLimit = Math.max(
    0.1,
    Math.min(MAX_SAMPLE_SECONDS, Number(elements.samplePreview.duration || 5) - start),
  );
  if (Number(elements.sampleDuration.value) > durationLimit) {
    elements.sampleDuration.value = String(durationLimit);
  }
  elements.sampleDuration.max = String(durationLimit);
  elements.sampleStartValue.value = `${start.toLocaleString("fr-FR", { minimumFractionDigits: 1, maximumFractionDigits: 1 })} s`;
  elements.sampleDurationValue.value = `${Number(elements.sampleDuration.value).toLocaleString("fr-FR", { minimumFractionDigits: 1, maximumFractionDigits: 1 })} s`;
  elements.sampleGainValue.value = `${Math.round(Number(elements.sampleGain.value) * 100)} %`;
  const pitch = Number(elements.samplePitch.value);
  elements.samplePitchValue.value = pitch === 0
    ? "0 demi-ton"
    : `${pitch > 0 ? "+" : ""}${pitch} demi-ton`;
}

async function previewLibrarySample() {
  if (!editingLibraryItem) return;
  const start = Number(elements.sampleStart.value);
  const duration = Number(elements.sampleDuration.value);
  elements.samplePreview.currentTime = start;
  elements.samplePreview.volume = clamp(Number(elements.sampleGain.value), 0, 1);
  elements.samplePreview.playbackRate = 2 ** (Number(elements.samplePitch.value) / 12);
  await elements.samplePreview.play();
  window.setTimeout(() => {
    if (!elements.samplePreview.paused) elements.samplePreview.pause();
  }, duration * 1000 / elements.samplePreview.playbackRate);
}

async function applyLibrarySample() {
  if (!editingLibraryItem) return;
  elements.applyLibrarySample.disabled = true;
  elements.applyLibrarySample.textContent = "Préparation…";
  try {
    const response = await fetch(editingLibraryItem.url);
    if (!response.ok) throw new Error(`Impossible de charger ${editingLibraryItem.filename}.`);
    const context = getAudioContext();
    const decoded = await context.decodeAudioData(await response.arrayBuffer());
    const sourceRate = decoded.sampleRate;
    const startFrame = Math.min(decoded.length - 1, Math.max(0, Math.round(Number(elements.sampleStart.value) * sourceRate)));
    const wantedFrames = Math.min(
      MAX_SAMPLE_SECONDS * sourceRate,
      Math.round(Number(elements.sampleDuration.value) * sourceRate),
      decoded.length - startFrame,
    );
    const source = context.createBuffer(decoded.numberOfChannels, wantedFrames, sourceRate);
    for (let channel = 0; channel < decoded.numberOfChannels; channel += 1) {
      source.copyToChannel(
        decoded.getChannelData(channel).subarray(startFrame, startFrame + wantedFrames),
        channel,
      );
    }
    const data = audioBufferToMono(source);
    const gain = Number(elements.sampleGain.value);
    const pitch = Number(elements.samplePitch.value);
    for (let frame = 0; frame < data.length; frame += 1) data[frame] *= gain;
    const index = Number(elements.sampleTargetPad.value);
    assignSample(index, data, editingLibraryItem.filename);
    padPitch[index] = pitch;
    saveSettings();
    updateSelectedPad(index);
    selectWorkspace("studio");
    setStatus(
      `Extrait de « ${editingLibraryItem.filename} » chargé sur ${PADS[index].name}.`,
    );
  } catch (error) {
    setMediaResult(error.message, true);
  } finally {
    elements.applyLibrarySample.disabled = false;
    elements.applyLibrarySample.textContent = "Utiliser cet extrait";
  }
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
    keyboardLayout = saved.keyboardLayout === "qwerty" ? "qwerty" : "azerty";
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
    if (Array.isArray(saved.patterns) && saved.patterns.length > 0) {
      const restoredPatterns = [];
      const restoredIds = new Set();
      saved.patterns.slice(0, MAX_PATTERNS).forEach((item, index) => {
        if (!item || typeof item !== "object") return;
        let id = String(item.id || `pattern-${index + 1}`);
        while (restoredIds.has(id)) id = `${id}-${index + 1}`;
        const patternBars = clamp(Math.round(Number(item.bars) || 4), 1, MAX_BARS);
        const patternData = makePattern(patternBars);
        if (Array.isArray(item.pattern)) {
          for (let bar = 0; bar < Math.min(patternBars, item.pattern.length); bar += 1) {
            for (let pad = 0; pad < PADS.length; pad += 1) {
              for (let step = 0; step < STEPS_PER_BAR; step += 1) {
                patternData[bar][pad][step] = Boolean(item.pattern[bar]?.[pad]?.[step]);
              }
            }
          }
        }
        restoredIds.add(id);
        restoredPatterns.push({
          id,
          name: String(item.name || `Pattern ${index + 1}`).trim() || `Pattern ${index + 1}`,
          bars: patternBars,
          pattern: patternData,
        });
      });
      if (restoredPatterns.length > 0) {
        patterns = restoredPatterns;
        const savedActive = String(saved.activePatternId || "");
        activePatternId = patterns.some((item) => item.id === savedActive)
          ? savedActive
          : patterns[0].id;
        arrangement = Array.isArray(saved.arrangement)
          ? saved.arrangement.filter((id) => patterns.some((item) => item.id === id))
          : [patterns[0].id];
        if (arrangement.length === 0) arrangement = [patterns[0].id];
        const active = activeProjectPattern();
        pattern = active.pattern;
        bars = active.bars;
      }
      nextPatternNumber = patterns.length + 1;
    } else {
      const restoredPattern = makePattern(bars);
      if (Array.isArray(saved.pattern)) {
        for (let bar = 0; bar < Math.min(bars, saved.pattern.length); bar += 1) {
          for (let pad = 0; pad < PADS.length; pad += 1) {
            for (let step = 0; step < STEPS_PER_BAR; step += 1) {
              restoredPattern[bar][pad][step] = Boolean(saved.pattern[bar]?.[pad]?.[step]);
            }
          }
        }
      }
      pattern = restoredPattern;
      patterns = [{ id: "pattern-1", name: "Pattern 1", bars, pattern }];
      activePatternId = "pattern-1";
      arrangement = ["pattern-1"];
    }
    currentBar = clamp(Math.round(Number(currentBar) || 0), 0, bars - 1);
  } catch (error) {
    setStatus(`Réglages locaux ignorés : ${error.message}`, true);
  }
}

function saveSettings() {
  try {
    syncActiveProjectPattern();
    localStorage.setItem(
      STATE_KEY,
      JSON.stringify({
        bpm,
        currentBar,
        currentStep,
        gains: padGains,
        pitch: padPitch,
        patterns,
        activePatternId,
        arrangement,
        keyboardLayout,
      }),
    );
    markTimelineDirty();
  } catch (error) {
    setStatus(`Impossible de sauvegarder les réglages locaux : ${error.message}`, true);
  }
}

function renderProjectControls() {
  elements.patternSelect.replaceChildren();
  patterns.forEach((item) => {
    const option = document.createElement("option");
    option.value = item.id;
    option.textContent = `${item.name} · ${item.bars} mesure(s)`;
    option.selected = item.id === activePatternId;
    elements.patternSelect.append(option);
  });

  elements.arrangementList.replaceChildren();
  arrangement.forEach((patternId, index) => {
    const item = patterns.find((candidate) => candidate.id === patternId);
    if (!item) return;
    const block = document.createElement("li");
    block.className = `arrangement-block${index === selectedArrangementIndex ? " is-selected" : ""}`;
    block.dataset.index = String(index);
    block.tabIndex = 0;
    block.innerHTML = `
      <span class="arrangement-block-number">${String(index + 1).padStart(2, "0")}</span>
      <span><strong>${escapeHtml(item.name)}</strong><small>${item.bars} mesure(s)</small></span>
    `;
    elements.arrangementList.append(block);
  });
  selectedArrangementIndex = clamp(
    selectedArrangementIndex,
    0,
    Math.max(0, arrangement.length - 1),
  );
  const totalBars = arrangement.reduce(
    (total, id) => total + (patterns.find((item) => item.id === id)?.bars || 0),
    0,
  );
  const seconds = totalBars * 4 * 60 / bpm;
  elements.arrangementSummary.textContent =
    `${patterns.length} pattern(s) · ${arrangement.length} bloc(s) · ${seconds.toFixed(1)} s`;
  document.getElementById("new-pattern").disabled = patterns.length >= MAX_PATTERNS;
  document.getElementById("duplicate-pattern").disabled = patterns.length >= MAX_PATTERNS;
  document.getElementById("delete-pattern").disabled = patterns.length <= 1;
  document.getElementById("remove-arrangement").disabled = arrangement.length <= 1;
  markTimelineDirty();
}

function prepareCanvas(canvas) {
  if (!canvas || typeof canvas.getContext !== "function") return null;
  const bounds = canvas.getBoundingClientRect();
  const width = Math.max(300, Math.round(bounds.width || 900));
  const height = Math.round(bounds.height || Number(canvas.height) || 190);
  const ratio = window.devicePixelRatio || 1;
  canvas.width = Math.round(width * ratio);
  canvas.height = Math.round(height * ratio);
  const context = canvas.getContext("2d");
  context.setTransform(ratio, 0, 0, ratio, 0, 0);
  return { context, width, height };
}

function buildTimelineEnvelope(points = 1800) {
  const stepDuration = 60 / bpm / 4;
  const barsCount = arrangementTotalBars();
  timelineDuration = barsCount * STEPS_PER_BAR * stepDuration;
  const envelope = new Float32Array(points);
  if (!timelineDuration || points <= 0) return envelope;

  const clips = arrangementClips();
  clips.forEach((clip) => {
    clip.pattern.forEach((measure, barIndex) => {
      measure.forEach((row, padIndex) => {
        row.forEach((active, step) => {
          if (!active) return;
          const startSeconds =
            (clip.startBar * STEPS_PER_BAR + barIndex * STEPS_PER_BAR + step)
            * stepDuration;
          const sample = padSamples[padIndex]?.data;
          if (!sample?.length) return;
          const rate = 2 ** (padPitch[padIndex] / 12);
          const gain = padGains[padIndex];
          const duration = Math.min(
            MAX_SAMPLE_SECONDS,
            sample.length / SAMPLE_RATE / rate,
          );
          const startPoint = Math.floor((startSeconds / timelineDuration) * points);
          const endPoint = Math.min(
            points,
            Math.ceil(((startSeconds + duration) / timelineDuration) * points),
          );
          for (let point = startPoint; point < endPoint; point += 1) {
            const offset =
              ((point - startPoint) / Math.max(1, endPoint - startPoint))
              * sample.length * rate;
            const sourceFrame = Math.min(sample.length - 1, Math.floor(offset));
            const value = Math.abs(sample[sourceFrame] * gain);
            envelope[point] = Math.min(1, envelope[point] + value);
          }
        });
      });
    });
  });
  return envelope;
}

function timelineClipsAtTime(seconds) {
  const bar = clamp(Math.floor((seconds / (60 / bpm * 4))), 0, Math.max(0, arrangementTotalBars() - 1));
  const clip = arrangementClips().find(
    (item) => bar >= item.startBar && bar < item.startBar + item.bars,
  );
  return { clip, bar, localBar: clip ? bar - clip.startBar : 0 };
}

function drawTimelineTo(canvas, minimap = false) {
  const prepared = prepareCanvas(canvas);
  if (!prepared) return;
  const { context, width, height } = prepared;
  context.clearRect(0, 0, width, height);
  context.fillStyle = "#0b1422";
  context.fillRect(0, 0, width, height);
  if (!timelineDuration) {
    context.fillStyle = "#718198";
    context.font = "11px Segoe UI";
    context.fillText("Place des sons dans un pattern pour voir le morceau.", 14, height / 2);
    return;
  }

  const visibleStart = minimap ? 0 : timelineViewStart;
  const visibleEnd = minimap ? timelineDuration : timelineVisibleEnd();
  const visibleDuration = visibleEnd - visibleStart;
  const clips = arrangementClips();
  clips.forEach((clip, index) => {
    const clipStart = clip.startBar * 4 * 60 / bpm;
    const clipEnd = (clip.startBar + clip.bars) * 4 * 60 / bpm;
    if (clipEnd < visibleStart || clipStart > visibleEnd) return;
    const x = ((clipStart - visibleStart) / visibleDuration) * width;
    const endX = ((clipEnd - visibleStart) / visibleDuration) * width;
    context.fillStyle = index % 2
      ? "rgba(60, 92, 118, .18)"
      : "rgba(98, 230, 189, .10)";
    context.fillRect(x, 0, endX - x, height);
    context.strokeStyle = "rgba(139, 161, 187, .22)";
    context.strokeRect(x, 0, endX - x, height);
    if (!minimap && endX - x > 55) {
      context.fillStyle = "#9db0c5";
      context.font = "700 9px Segoe UI";
      context.fillText(clip.name, x + 7, 14);
    }
  });

  const beatSeconds = 60 / bpm;
  const barSeconds = beatSeconds * 4;
  const firstBar = Math.floor(visibleStart / barSeconds);
  for (let bar = firstBar; bar <= Math.ceil(visibleEnd / barSeconds); bar += 1) {
    const x = ((bar * barSeconds - visibleStart) / visibleDuration) * width;
    context.strokeStyle = "rgba(145, 161, 182, .28)";
    context.lineWidth = 1;
    context.beginPath();
    context.moveTo(x, 0);
    context.lineTo(x, height);
    context.stroke();
    if (!minimap && timelineZoom < 8 && x > 2) {
      context.fillStyle = "#718198";
      context.font = "8px Segoe UI";
      context.fillText(String(bar + 1), x + 3, height - 5);
    }
  }

  context.strokeStyle = "#62e6bd";
  context.lineWidth = 1;
  context.beginPath();
  timelineEnvelope.forEach((value, index) => {
    const sourceSeconds = (index / timelineEnvelope.length) * timelineDuration;
    if (sourceSeconds < visibleStart || sourceSeconds > visibleEnd) return;
    const x = ((sourceSeconds - visibleStart) / visibleDuration) * width;
    const y = (height / 2) + value * (minimap ? 12 : 55);
    if (index === 0) context.moveTo(x, y);
    else context.lineTo(x, y);
  });
  context.stroke();
  context.strokeStyle = "rgba(98, 230, 189, .48)";
  context.beginPath();
  timelineEnvelope.forEach((value, index) => {
    const sourceSeconds = (index / timelineEnvelope.length) * timelineDuration;
    if (sourceSeconds < visibleStart || sourceSeconds > visibleEnd) return;
    const x = ((sourceSeconds - visibleStart) / visibleDuration) * width;
    const y = (height / 2) - value * (minimap ? 12 : 55);
    if (index === 0) context.moveTo(x, y);
    else context.lineTo(x, y);
  });
  context.stroke();

  if (!minimap && timelineSelectionStart !== null && timelineSelectionEnd !== null) {
    const start = Math.min(timelineSelectionStart, timelineSelectionEnd);
    const end = Math.max(timelineSelectionStart, timelineSelectionEnd);
    const startX = timeToTimelineX(start, width);
    const endX = timeToTimelineX(end, width);
    context.fillStyle = "rgba(255, 199, 119, .13)";
    context.fillRect(startX, 0, endX - startX, height);
    context.strokeStyle = "#ffc777";
    context.strokeRect(startX, 0, endX - startX, height);
  }

  if (!minimap) {
    const cursorX = timeToTimelineX(timelineCursor, width);
    if (cursorX >= 0 && cursorX <= width) {
      context.strokeStyle = "#ffc777";
      context.lineWidth = 2;
      context.beginPath();
      context.moveTo(cursorX, 0);
      context.lineTo(cursorX, height);
      context.stroke();
      context.fillStyle = "#ffc777";
      context.beginPath();
      context.moveTo(cursorX - 4, 0);
      context.lineTo(cursorX + 4, 0);
      context.lineTo(cursorX, 6);
      context.fill();
    }
  }
}

function renderTimeline() {
  if (!elements.timelineCanvas) return;
  timelineEnvelope = buildTimelineEnvelope();
  const maxStart = Math.max(0, timelineDuration - timelineVisibleDuration());
  timelineViewStart = clamp(timelineViewStart, 0, maxStart);
  timelineCursor = clamp(timelineCursor, 0, timelineDuration);
  drawTimelineTo(elements.timelineCanvas);
  drawTimelineTo(elements.timelineMinimap, true);
  elements.timelineSummary.textContent =
    `${arrangementTotalBars()} mesure(s) · ${timelineDuration.toFixed(1)} s · ${bpm} BPM`;
  elements.timelinePosition.textContent = formatTimelineTime(timelineCursor);
  elements.timelineZoomValue.value = `${Math.round(timelineZoom * 100)} %`;
  elements.timelinePlay.disabled = timelineDuration <= 0;
  elements.timelineWindow.style.left = `${(timelineViewStart / Math.max(timelineDuration, 0.001)) * 100}%`;
  elements.timelineWindow.style.width = `${100 / timelineZoom}%`;
  elements.timelineSelection.textContent =
    timelineSelectionStart === null
      ? "Aucune sélection"
      : `${formatTimelineTime(Math.min(timelineSelectionStart, timelineSelectionEnd))} → ${formatTimelineTime(Math.max(timelineSelectionStart, timelineSelectionEnd))}`;
}

function escapeHtml(value) {
  return String(value)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

function selectProjectPattern(patternId) {
  const next = patterns.find((item) => item.id === patternId);
  if (!next) return;
  syncActiveProjectPattern();
  activePatternId = next.id;
  pattern = next.pattern;
  bars = next.bars;
  currentBar = clamp(currentBar, 0, bars - 1);
  liveResumePosition = null;
  updateTransport();
  renderProjectControls();
  saveSettings();
  setStatus(`Pattern « ${next.name} » sélectionné.`);
}

function createProjectPattern(copyCurrent = false) {
  if (patterns.length >= MAX_PATTERNS) {
    setStatus(`Le projet peut contenir au maximum ${MAX_PATTERNS} patterns.`, true);
    return;
  }
  const suggestedName = copyCurrent
    ? `${activeProjectPattern().name} (copie)`
    : `Pattern ${nextPatternNumber}`;
  const name = window.prompt(copyCurrent ? "Nom de la copie :" : "Nom du nouveau pattern :", suggestedName);
  if (!name?.trim()) return;
  syncActiveProjectPattern();
  const item = {
    id: nextPatternId(),
    name: name.trim(),
    bars: copyCurrent ? bars : 4,
    pattern: copyCurrent
      ? pattern.map((measure) => measure.map((row) => [...row]))
      : makePattern(4),
  };
  patterns.push(item);
  activePatternId = item.id;
  pattern = item.pattern;
  bars = item.bars;
  currentBar = 0;
  currentStep = 0;
  selectedArrangementIndex = arrangement.length;
  updateTransport();
  renderProjectControls();
  saveSettings();
  setStatus(`Pattern « ${item.name} » créé.`);
}

function renameProjectPattern() {
  const active = activeProjectPattern();
  const name = window.prompt("Nouveau nom du pattern :", active.name);
  if (!name?.trim()) return;
  active.name = name.trim();
  renderProjectControls();
  saveSettings();
}

function deleteProjectPattern() {
  if (patterns.length <= 1) return;
  const active = activeProjectPattern();
  if (!window.confirm(`Supprimer « ${active.name} » et ses blocs de la timeline ?`)) return;
  patterns = patterns.filter((item) => item.id !== active.id);
  arrangement = arrangement.filter((id) => id !== active.id);
  if (arrangement.length === 0) arrangement = [patterns[0].id];
  activePatternId = patterns[0].id;
  pattern = patterns[0].pattern;
  bars = patterns[0].bars;
  currentBar = clamp(currentBar, 0, bars - 1);
  selectedArrangementIndex = 0;
  updateTransport();
  renderProjectControls();
  saveSettings();
  setStatus(`Pattern « ${active.name} » supprimé.`);
}

function addArrangementClip() {
  arrangement.push(activePatternId);
  selectedArrangementIndex = arrangement.length - 1;
  renderProjectControls();
  saveSettings();
  setStatus(`« ${activeProjectPattern().name} » ajouté à la timeline.`);
}

function removeArrangementClip() {
  if (arrangement.length <= 1) return;
  const [removed] = arrangement.splice(selectedArrangementIndex, 1);
  selectedArrangementIndex = Math.min(selectedArrangementIndex, arrangement.length - 1);
  renderProjectControls();
  saveSettings();
  const item = patterns.find((candidate) => candidate.id === removed);
  setStatus(`Bloc « ${item?.name || "inconnu"} » retiré.`);
}

function moveArrangementClip(direction) {
  const destination = selectedArrangementIndex + direction;
  if (destination < 0 || destination >= arrangement.length) return;
  [arrangement[selectedArrangementIndex], arrangement[destination]] =
    [arrangement[destination], arrangement[selectedArrangementIndex]];
  selectedArrangementIndex = destination;
  renderProjectControls();
  saveSettings();
}

function renderPadOptions() {
  elements.padSelect.replaceChildren();
  PADS.forEach((pad, index) => {
    const option = document.createElement("option");
    option.value = String(index);
    option.textContent = `${pad.name} [${padShortcut(pad)}]`;
    elements.padSelect.append(option);
  });
}

function padShortcut(pad) {
  return keyboardLayout === "qwerty" ? pad.qwertyKey : pad.key;
}

function renderKeyboardLayout() {
  elements.keyboardLayout.value = keyboardLayout;
  elements.keyboardShortcuts.replaceChildren();
  PADS.forEach((pad) => {
    const shortcut = document.createElement("kbd");
    shortcut.textContent = padShortcut(pad);
    shortcut.title = pad.name;
    elements.keyboardShortcuts.append(shortcut, document.createTextNode(" "));
  });
  document.querySelectorAll(".pad-key").forEach((element, index) => {
    if (PADS[index]) element.textContent = padShortcut(PADS[index]);
  });
  elements.padSelect.querySelectorAll("option").forEach((option, index) => {
    if (PADS[index]) option.textContent = `${PADS[index].name} [${padShortcut(PADS[index])}]`;
  });
  elements.sampleTargetPad.querySelectorAll("option").forEach((option, index) => {
    if (PADS[index]) option.textContent = `${PADS[index].name} [${padShortcut(PADS[index])}]`;
  });
  document.getElementById("step-hint").textContent =
    `Clique une case ou utilise les touches ${keyboardLayout.toUpperCase()}. Le pas en lecture est surligné.`;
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
  renderProjectControls();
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
    label.innerHTML = `<span class="pad-key">${padShortcut(pad)}</span><strong>${pad.name}</strong>`;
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
  syncActiveProjectPattern();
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
        if (!request.result.objectStoreNames.contains(LIBRARY_STORE)) {
          request.result.createObjectStore(LIBRARY_STORE, { keyPath: "id" });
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

function buildSequenceEvents(processed, fullTrack = false) {
  const stepDuration = 60 / bpm / 4;
  const events = [];
  const clips = fullTrack
    ? arrangement.map((patternId) => patterns.find((item) => item.id === patternId))
    : [{ bars, pattern }];
  let timelineSteps = 0;
  let duration = 0;

  clips.forEach((clip) => {
    if (!clip) throw new Error("Un pattern de la timeline est introuvable.");
    clip.pattern.forEach((measure, barIndex) => {
      measure.forEach((row, padIndex) => {
        row.forEach((active, step) => {
          if (!active) return;
          const start = (timelineSteps + barIndex * STEPS_PER_BAR + step) * stepDuration;
          events.push({ padIndex, start });
          duration = Math.max(duration, start + processed[padIndex].length / SAMPLE_RATE);
        });
      });
    });
    timelineSteps += clip.bars * STEPS_PER_BAR;
    duration = Math.max(duration, timelineSteps * stepDuration);
  });
  return { events, duration };
}

async function renderSequence(fullTrack = false) {
  const OfflineContext = window.OfflineAudioContext || window.webkitOfflineAudioContext;
  if (!OfflineContext) throw new Error("Le rendu audio hors ligne n'est pas pris en charge par ce navigateur.");

  const context = getAudioContext();
  await context.resume();
  await Promise.all(PADS.map((_, index) => ensurePadSample(index, context)));
  const processed = PADS.map((_, index) => transformSample(index));
  const { events, duration } = buildSequenceEvents(processed, fullTrack);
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
  if (timelinePlaybackFrame !== null) {
    cancelAnimationFrame(timelinePlaybackFrame);
    timelinePlaybackFrame = null;
  }
  elements.stopPlayback.disabled = true;
  elements.timelineStop.disabled = true;
}

function updateTimelinePlayback() {
  if (!playbackNode || !audioContext) {
    timelinePlaybackFrame = null;
    return;
  }
  const elapsed = (audioContext.currentTime - timelinePlaybackStartedAt) * playbackNode.playbackRate.value;
  let position = timelinePlaybackOffset + elapsed;
  if (playbackNode.loop && timelineSelectionStart !== null && timelineSelectionEnd !== null) {
    const start = Math.min(timelineSelectionStart, timelineSelectionEnd);
    const end = Math.max(timelineSelectionStart, timelineSelectionEnd);
    const span = Math.max(0.01, end - start);
    position = start + ((position - start) % span + span) % span;
  }
  timelineCursor = clamp(position, 0, timelineDuration);
  elements.timelinePosition.textContent = formatTimelineTime(timelineCursor);
  drawTimelineTo(elements.timelineCanvas);
  timelinePlaybackFrame = requestAnimationFrame(updateTimelinePlayback);
}

async function playTimeline() {
  if (isRendering || !timelineDuration) return;
  isRendering = true;
  pauseLive();
  elements.timelinePlay.disabled = true;
  elements.timelinePlay.textContent = "Rendu…";
  setStatus("Préparation de la timeline du morceau…");
  try {
    const rendered = await renderSequence(true);
    stopPlayback();
    const context = getAudioContext();
    await context.resume();
    playbackNode = context.createBufferSource();
    playbackNode.buffer = rendered;
    playbackNode.connect(context.destination);
    const hasSelection =
      timelineLoopSelection
      && timelineSelectionStart !== null
      && timelineSelectionEnd !== null
      && Math.abs(timelineSelectionEnd - timelineSelectionStart) > 0.02;
    const selectionStart = hasSelection
      ? Math.min(timelineSelectionStart, timelineSelectionEnd)
      : timelineCursor;
    const selectionEnd = hasSelection
      ? Math.max(timelineSelectionStart, timelineSelectionEnd)
      : rendered.duration;
    playbackNode.loop = hasSelection;
    playbackNode.loopStart = selectionStart;
    playbackNode.loopEnd = selectionEnd;
    playbackNode.onended = () => {
      playbackNode?.disconnect();
      playbackNode = null;
      if (timelinePlaybackFrame !== null) cancelAnimationFrame(timelinePlaybackFrame);
      timelinePlaybackFrame = null;
      elements.timelineStop.disabled = true;
      setStatus("Lecture du morceau terminée.");
    };
    playbackNode.start(0, clamp(selectionStart, 0, rendered.duration));
    timelinePlaybackStartedAt = context.currentTime;
    timelinePlaybackOffset = selectionStart;
    elements.timelineStop.disabled = false;
    elements.stopPlayback.disabled = false;
    setStatus(hasSelection
      ? "Lecture en boucle de la sélection."
      : `Lecture du morceau depuis ${formatTimelineTime(selectionStart)}.`);
    updateTimelinePlayback();
  } catch (error) {
    setStatus(`Lecture impossible : ${error.message}`, true);
  } finally {
    isRendering = false;
    elements.timelinePlay.disabled = timelineDuration <= 0;
    elements.timelinePlay.textContent = "▶ Lire depuis le curseur";
  }
}

function openTimelineTime(seconds) {
  const { clip, localBar } = timelineClipsAtTime(seconds);
  if (!clip) return;
  selectProjectPattern(clip.id);
  currentBar = clamp(localBar, 0, bars - 1);
  currentStep = clamp(
    Math.floor(
      ((seconds - clip.startBar * 4 * 60 / bpm) / (60 / bpm / 4))
      % STEPS_PER_BAR,
    ),
    0,
    STEPS_PER_BAR - 1,
  );
  selectedArrangementIndex = clip.index;
  updateTransport();
  document.querySelector(".grid-panel")?.scrollIntoView({ behavior: "smooth", block: "center" });
  setStatus(`Édition de « ${clip.name} », mesure ${currentBar + 1}, pas ${currentStep + 1}.`);
}

function setTimelineZoom(value) {
  const anchorRatio = timelineDuration
    ? (timelineCursor - timelineViewStart) / timelineVisibleDuration()
    : 0;
  timelineZoom = clamp(Number(value), 1, 20);
  const visible = timelineVisibleDuration();
  timelineViewStart = clamp(
    timelineCursor - visible * anchorRatio,
    0,
    Math.max(0, timelineDuration - visible),
  );
  renderTimeline();
}

async function createAndPlay(fullTrack = false) {
  if (isRendering) return;
  isRendering = true;
  pauseLive();
  const renderButton = fullTrack ? elements.createTrack : elements.createPattern;
  elements.createTrack.disabled = true;
  elements.createPattern.disabled = true;
  renderButton.textContent = "Rendu en cours…";
  elements.renderInfo.textContent = "Préparation des pistes et rendu hors ligne.";
  setStatus(fullTrack
    ? "Création du morceau complet — aucun effet ne tourne en continu."
    : "Création du pattern — aucun effet ne tourne en continu.");
  try {
    const rendered = await renderSequence(fullTrack);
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
    const renderedBars = fullTrack
      ? arrangement.reduce(
        (total, id) => total + (patterns.find((item) => item.id === id)?.bars || 0),
        0,
      )
      : bars;
    elements.downloadWav.download = fullTrack
      ? `lovemusic-track-${bpm}bpm-${renderedBars}bars.wav`
      : `lovemusic-${activeProjectPattern().name}-${bpm}bpm.wav`;
    elements.downloadWav.classList.remove("is-disabled");
    elements.downloadWav.removeAttribute("aria-disabled");
    elements.renderInfo.textContent = `${(rendered.duration).toFixed(1)} s · WAV mono 44,1 kHz`;
    setStatus(fullTrack
      ? "Morceau complet créé et lu. Le WAV est prêt à télécharger."
      : "Pattern créé et lu. Le WAV est prêt à télécharger.");
  } catch (error) {
    setStatus(error.message || "Impossible de créer le mix.", true);
    elements.renderInfo.textContent = "Vérifie les sons et les réglages, puis réessaie.";
  } finally {
    isRendering = false;
    elements.livePlay.disabled = false;
    elements.createTrack.disabled = false;
    elements.createPattern.disabled = false;
    elements.createTrack.textContent = "Créer le morceau";
    elements.createPattern.textContent = "Créer le pattern";
  }
}

function populatePadOptions() {
  PADS.forEach((pad, index) => {
    const option = document.createElement("option");
    option.value = String(index);
    option.textContent = `${pad.name} [${padShortcut(pad)}]`;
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
  document.querySelectorAll(".workspace-tab").forEach((tab) => {
    tab.addEventListener("click", () => selectWorkspace(tab.dataset.workspace));
  });
  elements.analyzeMedia.addEventListener("click", analyzeMediaUrl);
  elements.downloadForm.addEventListener("submit", downloadMediaUrl);
  elements.refreshLibrary.addEventListener("click", loadLibrary);
  elements.importLibraryButton.addEventListener("click", () => elements.libraryFiles.click());
  elements.libraryFiles.addEventListener("change", () => {
    importBrowserLibrary(elements.libraryFiles.files);
  });
  elements.timelineZoom.addEventListener("input", () => setTimelineZoom(elements.timelineZoom.value));
  elements.timelinePlay.addEventListener("click", playTimeline);
  elements.timelineStop.addEventListener("click", () => {
    stopPlayback();
    setStatus("Lecture du morceau arrêtée.");
  });
  elements.timelineLoop.addEventListener("click", () => {
    timelineLoopSelection = !timelineLoopSelection;
    elements.timelineLoop.classList.toggle("is-active", timelineLoopSelection);
    setStatus(timelineLoopSelection
      ? "Mode boucle : glisse sur la timeline pour choisir une région."
      : "Boucle de sélection désactivée.");
  });
  elements.timelineCanvas.addEventListener("pointerdown", (event) => {
    const bounds = elements.timelineCanvas.getBoundingClientRect();
    timelineDragStart = timelineXToTime(event.clientX - bounds.left, bounds.width);
    timelineSelectionStart = timelineDragStart;
    timelineSelectionEnd = timelineDragStart;
    elements.timelineCanvas.setPointerCapture?.(event.pointerId);
    drawTimelineTo(elements.timelineCanvas);
  });
  elements.timelineCanvas.addEventListener("pointermove", (event) => {
    if (timelineDragStart === null) return;
    const bounds = elements.timelineCanvas.getBoundingClientRect();
    timelineSelectionEnd = timelineXToTime(event.clientX - bounds.left, bounds.width);
    drawTimelineTo(elements.timelineCanvas);
  });
  elements.timelineCanvas.addEventListener("pointerup", (event) => {
    if (timelineDragStart === null) return;
    const bounds = elements.timelineCanvas.getBoundingClientRect();
    timelineSelectionEnd = timelineXToTime(event.clientX - bounds.left, bounds.width);
    if (Math.abs(timelineSelectionEnd - timelineSelectionStart) < 0.03) {
      timelineCursor = timelineSelectionEnd;
      timelineSelectionStart = null;
      timelineSelectionEnd = null;
    } else {
      timelineCursor = Math.min(timelineSelectionStart, timelineSelectionEnd);
    }
    timelineDragStart = null;
    renderTimeline();
  });
  elements.timelineCanvas.addEventListener("dblclick", (event) => {
    const bounds = elements.timelineCanvas.getBoundingClientRect();
    openTimelineTime(timelineXToTime(event.clientX - bounds.left, bounds.width));
  });
  elements.timelineCanvas.addEventListener("wheel", (event) => {
    if (!event.ctrlKey && !event.metaKey) return;
    event.preventDefault();
    const next = timelineZoom * (event.deltaY > 0 ? 0.82 : 1.22);
    elements.timelineZoom.value = String(clamp(next, 1, 20));
    setTimelineZoom(next);
  }, { passive: false });
  elements.timelineMinimap.addEventListener("click", (event) => {
    const bounds = elements.timelineMinimap.getBoundingClientRect();
    const fraction = clamp((event.clientX - bounds.left) / bounds.width, 0, 1);
    timelineViewStart = clamp(
      fraction * timelineDuration - timelineVisibleDuration() / 2,
      0,
      Math.max(0, timelineDuration - timelineVisibleDuration()),
    );
    drawTimelineTo(elements.timelineCanvas);
    renderTimeline();
  });
  elements.closeSampleEditor.addEventListener("click", () => {
    elements.samplePreview.pause();
    elements.sampleEditor.classList.add("is-hidden");
  });
  [elements.sampleStart, elements.sampleDuration, elements.sampleGain, elements.samplePitch]
    .forEach((control) => control.addEventListener("input", updateSampleEditorValues));
  elements.previewSample.addEventListener("click", () => {
    previewLibrarySample().catch((error) => setMediaResult(error.message, true));
  });
  elements.applyLibrarySample.addEventListener("click", applyLibrarySample);
  elements.tempo.addEventListener("input", () => {
    bpm = Number(elements.tempo.value);
    elements.tempoValue.value = String(bpm);
    renderProjectControls();
    saveSettings();
  });
  elements.patternSelect.addEventListener("change", () => {
    selectProjectPattern(elements.patternSelect.value);
  });
  document.getElementById("new-pattern").addEventListener("click", () => createProjectPattern(false));
  document.getElementById("duplicate-pattern").addEventListener("click", () => createProjectPattern(true));
  document.getElementById("rename-pattern").addEventListener("click", renameProjectPattern);
  document.getElementById("delete-pattern").addEventListener("click", deleteProjectPattern);
  document.getElementById("add-arrangement").addEventListener("click", addArrangementClip);
  document.getElementById("move-arrangement-up").addEventListener("click", () => moveArrangementClip(-1));
  document.getElementById("move-arrangement-down").addEventListener("click", () => moveArrangementClip(1));
  document.getElementById("remove-arrangement").addEventListener("click", removeArrangementClip);
  elements.arrangementList.addEventListener("click", (event) => {
    const block = event.target.closest(".arrangement-block");
    if (!block) return;
    selectedArrangementIndex = Number(block.dataset.index);
    renderProjectControls();
  });
  elements.keyboardLayout.addEventListener("change", () => {
    keyboardLayout = elements.keyboardLayout.value === "qwerty" ? "qwerty" : "azerty";
    renderKeyboardLayout();
    renderGrid();
    saveSettings();
    setStatus(`Disposition clavier ${keyboardLayout.toUpperCase()} activée.`);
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
  elements.createTrack.addEventListener("click", () => createAndPlay(true));
  elements.createPattern.addEventListener("click", () => createAndPlay(false));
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
    const row = PADS.findIndex(
      (pad) => padShortcut(pad).toLowerCase() === event.key.toLowerCase(),
    );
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
  window.addEventListener("resize", markTimelineDirty);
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
  currentBar = clamp(currentBar, 0, bars - 1);
  populatePadOptions();
  updateTransport();
  renderKeyboardLayout();
  updatePadControls();
  initEvents();
  renderTimeline();
  requestJson("/api/health")
    .then(async () => {
      hasLocalServer = true;
      elements.mediaServerStatus.textContent = "Serveur local prêt";
      elements.analyzeMedia.disabled = false;
      elements.downloadMedia.disabled = false;
      setMediaResult("Le lien sera analysé, converti en MP3 ou WAV, puis ajouté à la bibliothèque.");
      await loadLibrary();
    })
    .catch(() => {
      hasLocalServer = false;
      elements.analyzeMedia.disabled = true;
      elements.downloadMedia.disabled = true;
      elements.mediaServerStatus.textContent = "Serveur local requis";
      setMediaResult(
        "Le champ reste disponible pour préparer ton lien. Pour convertir depuis YouTube, lance web_server.py puis ouvre http://localhost:8000. En attendant, tu peux importer un fichier privé depuis cet appareil.",
        true,
      );
      loadLibrary();
    });
  try {
    await preloadSampleBytes();
    await restoreCustomSamples();
    updatePadControls();
    renderTimeline();
    elements.createTrack.disabled = false;
    elements.createPattern.disabled = false;
    setReady("Sons prêts", true);
    elements.livePlay.disabled = false;
    setStatus(
      `Prêt — utilise les touches ${keyboardLayout.toUpperCase()} ou clique sur la grille.`,
    );
  } catch (error) {
    setReady("Erreur de chargement des sons");
    setStatus(error.message, true);
  }
}

if (
  typeof navigator !== "undefined"
  && "serviceWorker" in navigator
  && window.location.protocol === "https:"
) {
  window.addEventListener("load", () => {
    navigator.serviceWorker.register("./sw.js").catch((error) => {
      console.warn("Service worker indisponible", error);
    });
  });
}

init();
