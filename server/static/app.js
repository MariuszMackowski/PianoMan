"use strict";

const LOW_NOTE = 36;   // C2 — Keystation 61 range without octave shift
const HIGH_NOTE = 96;  // C7
const NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"];
const BLACK = new Set([1, 3, 6, 8, 10]);
const HISTORY_SIZE = 24;
const OSMD_UNIT_PX = 10;  // OSMD layout unit at zoom 1
const STAFF_HEIGHT = 4;   // OSMD units between the top and bottom staff line
const STAFF_MARGIN = 2;

const $ = (id) => document.getElementById(id);
const noteName = (n) => NAMES[n % 12] + (Math.floor(n / 12) - 1);

const held = new Set();
let socket = null;
let metronome = { running: false, bpm: 80, beats: 4, volume: 90 };
let songs = [];
let song = null;          // current song metadata (incl. selection) from the server
let loadedSongId = null;  // song currently rendered by OSMD
let selectionAnchor = null;
let osmd = null;

// --- keyboard ---------------------------------------------------------------

const keyEls = new Map();

function buildKeyboard() {
  const board = $("keyboard");
  const whites = [];
  for (let n = LOW_NOTE; n <= HIGH_NOTE; n++) if (!BLACK.has(n % 12)) whites.push(n);
  const w = 100 / whites.length;
  let whiteIndex = 0;
  for (let n = LOW_NOTE; n <= HIGH_NOTE; n++) {
    const el = document.createElement("div");
    if (BLACK.has(n % 12)) {
      el.className = "key black";
      el.style.left = `${whiteIndex * w - w * 0.3}%`;
      el.style.width = `${w * 0.6}%`;
    } else {
      el.className = "key white";
      el.style.left = `${whiteIndex * w}%`;
      el.style.width = `${w}%`;
      if (n % 12 === 0) el.innerHTML = `<span class="label">${noteName(n)}</span>`;
      whiteIndex++;
    }
    board.appendChild(el);
    keyEls.set(n, el);
  }
}

function setKey(note, down) {
  const el = keyEls.get(note);
  if (el) el.classList.toggle("down", down);
}

function renderHeld() {
  const notes = [...held].sort((a, b) => a - b).map(noteName);
  $("held").textContent = notes.length ? notes.join(" ") : "—";
}

function pushHistory(note) {
  const box = $("history");
  const span = document.createElement("span");
  span.textContent = noteName(note);
  box.prepend(span);
  while (box.children.length > HISTORY_SIZE) box.lastChild.remove();
}

function releaseAll() {
  held.forEach((n) => setKey(n, false));
  held.clear();
  renderHeld();
  $("pedal").classList.remove("on");
}

// --- metronome --------------------------------------------------------------

function buildBeatsSelect() {
  const sel = $("beats");
  for (let i = 1; i <= 12; i++) {
    const opt = document.createElement("option");
    opt.value = String(i);
    opt.textContent = i === 1 ? "bez akcentu" : `${i} na takt`;
    sel.appendChild(opt);
  }
  sel.value = "4";
}

function renderBeatDots(beats) {
  const box = $("beat-dots");
  if (box.children.length === beats) return;
  box.innerHTML = "";
  for (let i = 0; i < beats; i++) {
    const dot = document.createElement("div");
    dot.className = "dot" + (i === 0 && beats > 1 ? " accent" : "");
    box.appendChild(dot);
  }
}

function flashBeat(beat) {
  const dots = $("beat-dots").children;
  for (let i = 0; i < dots.length; i++) dots[i].classList.toggle("lit", i === beat);
  setTimeout(() => dots[beat] && dots[beat].classList.remove("lit"), 120);
  flashTileBeat(beat);
}

function renderMetronome() {
  const btn = $("metro-toggle");
  btn.textContent = metronome.running ? "Stop" : "Start";
  btn.classList.toggle("running", metronome.running);
  if (document.activeElement !== $("bpm")) $("bpm").value = Math.round(metronome.bpm);
  $("beats").value = String(metronome.beats);
  $("volume").value = metronome.volume;
  renderBeatDots(metronome.beats);
  renderTiles();
}

function readControls() {
  return {
    bpm: Math.min(300, Math.max(20, Number($("bpm").value) || 80)),
    beats: Number($("beats").value),
    volume: Number($("volume").value),
  };
}

/** Settings live on the server so every device shows the same; a running metronome picks them up at once. */
function sendMetronomeConfig() {
  send({ type: "metronome_config", ...readControls() });
}

/** Clicks per minute and per bar for the song: one click per beat-type note (eighths in 6/8). */
function songMetronome(s) {
  const quarterTempo = s.tempo || 80;
  return { bpm: Math.round(quarterTempo * (s.beat_type / 4)), beats: Math.max(1, Math.min(12, s.beats)) };
}

function bindMetronome() {
  $("metro-toggle").addEventListener("click", () =>
    send(metronome.running ? { type: "metronome_stop" } : { type: "metronome_start", ...readControls() })
  );
  document.querySelectorAll("button.step").forEach((b) =>
    b.addEventListener("click", () => {
      $("bpm").value = Math.min(300, Math.max(20, Number($("bpm").value) + Number(b.dataset.bpm)));
      sendMetronomeConfig();
    })
  );
  ["bpm", "beats", "volume"].forEach((id) => $(id).addEventListener("change", sendMetronomeConfig));
  $("metro-from-song").addEventListener("click", () => {
    if (!song) return;
    const m = songMetronome(song);
    $("bpm").value = m.bpm;
    $("beats").value = String(m.beats);
    sendMetronomeConfig();
  });
}

// --- songs ------------------------------------------------------------------

function renderSongList() {
  const sel = $("song-select");
  const current = song ? song.id : "";
  sel.innerHTML = '<option value="">— wybierz —</option>';
  for (const s of songs) {
    const opt = document.createElement("option");
    opt.value = s.id;
    opt.textContent = s.composer ? `${s.title} — ${s.composer}` : s.title;
    sel.appendChild(opt);
  }
  sel.value = current;
  $("song-delete").disabled = !song;
  $("metro-from-song").disabled = !song;
}

function renderSongMeta() {
  if (!song) { $("song-meta").textContent = ""; return; }
  const tempo = song.tempo ? `♩ = ${Math.round(song.tempo)}` : "tempo nieznane";
  const omr = song.source === "omr" ? " · rozpoznane z pliku, sprawdź uchem" : "";
  $("song-meta").textContent = `${song.beats}/${song.beat_type} · ${tempo} · ${song.measures} taktów${omr}`;
}

const SCAN_FILE = /\.(pdf|png|jpe?g|tiff?|bmp)$/i;

/** Show progress on every upload button; PDFs and pictures take a while to recognise. */
function setUploadBusy(text) {
  document.querySelectorAll(".upload-label").forEach((label) => {
    const span = label.querySelector(".upload-text");
    span.dataset.idle ??= span.textContent;
    span.textContent = text || span.dataset.idle;
    label.classList.toggle("busy", !!text);
  });
}

async function uploadSong(file) {
  const zip = /\.zip$/i.test(file.name);
  const scan = !zip && (SCAN_FILE.test(file.name) || file.type.startsWith("image/"));
  setUploadBusy(zip ? "Wgrywam paczkę…" : scan ? "Rozpoznaję nuty…" : "Wgrywam…");
  let res;
  try {
    res = await fetch(`/api/songs?filename=${encodeURIComponent(file.name)}`, { method: "POST", body: file });
  } catch (e) {
    alert(`Nie udało się wgrać: ${e.message}`);
    return;
  } finally {
    setUploadBusy(null);
  }
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    alert(`Nie udało się wgrać: ${translateError(err.detail || String(res.status))}`);
    return;
  }
  const created = await res.json();
  if (created.batch) {
    // the live "batch" messages may have overtaken this answer: never step back to "waiting"
    if (batchShown !== created.id) renderBatch(created);
    return false;  // keep the catalog open: the import runs on and the panel shows it
  }
  send({ type: "select_song", id: created.id });
  if (created.duplicate) {
    alert(`Ten plik już jest w bibliotece jako „${created.title}”. Otwieram go zamiast dodawać drugi raz.`);
    return true;
  }
  if (scan) {
    const more = created.movements > 1
      ? ` W pliku było ${created.movements} utworów; zapisałem pierwszy. Pozostałe wgraj jako osobne pliki.` : "";
    alert("Nuty rozpoznane z pliku. Rozpoznawanie bywa niedokładne: przesłuchaj utwór przyciskiem „Posłuchaj”, "
      + `zanim zaczniesz ćwiczyć.${more}`);
  }
  return true;
}

// --- zip import progress ---------------------------------------------------------

const BATCH_STATUS = {
  waiting: ["·", () => "czeka"],
  working: ["⏳", (f) => (SCAN_FILE.test(f.file) ? "rozpoznaję nuty…" : "wgrywam…")],
  added: ["✓", (f) => (f.source === "omr" ? "dodano, rozpoznane z pliku" : "dodano")],
  skipped: ["↺", (f) => `już jest jako „${f.title}”`],
  failed: ["✕", (f) => translateError(f.error)],
};
let batchShown = null;      // id of the import in the panel
let batchDismissed = null;  // id the user closed; a finished import doesn't pop up again
let userScrolledBatch = false;  // follow the file being imported until the user scrolls

function renderBatch(job) {
  if (!job || job.id === batchDismissed) return;
  const panel = $("batch-panel");
  const isNew = batchShown !== job.id;
  if (isNew) userScrolledBatch = false;
  batchShown = job.id;
  panel.hidden = false;
  const finished = job.files.filter((f) => !["waiting", "working"].includes(f.status)).length;
  const count = (status) => job.files.filter((f) => f.status === status).length;
  $("batch-title").textContent = job.done
    ? `Paczka gotowa: dodano ${count("added")}, pominięto ${count("skipped")}, błędy ${count("failed")}`
    : `Import paczki: ${finished} z ${job.files.length}`;
  $("batch-bar-fill").style.width = `${(100 * finished) / Math.max(1, job.files.length)}%`;
  const list = $("batch-list");
  const scrolled = list.scrollTop;
  list.innerHTML = "";
  for (const f of job.files) {
    const [icon, note] = BATCH_STATUS[f.status] || ["?", () => f.status];
    const li = document.createElement("li");
    li.className = f.status;
    li.innerHTML = `<span class="batch-icon">${icon}</span><span class="batch-name"></span><span class="batch-note"></span>`;
    li.querySelector(".batch-name").textContent = f.file;
    li.querySelector(".batch-note").textContent = note(f);
    if (f.id) {  // added or already there: open it
      li.classList.add("clickable");
      li.title = "Otwórz";
      li.addEventListener("click", () => { send({ type: "select_song", id: f.id }); closeCatalog(); });
    }
    list.appendChild(li);
  }
  list.scrollTop = scrolled;  // keep the user's place while they look through the list
  const working = list.querySelector(".working");
  if (working && !isNew && !userScrolledBatch) working.scrollIntoView({ block: "nearest" });
  if (!$("catalog").hidden) refreshCatalogSoon();
}

let catalogRefresh = null;
function refreshCatalogSoon() {
  clearTimeout(catalogRefresh);
  catalogRefresh = setTimeout(refreshCatalog, 400);
}

function bindBatch() {
  $("batch-list").addEventListener("wheel", () => { userScrolledBatch = true; });
  $("batch-list").addEventListener("touchmove", () => { userScrolledBatch = true; });
  $("batch-close").addEventListener("click", () => {
    batchDismissed = batchShown;
    $("batch-panel").hidden = true;
  });
}

async function deleteSong(id, title, fromCatalog = false) {
  if (!confirm(`Usunąć „${title}” z biblioteki?`)) return;
  const res = await fetch(`/api/songs/${id}`, { method: "DELETE" }).catch(() => null);
  if (!res || !res.ok) alert("Nie udało się usunąć utworu.");
  else if (fromCatalog) refreshCatalog();
}

function bindSongs() {
  $("song-select").addEventListener("change", (e) => send({ type: "select_song", id: e.target.value || null }));
  $("upload").addEventListener("change", (e) => {
    const file = e.target.files[0];
    e.target.value = "";
    if (file) uploadSong(file);
  });
  $("song-delete").addEventListener("click", () => { if (song) deleteSong(song.id, song.title); });
}

// --- catalog ----------------------------------------------------------------

const LEVELS = [1, 2, 3, 4, 5];
const HANDS_PL = { rh: "prawa ręka", lh: "lewa ręka", both: "obie ręce" };
const ALL = "Wszystko";
const FAVORITES = "★ Ulubione";
let catalog = { items: [], categories: [], recommended: [] };
const SORTS = {
  level: ["od najłatwiejszych", (a, b) => (a.level || 9) - (b.level || 9) || byTitle(a, b)],
  "level-desc": ["od najtrudniejszych", (a, b) => (b.level || 0) - (a.level || 0) || byTitle(a, b)],
  title: ["alfabetycznie", (a, b) => byTitle(a, b) || (a.level || 9) - (b.level || 9)],
};
const byTitle = (a, b) => a.title.localeCompare(b.title, "pl", { numeric: true });
let catFilter = { category: ALL, level: null, hands: null, sort: "level", ...savedCatalogFilter() };

function savedCatalogFilter() {
  try {
    const saved = JSON.parse(localStorage.getItem("catalogFilter") || "{}");
    return saved && typeof saved === "object" ? saved : {};
  } catch (e) {
    return {};
  }
}

function escapeHtml(text) {
  return String(text ?? "").replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
}

async function openCatalog() {
  $("catalog").hidden = false;
  closeSheet();
  await refreshCatalog();
}

function closeCatalog() {
  $("catalog").hidden = true;
}

async function refreshCatalog() {
  try {
    const res = await fetch("/api/catalog");
    if (!res.ok) throw new Error(res.status);
    catalog = await res.json();
  } catch (e) {
    $("cat-list").innerHTML = `<div class="cat-empty">Nie udało się wczytać katalogu (${escapeHtml(e.message)}).</div>`;
    return;
  }
  renderCatalog();
  if (!$("home").hidden && progress) renderHomeCards();  // e.g. after deleting a song from a home card
}

function chipRow(el, options, current, onPick) {
  el.innerHTML = "";
  for (const [value, label] of options) {
    const b = document.createElement("button");
    b.textContent = label;
    b.classList.toggle("on", value === current);
    b.addEventListener("click", () => onPick(value));
    el.appendChild(b);
  }
}

function setCatFilter(change) {
  catFilter = { ...catFilter, ...change };
  localStorage.setItem("catalogFilter", JSON.stringify(catFilter));
  renderCatalog();
}

function catalogMatches(item) {
  const f = catFilter;
  const inCategory = f.category === ALL || item.category === f.category
    || (f.category === FAVORITES && item.favorite);
  return inCategory
    && (f.level == null || item.level === f.level)
    && (f.hands == null || item.hands === f.hands);
}

function levelHtml(level) {
  if (!level) return '<span class="level"><span class="off">poziom ?</span></span>';
  const dots = LEVELS.map((l) => (l <= level ? "●" : '<span class="off">●</span>')).join("");
  return `<span class="level" title="Poziom ${level} z 5">${dots}</span>`;
}

/** Stars count only full runs (whole piece, all its hands); practised fragments just show their best. */
function starsHtml(progress) {
  if (!progress || !progress.passes) return "";
  const best = progress.best;
  if (!best) return `<span class="stars"><span class="best" title="Najlepszy wynik we fragmentach">fragmenty ${progress.best_any}%</span></span>`;
  const stars = best >= 90 ? 3 : best >= 75 ? 2 : best >= 50 ? 1 : 0;
  return `<span class="stars" title="Najlepszy wynik za cały utwór">${"★".repeat(stars)}${"☆".repeat(3 - stars)}`
    + `<span class="best">${best}%</span></span>`;
}

function catalogCard(item, recommended) {
  const card = document.createElement("div");
  card.className = "cat-card";
  card.classList.toggle("current", !!song && song.id === item.song_id);
  card.classList.toggle("recommended", recommended);
  const sub = [item.composer, item.source === "omr" ? "rozpoznane z pliku" : null,
    item.category === "Ćwiczenia" ? null : item.group !== item.category ? item.group : null]
    .filter(Boolean).join(" · ");
  const hands = item.hands ? HANDS_PL[item.hands] : null;
  card.innerHTML = `<button class="cat-open">
    <span class="cat-title">${escapeHtml(item.title)}</span>
    ${sub ? `<span class="cat-sub">${escapeHtml(sub)}</span>` : ""}
    <span class="cat-meta">${levelHtml(item.level)}
      ${hands ? `<span>${hands}</span>` : ""}<span>${item.measures} t.</span>${starsHtml(item.progress)}</span>
  </button>`;
  card.querySelector(".cat-open").addEventListener("click", () => openItem(item));
  const star = document.createElement("button");
  star.className = "cat-star";
  star.classList.toggle("on", !!item.favorite);
  star.textContent = item.favorite ? "★" : "☆";
  star.title = item.favorite ? "Usuń z ulubionych" : "Dodaj do ulubionych";
  star.setAttribute("aria-label", `${star.title}: ${item.title}`);
  star.addEventListener("click", () => toggleFavorite(item));
  card.appendChild(star);
  if (item.kind === "upload") {
    card.classList.add("has-delete");
    const del = document.createElement("button");
    del.className = "cat-delete";
    del.textContent = "✕";
    del.title = "Usuń z biblioteki";
    del.setAttribute("aria-label", `Usuń „${item.title}” z biblioteki`);
    del.addEventListener("click", () => deleteSong(item.id, item.title, true));
    card.appendChild(del);
  }
  return card;
}

/** Open a catalog piece or an upload and go straight to playing it. */
function openItem(item) {
  send(item.kind === "upload" ? { type: "select_song", id: item.id } : { type: "open_catalog", id: item.id });
  closeCatalog();
  closeHome();
}

function rerenderCards() {
  if (!$("catalog").hidden) renderCatalog();
  if (!$("home").hidden) renderHomeCards();
}

async function toggleFavorite(card) {
  // the catalog may have been reloaded since this card was drawn: change the current object
  const item = catalog.items.find((i) => i.id === card.id) || card;
  const favorite = !item.favorite;
  item.favorite = favorite;  // show it at once; the same object backs the "Co dalej" and list cards
  rerenderCards();
  try {
    const res = await fetch(`/api/favorites/${encodeURIComponent(item.id)}`, {
      method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ favorite }),
    });
    if (!res.ok) throw new Error(res.status);
  } catch (e) {
    if (item.favorite === favorite) {  // undo, unless a later tap already changed it
      item.favorite = !favorite;
      rerenderCards();
    }
    alert("Nie udało się zapisać ulubionych. Spróbuj jeszcze raz.");
  }
}

function renderCatalog() {
  const categories = [ALL, FAVORITES, ...catalog.categories];
  if (!categories.includes(catFilter.category)) catFilter.category = ALL;
  chipRow($("cat-categories"), categories.map((c) => [c, c]), catFilter.category,
    (category) => setCatFilter({ category }));
  chipRow($("cat-levels"), [[null, "Każdy poziom"], ...LEVELS.map((l) => [l, `Poziom ${l}`])], catFilter.level,
    (level) => setCatFilter({ level }));
  chipRow($("cat-hands"), [[null, "Każda ręka"], ...Object.entries(HANDS_PL)], catFilter.hands,
    (hands) => setCatFilter({ hands }));
  if (!SORTS[catFilter.sort]) catFilter.sort = "level";
  chipRow($("cat-sort"), Object.entries(SORTS).map(([key, [label]]) => [key, label]), catFilter.sort,
    (sort) => setCatFilter({ sort }));

  const byId = new Map(catalog.items.map((i) => [i.id, i]));
  const recommended = new Set(catalog.recommended);
  const next = $("cat-next");
  next.innerHTML = "";
  if (catFilter.category === ALL && recommended.size) {
    next.innerHTML = '<div class="cat-next-label">Co dalej</div>';
    const grid = document.createElement("div");
    grid.className = "cat-grid";
    for (const id of catalog.recommended) if (byId.has(id)) grid.appendChild(catalogCard(byId.get(id), true));
    next.appendChild(grid);
  }

  const list = $("cat-list");
  list.innerHTML = "";
  const items = catalog.items.filter(catalogMatches).sort(SORTS[catFilter.sort][1]);
  if (!items.length) {
    const empty = {
      Moje: "Nie masz jeszcze własnych utworów. Wgraj plik MusicXML przyciskiem „+ Wgraj”.",
      [FAVORITES]: "Nie masz jeszcze ulubionych. Dotknij ☆ na kafelku utworu, żeby go tu dodać.",
    }[catFilter.category] || "Nic nie pasuje do filtrów.";
    list.innerHTML = `<div class="cat-empty">${empty}</div>`;
    return;
  }
  const groups = new Map();
  for (const item of items) {
    const key = `${item.category} · ${item.group}`;
    if (!groups.has(key)) groups.set(key, { title: item.group, items: [] });
    groups.get(key).items.push(item);
  }
  const order = (key) => catalog.categories.indexOf(key.split(" · ")[0]);
  for (const key of [...groups.keys()].sort((a, b) => order(a) - order(b))) {
    const g = groups.get(key);
    const h = document.createElement("div");
    h.className = "cat-group";
    h.textContent = `${g.title} (${g.items.length})`;
    const grid = document.createElement("div");
    grid.className = "cat-grid";
    g.items.forEach((item) => grid.appendChild(catalogCard(item, false)));
    list.append(h, grid);
  }
}

function bindCatalog() {
  $("catalog-open").addEventListener("click", openCatalog);
  $("song-catalog").addEventListener("click", openCatalog);
  $("m-catalog").addEventListener("click", openCatalog);
  $("catalog-close").addEventListener("click", closeCatalog);
  document.addEventListener("keydown", (e) => { if (e.key === "Escape" && !$("catalog").hidden) closeCatalog(); });
  $("cat-upload-input").addEventListener("change", async (e) => {
    const file = e.target.files[0];
    e.target.value = "";
    if (file && await uploadSong(file)) closeCatalog();
  });
}

// --- sheet music --------------------------------------------------------------

const PHONE_QUERY = window.matchMedia("(max-width: 760px), (max-height: 500px)");  // same as style.css
const isPhone = () => PHONE_QUERY.matches;
const PX_PER_STAFF = 100;  // rough height of one staff incl. ledger-line room, at zoom 1
const PX_PER_NAME_ROW = 35; // extra room for the note names under each staff

/** Desktop: page layout. Phone: one horizontal line scaled to the height left between tiles and keyboard. */
function osmdZoom() {
  if (!isPhone()) return 1.0;
  const staves = (osmd.Sheet && osmd.Sheet.Staves && osmd.Sheet.Staves.length) || 1;
  const height = $("sheet-wrap").clientHeight - 16;
  const perStaff = PX_PER_STAFF + (showNoteNames ? PX_PER_NAME_ROW : 0);
  return Math.min(1.1, Math.max(0.45, height / (staves * perStaff + 30)));
}

let loadToken = 0;

function showSheetMessage(text) {
  $("sheet").innerHTML = "";
  $("measure-layer").innerHTML = "";
  $("name-layer").innerHTML = "";
  $("sheet-empty").textContent = text;
  $("sheet-empty").hidden = false;
}

async function loadScore(s) {
  const token = ++loadToken;  // a newer call makes this one stale
  loadedSongId = s ? s.id : null;
  selectionAnchor = null;
  $("measure-layer").innerHTML = "";
  $("name-layer").innerHTML = "";
  if (!s) { showSheetMessage("Wybierz albo wgraj utwór (MusicXML)."); return; }
  $("sheet-empty").hidden = true;
  if (!osmd) {
    osmd = new opensheetmusicdisplay.OpenSheetMusicDisplay($("sheet"), {
      autoResize: false,
      backend: "svg",
      drawTitle: true,
      drawPartNames: false,
      drawingParameters: "compacttight",
    });
  }
  try {
    const res = await fetch(`/api/songs/${s.id}/score`);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const xml = await res.text();
    if (token !== loadToken) return;
    osmd.setOptions({ autoBeam: !!s.catalog_id });  // catalog pieces are written without beams
    await osmd.load(xml);
    if (token !== loadToken) return;
    renderScore();
  } catch (e) {
    if (token !== loadToken) return;
    console.error(e);
    loadedSongId = null;  // let the next state message retry
    showSheetMessage(`Nie udało się wyświetlić nut: ${e.message}`);
  }
}

function renderScore() {
  if (!osmd || !loadedSongId) return;
  const phone = isPhone();
  osmd.setOptions({ renderSingleHorizontalStaffline: phone, drawTitle: !phone, drawComposer: !phone });
  osmd.zoom = osmdZoom();
  layoutWithNames(1);
  buildMeasureLayer();
  buildNoteIndex();
  repaintMarks();
  scrollToMeasure(currentMeasure ?? (song && song.selection ? song.selection.start : 0), false);
}

/** Keep the measure being played in view, a bit left of centre so upcoming bars show. */
function scrollToMeasure(index, smooth = true) {
  if (index == null) return;
  const box = document.querySelector(`.measure-box[data-index="${index}"]`);
  const wrap = $("sheet-wrap");
  if (!box) return;
  const left = box.offsetLeft - wrap.clientWidth * 0.25;
  const top = box.offsetTop - wrap.clientHeight * 0.25;
  wrap.scrollTo({ left: Math.max(0, left), top: isPhone() ? wrap.scrollTop : Math.max(0, top),
                  behavior: smooth ? "smooth" : "auto" });
}

/** Transparent, clickable boxes over each measure (spanning all staves of its system). */
function buildMeasureLayer() {
  const layer = $("measure-layer");
  layer.innerHTML = "";
  const svg = $("sheet").querySelector("svg");
  if (!svg) return;
  const wrapEl = layer.parentElement;
  const wrap = wrapEl.getBoundingClientRect();
  const svgBox = svg.getBoundingClientRect();
  // Boxes are positioned in the scrolled content, so undo the current scroll offset.
  const offX = svgBox.left - wrap.left + wrapEl.scrollLeft;
  const offY = svgBox.top - wrap.top + wrapEl.scrollTop;
  const scale = OSMD_UNIT_PX * osmd.zoom;
  osmd.GraphicSheet.MeasureList.forEach((staves, index) => {
    const present = staves.filter(Boolean);
    if (!present.length) return;
    const first = present[0].PositionAndShape;
    const last = present[present.length - 1].PositionAndShape;
    // Staff lines span 4 units below the staff origin; a fixed margin keeps all boxes the same height.
    const top = first.AbsolutePosition.y - STAFF_MARGIN;
    const bottom = last.AbsolutePosition.y + STAFF_HEIGHT + STAFF_MARGIN;
    const box = document.createElement("div");
    box.className = "measure-box";
    box.dataset.index = index;
    box.style.left = `${offX + (first.AbsolutePosition.x + first.BorderLeft) * scale}px`;
    box.style.top = `${offY + top * scale}px`;
    box.style.width = `${(first.BorderRight - first.BorderLeft) * scale}px`;
    box.style.height = `${(bottom - top) * scale}px`;
    box.addEventListener("click", () => onMeasureTap(index));
    layer.appendChild(box);
  });
  const line = document.createElement("div");
  line.id = "play-line";
  line.hidden = true;
  layer.appendChild(line);
  buildTimeMaps(offX, offY, scale);
  renderSelection();
}

/** First tap anchors a range, second tap closes it; a tap after that starts a new range. */
function onMeasureTap(index) {
  if (!song) return;
  if (selectionAnchor === null) {
    selectionAnchor = index;
    send({ type: "set_selection", selection: { start: index, end: index } });
  } else {
    send({ type: "set_selection", selection: { start: selectionAnchor, end: index } });
    selectionAnchor = null;
  }
}

function renderSelection() {
  const sel = song && song.selection;
  document.querySelectorAll(".measure-box").forEach((box) => {
    const i = Number(box.dataset.index);
    box.classList.toggle("selected", !!sel && i >= sel.start && i <= sel.end);
    box.classList.toggle("anchor", selectionAnchor === i);
    box.classList.toggle("current", currentMeasure === i);
  });
  $("selection-clear").hidden = !sel;
  if (!song) $("selection-info").textContent = "";
  else if (selectionAnchor !== null) $("selection-info").textContent = `Początek: takt ${selectionAnchor + 1}. Dotknij taktu końcowego.`;
  else if (sel) $("selection-info").textContent = sel.start === sel.end
    ? `Ćwiczysz takt ${sel.start + 1}.`
    : `Ćwiczysz takty ${sel.start + 1}–${sel.end + 1}.`;
  else $("selection-info").textContent = "Dotknij taktu, żeby zacząć zaznaczanie fragmentu.";
  renderTiles();
}

function bindSheet() {
  $("selection-clear").addEventListener("click", () => {
    selectionAnchor = null;
    send({ type: "set_selection", selection: null });
  });
  let resizeTimer = null;
  let lastWidth = window.innerWidth;
  window.addEventListener("resize", () => {
    if (window.innerWidth === lastWidth) return;  // ignore mobile toolbar height changes
    lastWidth = window.innerWidth;
    if (!isPhone()) closeSheet();
    clearTimeout(resizeTimer);
    resizeTimer = setTimeout(renderScore, 250);
  });
  // The phone layout also switches on height (landscape phones), which the width check above misses.
  PHONE_QUERY.addEventListener("change", () => {
    if (!isPhone()) closeSheet();
    clearTimeout(resizeTimer);
    resizeTimer = setTimeout(renderScore, 250);
  });
}


// --- practice ---------------------------------------------------------------

const RESULT_CLASSES = ["res-ok", "res-early", "res-late", "res-wrong", "res-missed", "res-retry", "res-next"];
let practice = { phase: "off", expected: [], marks: {}, pass: 0, history: [], settings: {} };
let noteIndex = new Map();   // "measure:offset:midi" -> notehead SVG elements
let shownPass = 0;
let shownMarks = new Map();  // note id -> result, for the pass on screen
let currentMeasure = null;
let nextIds = [];            // wait mode: notes to play now
let hintKeys = [];

const noteKey = (measure, offsetQuarters, midi) => `${measure}:${Math.round(offsetQuarters * 1000)}:${midi}`;

/** Map every drawn notehead to (measure, position in quarters, MIDI pitch), the same key the server uses. */
function buildNoteIndex() {
  noteIndex = new Map();
  if (!osmd || !osmd.GraphicSheet) return;
  osmd.GraphicSheet.MeasureList.forEach((staves, m) => {
    for (const gm of staves) {
      if (!gm) continue;
      for (const se of gm.staffEntries) {
        const offset = se.relInMeasureTimestamp.RealValue * 4;
        for (const gve of se.graphicalVoiceEntries) {
          for (const gn of gve.notes) {
            const sn = gn.sourceNote;
            if (!sn || sn.isRest() || sn.halfTone === undefined) continue;
            let els = [];
            try { els = gn.getNoteheadSVGs() || []; } catch (e) { /* not drawn */ }
            if (!els.length) { const g = gn.getSVGGElement && gn.getSVGGElement(); if (g) els = [g]; }
            const key = noteKey(m, offset, sn.halfTone + 12);
            noteIndex.set(key, (noteIndex.get(key) || []).concat(els));
          }
        }
      }
    }
  });
}

// --- note names under the staff ---------------------------------------------------

const NAME_LINE_UNITS = 1.4;  // OSMD units one line of names takes (13px font at 10px per unit)
const STEP_NAMES = { 0: "C", 2: "D", 4: "E", 5: "F", 7: "G", 9: "A", 11: "H" };  // Polish: H, not B
const ALTER_SIGNS = { 1: "♯", 2: "𝄪", "-1": "♭", "-2": "𝄫" };
let showNoteNames = localStorage.getItem("noteNames") === "1";

/** Name of the written note in Polish usage: B natural is H, B flat is B; other flats/sharps get a sign. */
function writtenNoteName(sourceNote) {
  const step = sourceNote.Pitch.FundamentalNote;  // semitone of the letter: C=0 … B=11
  let alter = (((sourceNote.halfTone - step) % 12) + 12) % 12;
  if (alter > 6) alter -= 12;
  if (step === 11 && alter === -1) return "B♭";  // the Polish "B": spelled out so it isn't read as H
  if (alter !== 0 && !ALTER_SIGNS[alter]) return `${STEP_NAMES[step] || "?"}?`;  // quarter tones etc.: don't pretend
  return (STEP_NAMES[step] || "?") + (ALTER_SIGNS[alter] || "");
}

function isTieContinuation(sourceNote) {
  const tie = sourceNote.NoteTie;
  return !!tie && tie.StartNote !== sourceNote;
}

/** Top of the name row for one staff line: under its lowest drawn element (ledger notes, stems, beams). */
function nameRowTop(staffLine, offY, scale) {
  const y = staffLine.PositionAndShape.AbsolutePosition.y;
  let lowest = STAFF_HEIGHT;
  try {
    for (const v of staffLine.BottomLine || []) if (Number.isFinite(v)) lowest = Math.max(lowest, v);
  } catch (e) { /* no skyline: just below the staff */ }
  return offY + (y + lowest + 0.5) * scale;
}

/** Render the score; with names on, staves and systems get room for the tallest name stack. */
function layoutWithNames(lines) {
  const gap = showNoteNames ? lines * NAME_LINE_UNITS + 1.5 : 1;  // 1 = OSMD's compact default
  osmd.EngravingRules.MinSkyBottomDistBetweenStaves = gap;
  osmd.EngravingRules.MinSkyBottomDistBetweenSystems = gap;
  osmd.render();
  const needed = drawNoteNames();
  if (needed > lines) layoutWithNames(needed);  // chords taller than one line: once more, with room
}

/** Label every struck note below its staff; a chord gets one stacked label, highest note on top.
 *  Returns the most lines any label has. */
function drawNoteNames() {
  const layer = $("name-layer");
  layer.innerHTML = "";
  if (!showNoteNames || !osmd || !osmd.GraphicSheet) return 0;
  const wrapEl = $("sheet-wrap");
  const wrap = wrapEl.getBoundingClientRect();
  const svg = $("sheet").querySelector("svg");
  if (!svg) return 0;
  const offY = svg.getBoundingClientRect().top - wrap.top + wrapEl.scrollTop;
  const scale = OSMD_UNIT_PX * osmd.zoom;
  const fontSize = Math.max(9, Math.round(13 * osmd.zoom));
  let maxLines = 1;
  const tops = new Map();  // staff line -> top of its name row
  for (const staves of osmd.GraphicSheet.MeasureList) {
    for (const gm of staves) {
      if (!gm) continue;
      if (!tops.has(gm.ParentStaffLine)) tops.set(gm.ParentStaffLine, nameRowTop(gm.ParentStaffLine, offY, scale));
      for (const se of gm.staffEntries) {  // one staff entry = everything struck at one moment on this staff
        const notes = [];
        let xSum = 0;
        for (const gve of se.graphicalVoiceEntries) {
          for (const gn of gve.notes) {
            const sn = gn.sourceNote;
            if (!sn || sn.isRest() || sn.halfTone === undefined || isTieContinuation(sn)) continue;
            let heads = [];
            try { heads = gn.getNoteheadSVGs() || []; } catch (e) { /* not drawn */ }
            if (!heads.length) continue;
            const box = heads[0].getBoundingClientRect();
            xSum += box.left + box.width / 2 - wrap.left + wrapEl.scrollLeft;
            notes.push({ halfTone: sn.halfTone, name: writtenNoteName(sn) });
          }
        }
        if (!notes.length) continue;
        // one line per key to press: an octave reads "C" over "C", a unison of two voices once
        const lines = [...new Map(notes.map((n) => [n.halfTone, n])).values()]
          .sort((a, b) => b.halfTone - a.halfTone).map((n) => n.name);
        const label = document.createElement("div");
        label.className = "note-name";
        label.style.left = `${xSum / notes.length}px`;
        label.style.top = `${tops.get(gm.ParentStaffLine)}px`;
        label.style.fontSize = `${fontSize}px`;
        label.textContent = lines.join("\n");
        layer.appendChild(label);
        maxLines = Math.max(maxLines, lines.length);
      }
    }
  }
  return maxLines;
}

function bindNoteNames() {
  const box = $("note-names");
  box.checked = showNoteNames;
  document.body.classList.toggle("note-names", showNoteNames);
  box.addEventListener("change", () => {
    showNoteNames = box.checked;
    localStorage.setItem("noteNames", showNoteNames ? "1" : "0");
    document.body.classList.toggle("note-names", showNoteNames);
    renderScore();  // spacing between staves changes too
  });
}

function noteElements(id) {
  const n = practice.expected.find((e) => e.id === id);
  return n ? noteIndex.get(noteKey(n.measure, n.offset, n.midi)) || [] : [];
}

function paintNote(id, result) {
  for (const el of noteElements(id)) {
    el.classList.remove(...RESULT_CLASSES);
    if (result) el.classList.add(`res-${result}`);
  }
}

/** Wait mode: highlight the notes (and keys) to play now, unless they already carry a result. */
function showNext(next) {
  for (const id of nextIds) {
    if (!shownMarks.has(id)) paintNote(id, null);
  }
  hintKeys.forEach((m) => keyEls.get(m) && keyEls.get(m).classList.remove("hint"));
  nextIds = next ? next.ids : [];
  hintKeys = next ? next.midi : [];
  for (const id of nextIds) if (!shownMarks.has(id)) paintNote(id, "next");
  hintKeys.forEach((m) => keyEls.get(m) && keyEls.get(m).classList.add("hint"));
  if (next && next.measure != null) setCurrentMeasure(next.measure);
}

function onNext(msg) {
  showPass(msg.pass);
  showNext(msg);
  renderPracticeStatus();
}

/** Strip every result colour from the score; works even after the expected-note list was replaced. */
function clearMarks() {
  const selector = RESULT_CLASSES.map((c) => `#sheet .${c}`).join(",");
  document.querySelectorAll(selector).forEach((el) => el.classList.remove(...RESULT_CLASSES));
  shownMarks = new Map();
  nextIds = [];
}

/** A new pass starts from a clean, all-black score. */
function showPass(number) {
  if (number <= shownPass) return;
  shownPass = number;
  for (const id of shownMarks.keys()) paintNote(id, null);
  shownMarks = new Map();
}

function applyMark(msg) {
  showPass(msg.pass);
  if (msg.midi != null) flashKey(msg.midi, msg.result);
  if (msg.pass !== shownPass) return;  // a late result of the previous pass: the score is already clean
  shownMarks.set(msg.id, msg.result);
  paintNote(msg.id, msg.result);
}

function repaintMarks() {
  for (const [id, result] of shownMarks) paintNote(id, result);
  for (const id of nextIds) if (!shownMarks.has(id)) paintNote(id, "next");
}

function flashKey(midi, result) {
  const el = keyEls.get(midi);
  if (!el) return;
  const cls = `result-${result}`;
  el.classList.add(cls);
  setTimeout(() => el.classList.remove(cls), 350);
}

function setCurrentMeasure(index) {
  if (index === currentMeasure) return;
  currentMeasure = index;
  document.querySelectorAll(".measure-box").forEach((b) =>
    b.classList.toggle("current", Number(b.dataset.index) === index));
  scrollToMeasure(index);
}

function practiceActive() {
  return ["waiting", "countin", "running"].includes(practice.phase);
}

function renderPracticeStatus(extra) {
  const texts = {
    off: "", done: "Koniec.", waiting: "Start…", countin: "Odliczanie…",
    running: practice.settings.mode === "wait"
      ? `Przebieg ${shownPass + 1} · zagraj: ${hintKeys.map(noteName).join(" ")}`
      : `Przebieg ${shownPass + 1}${currentMeasure != null ? ` · takt ${currentMeasure + 1}` : ""}`,
  };
  const notice = practiceNotice && Date.now() < practiceNotice.until ? practiceNotice.text : null;
  $("practice-status").textContent = extra || notice || texts[practice.phase] || "";
  const btn = $("practice-toggle");
  btn.textContent = practiceActive() ? "Stop" : "Ćwicz";
  btn.classList.toggle("running", practiceActive());
  renderTiles();
}

function statsHtml(s) {
  const head = `<span class="score">${s.score}%</span><span class="ok">${s.ok} dobrze</span> · `;
  if (s.retry || (s.early + s.late + s.missed === 0 && s.extra)) {  // wait mode
    return head + `<span class="timing">${s.retry || 0} poprawione</span> · <span class="bad">${s.extra} złych naciśnięć</span>`;
  }
  return head + `<span class="timing">${s.early + s.late} nierówno</span> · ` +
    `<span class="bad">${s.wrong + s.missed} błędów</span>` + (s.extra ? ` · ${s.extra} dodatkowe` : "");
}

function renderHistory() {
  const box = $("pass-history");
  box.innerHTML = "";
  for (const h of practice.history.slice(0, 10)) {
    const li = document.createElement("li");
    const tempo = h.bpm ? `${Math.round(h.bpm)} BPM` : "czekaj";
    li.textContent = `${h.score}% · takty ${h.range[0] + 1}–${h.range[1] + 1} · ${tempo} · ${h.at.slice(11, 16)}`;
    box.appendChild(li);
  }
}

let lastStatePhase = null;
let practiceNotice = null;  // {text, until}: shown in the status line for a few seconds

function showPracticeNotice(text) {
  practiceNotice = { text, until: Date.now() + PRACTICE_NOTICE_MS };
  renderPracticeStatus();
  setTimeout(() => renderPracticeStatus(), PRACTICE_NOTICE_MS + 50);
}

function applyPractice(p, songChanged) {
  const restarted = p.run !== practice.run;  // every start, including restarts with new settings
  // ticks also update practice.phase, so compare with the last *state* message, not with that
  const finishedNow = p.phase === "done" && lastStatePhase !== "done" && !restarted;
  lastStatePhase = p.phase;
  practice = p;
  if (finishedNow) {  // the whole run is over: back to its first bar, results stay on the notes
    const start = p.range ? p.range[0] : 0;
    setCurrentMeasure(null);
    scrollToMeasure(start);
  }
  if (practiceActive()) {
    $("mode").value = p.settings.mode;
    $("hands").value = p.settings.hands;
    $("loop").checked = p.settings.loop;
    $("tolerance").value = p.settings.tolerance_ms;
    $("tolerance-value").textContent = `${p.settings.tolerance_ms} ms`;
  }
  if (restarted || songChanged || p.phase === "off") {
    clearMarks();
    shownPass = p.pass || 0;
    if (p.phase === "off") setCurrentMeasure(null);
    stopPlayLine();
  }
  renderModeControls();
  for (const [id, result] of Object.entries(p.marks || {})) {
    if ((p.pass || 0) === shownPass && !shownMarks.has(Number(id))) {
      shownMarks.set(Number(id), result);
      paintNote(Number(id), result);
    }
  }
  showNext(p.next);
  if (songChanged) lastScore = null;
  if (p.history.length) {
    $("pass-result").innerHTML = statsHtml(p.history[0]);
    if (!songChanged || p.history[0].song_id === (song && song.id)) lastScore = p.history[0].score;
  }
  renderHistory();
  renderPracticeStatus();
}

function renderModeControls() {
  const wait = $("mode").value === "wait";
  $("tolerance-row").classList.toggle("disabled", wait);
  $("tolerance").disabled = wait;
}

function practiceSettings() {
  return {
    mode: $("mode").value,
    hands: $("hands").value,
    loop: $("loop").checked,
    tolerance_ms: Number($("tolerance").value),
  };
}

// --- listen (the synth plays the score) ------------------------------------------

let playing = false;

function renderListen() {
  const btn = $("listen-toggle");
  btn.textContent = playing ? "Stop" : "Posłuchaj";
  btn.classList.toggle("running", playing);
  btn.disabled = $("practice-toggle").disabled;
  $("m-listen").textContent = playing ? "■ stop" : "▶ posłuchaj";
  $("m-listen").disabled = btn.disabled;
}

function toggleListen() {
  send(playing ? { type: "play_stop" } : { type: "play_start", hands: $("hands").value });
}

function onPlayPos(msg) {
  setCurrentMeasure(msg.measure);
}

function bindPractice() {
  $("listen-toggle").addEventListener("click", toggleListen);
  $("practice-toggle").addEventListener("click", () => {
    if (practiceActive()) send({ type: "practice_stop" });
    else send({ type: "practice_start", ...practiceSettings() });
  });
  $("tolerance").addEventListener("input", () => {
    $("tolerance-value").textContent = `${$("tolerance").value} ms`;
  });
  $("mode").addEventListener("change", renderModeControls);
  ["mode", "tolerance", "hands", "loop"].forEach((id) => $(id).addEventListener("change", () => {
    if (practiceActive()) send({ type: "practice_start", ...practiceSettings() });  // restart with new settings
  }));
}

function onTick(msg) {
  flashBeat(msg.beat);
  if (msg.phase) practice.phase = msg.phase;
  if (msg.pass != null) showPass(msg.pass);
  if (msg.measure != null) setCurrentMeasure(msg.measure);
  if (msg.measure != null && msg.offset != null && msg.qs) {
    const beatQ = msg.bpm ? 60 / msg.bpm / msg.qs : 1;
    playAnchor = { measure: msg.measure, offset: msg.offset, qs: msg.qs, beatQ, at: tickLocalTime(msg.t) };
    startPlayLine();
  } else {
    stopPlayLine();
  }
  renderPracticeStatus();
}

// --- play line: where in the bar the metronome is, moved smoothly between ticks -------------

const PLAY_LINE_MAX_COAST_BEATS = 1.5;  // ticks stopped coming (bridge gone): hide the line
let playAnchor = null;  // last tick: measure, quarters into it, seconds per quarter, beat in quarters, local time
let measureTimeMaps = [];  // per measure: {top, height, points: [[quarters, x px], …]} sorted
let playLineFrame = null;

/** Note spacing isn't proportional to time, so map time to x through the measure's own note positions. */
function buildTimeMaps(offX, offY, scale) {
  measureTimeMaps = [];
  osmd.GraphicSheet.MeasureList.forEach((staves, index) => {
    const present = staves.filter(Boolean);
    if (!present.length) return;
    const first = present[0];
    const box = first.PositionAndShape;
    const left = offX + (box.AbsolutePosition.x + box.BorderLeft) * scale;
    const right = offX + (box.AbsolutePosition.x + box.BorderRight) * scale;
    const xs = new Map();
    for (const gm of present) {
      for (const se of gm.staffEntries) {
        // grace notes share their main note's time but sit left of it
        if (se.graphicalVoiceEntries.every((g) => g.parentVoiceEntry && g.parentVoiceEntry.IsGrace)) continue;
        const q = se.relInMeasureTimestamp.RealValue * 4;
        const x = offX + se.PositionAndShape.AbsolutePosition.x * scale;
        if (!xs.has(q) || x < xs.get(q)) xs.set(q, x);
      }
    }
    const length = first.parentSourceMeasure.Duration.RealValue * 4;
    const points = [...xs.entries()].sort((a, b) => a[0] - b[0]);
    if (!points.length || points[0][0] > 0) points.unshift([0, points.length ? Math.min(points[0][1], left + 12 * scale) : left]);
    const top = offY + (box.AbsolutePosition.y - STAFF_MARGIN) * scale;
    const last = present[present.length - 1].PositionAndShape;
    const bottom = offY + (last.AbsolutePosition.y + STAFF_HEIGHT + STAFF_MARGIN) * scale;
    measureTimeMaps[index] = { top, height: bottom - top, length, points, right };
  });
  // A bar ends where the next one's downbeat is drawn, so the line glides over the barline
  // instead of jumping; only the last bar of a system runs to its right edge.
  measureTimeMaps.forEach((map, index) => {
    if (!map) return;
    const next = measureTimeMaps[index + 1];
    const sameSystem = next && Math.abs(next.top - map.top) < 1 && next.points[0][1] > map.points[map.points.length - 1][1];
    map.points.push([map.length, sameSystem ? next.points[0][1] : map.right]);
  });
}

function timeToX(points, q) {
  q = Math.max(0, q);
  for (let i = 1; i < points.length; i++) {
    const [q0, x0] = points[i - 1], [q1, x1] = points[i];
    if (q <= q1) return q1 > q0 ? x0 + ((q - q0) / (q1 - q0)) * (x1 - x0) : x1;
  }
  return points[points.length - 1][1];
}

function startPlayLine() {
  if (playLineFrame == null) playLineFrame = requestAnimationFrame(drawPlayLine);
}

/**
 * When a tick sounded, in this page's clock. Ticks arrive with varying network delay; the
 * smallest (arrival - bridge time) seen is the truest offset, so timing by it keeps the line
 * steady instead of snapping with every late tick. The slow creep follows clock drift.
 */
let tickClockOffset = null;
function tickLocalTime(bridgeSeconds) {
  const now = performance.now();
  if (bridgeSeconds == null) return now;
  const sample = now - bridgeSeconds * 1000;
  const fresh = tickClockOffset == null || Math.abs(sample - tickClockOffset) > 1000;  // e.g. a restarted bridge
  tickClockOffset = fresh ? sample : Math.min(sample, tickClockOffset + 1);
  return bridgeSeconds * 1000 + tickClockOffset;
}

function stopPlayLine() {
  playAnchor = null;
  const line = $("play-line");
  if (line) line.hidden = true;
}

function drawPlayLine() {
  playLineFrame = null;
  const line = $("play-line");
  // a tick only carries a measure once the count-in is over, so the anchor alone says "running"
  const timed = practiceActive() && practice.settings && practice.settings.mode !== "wait";
  const coast = playAnchor ? (performance.now() - playAnchor.at) / 1000 / playAnchor.qs : 0;
  if (!playAnchor || !line || !timed || coast > PLAY_LINE_MAX_COAST_BEATS * playAnchor.beatQ) {
    stopPlayLine();
    return;
  }
  let measure = playAnchor.measure;
  let q = playAnchor.offset + coast;
  const sel = song && song.selection;
  const lastMeasure = sel ? sel.end : measureTimeMaps.length - 1;
  while (measureTimeMaps[measure] && q >= measureTimeMaps[measure].length && measure < lastMeasure) {
    q -= measureTimeMaps[measure].length;  // the next tick hasn't come yet: carry on into the next bar
    measure += 1;
  }
  const map = measureTimeMaps[measure];
  if (!map) { line.hidden = true; return; }
  line.hidden = q < 0;  // the beats of a pickup bar before its first note
  line.style.height = `${map.height}px`;
  line.style.transform = `translate(${timeToX(map.points, Math.min(q, map.length))}px, ${map.top}px)`;
  playLineFrame = requestAnimationFrame(drawPlayLine);
}

function onPassDone(msg) {
  $("pass-result").innerHTML = statsHtml(msg.stats);
  lastScore = msg.stats.score;
  if (msg.entry) {
    practice.history.unshift(msg.entry);
    renderHistory();
  }
}


// --- phone tiles --------------------------------------------------------------

const TILE_BPM_STEP = 5;
let lastScore = null;
let connected = false;

function openSheet(name) {
  document.querySelectorAll("main .panel").forEach((p) => p.classList.toggle("open", p.dataset.sheet === name));
  document.body.classList.add("sheet-open");
}

function closeSheet() {
  document.body.classList.remove("sheet-open");
  document.querySelectorAll("main .panel").forEach((p) => p.classList.remove("open"));
}

/** Mirror the state of the full panels onto the compact tiles. */
function renderTiles() {
  $("m-conn").classList.toggle("ok", connected);
  $("m-song").textContent = song ? song.title : "— wybierz —";
  $("m-bpm").textContent = Math.round(metronome.bpm);
  $("m-metro-state").textContent = metronome.running ? "■" : "▶";
  $("m-metro").classList.toggle("active", metronome.running);
  $("m-mode-value").textContent = $("mode").value === "wait" ? "czekaj" : "w tempie";
  $("m-practice-value").textContent = practiceActive() ? "Stop" : "Ćwicz";
  $("m-practice").classList.toggle("running", practiceActive());
  $("m-practice").disabled = $("practice-toggle").disabled;
  $("m-status").textContent = $("practice-status").textContent || $("selection-info").textContent;
  $("m-clear").hidden = !(song && song.selection) || practiceActive();
  $("m-score").textContent = lastScore != null ? `${lastScore}%` : "";
}

function flashTileBeat(beat) {
  const tile = $("m-metro");
  tile.classList.add("beat");
  tile.classList.toggle("accent", beat === 0);
  setTimeout(() => tile.classList.remove("beat", "accent"), 120);
}

function bindTiles() {
  document.querySelectorAll("[data-open]").forEach((el) =>
    el.addEventListener("click", () => openSheet(el.dataset.open)));
  $("sheet-backdrop").addEventListener("click", closeSheet);
  $("sheet-close").addEventListener("click", closeSheet);
  const stepBpm = (delta) => {
    $("bpm").value = Math.min(300, Math.max(20, Number($("bpm").value) + delta));
    sendMetronomeConfig();
  };
  $("m-bpm-down").addEventListener("click", () => stepBpm(-TILE_BPM_STEP));
  $("m-bpm-up").addEventListener("click", () => stepBpm(TILE_BPM_STEP));
  $("m-metro").addEventListener("click", () => $("metro-toggle").click());
  $("m-practice").addEventListener("click", () => $("practice-toggle").click());
  $("m-clear").addEventListener("click", () => $("selection-clear").click());
  $("m-listen").addEventListener("click", toggleListen);
  $("m-mode").addEventListener("click", () => {
    $("mode").value = $("mode").value === "wait" ? "timed" : "wait";
    $("mode").dispatchEvent(new Event("change"));  // same path as the full panel (restarts a running exercise)
    renderTiles();
  });
}

// --- start screen ------------------------------------------------------------------

const DAY_NAMES = ["Pn", "Wt", "Śr", "Cz", "Pt", "So", "Nd"];
const HOME_REFRESH_MS = 30000;  // practice minutes grow while the keyboard is played
let progress = null;
let homeTimer = null;

const minutes = (seconds) => Math.floor((seconds || 0) / 60);

function showHome() {
  $("home").hidden = false;
  closeSheet();
  refreshHome();
  clearInterval(homeTimer);
  homeTimer = setInterval(refreshHome, HOME_REFRESH_MS);
}

function closeHome() {
  $("home").hidden = true;
  clearInterval(homeTimer);
  homeTimer = null;
}

async function refreshHome() {
  try {
    const [p, c] = await Promise.all([fetch("/api/progress"), fetch("/api/catalog")]);
    if (!p.ok || !c.ok) throw new Error(p.ok ? c.status : p.status);
    progress = await p.json();
    catalog = await c.json();
  } catch (e) {
    $("plan-msg").textContent = `Nie udało się wczytać postępu (${e.message}).`;
    return;
  }
  renderPlan();
  rerenderCards();  // the catalog screen may be open on top, showing the replaced objects
  renderStats();
  renderContinue();
}

/** Today's bar and the chart measure against the daily goal, else the days-per-week minimum. */
function dayGoalSeconds(goals) {
  if (goals.daily_minutes) return goals.daily_minutes * 60;
  if (goals.weekly_days) return goals.weekly_days.min_minutes * 60;
  return null;
}

/** A week dot turns green on the same threshold the server uses to count "days practised". */
function weekDotSeconds(goals) {
  return goals.weekly_days ? goals.weekly_days.min_minutes * 60 : dayGoalSeconds(goals);
}

function renderPlan() {
  const { today, week, goals } = progress;
  const dayGoal = dayGoalSeconds(goals);
  $("plan-today").textContent = minutes(today.seconds);
  $("plan-today-goal").textContent = goals.daily_minutes ? `/ ${goals.daily_minutes} min dziś` : "min dziś";
  const share = dayGoal ? Math.min(1, today.seconds / dayGoal) : 0;
  $("plan-today-bar").style.width = `${share * 100}%`;
  $("plan-today-bar").classList.toggle("met", share >= 1);
  $("plan-today-bar").parentElement.hidden = !dayGoal;

  const todayIso = today.date;
  const dotGoal = weekDotSeconds(goals);
  $("plan-week").innerHTML = week.map((d, i) => {
    const cls = dotGoal && d.seconds >= dotGoal ? "met" : d.seconds >= 60 ? "some" : "";
    return `<div class="day${d.date === todayIso ? " today" : ""}" title="${d.date}: ${minutes(d.seconds)} min">`
      + `<span class="dot ${cls}">${d.seconds >= 60 ? minutes(d.seconds) : ""}</span>${DAY_NAMES[i]}</div>`;
  }).join("");

  const lines = [];
  if (goals.weekly_days) {
    const { days, min_minutes } = goals.weekly_days;
    lines.push([`Dni w tym tygodniu (po ${min_minutes} min)`, `${progress.week_days} z ${days}`, progress.week_days >= days]);
  }
  if (goals.weekly_minutes) {
    lines.push(["Minuty w tym tygodniu", `${minutes(progress.week_seconds)} z ${goals.weekly_minutes}`,
                minutes(progress.week_seconds) >= goals.weekly_minutes]);
  }
  if (progress.streak) lines.push(["Seria", `${progress.streak} ${progress.streak === 1 ? "dzień" : "dni"} z rzędu`, false]);
  $("plan-goals").innerHTML = lines.map(([label, value, done]) =>
    `<li><span>${label}</span><span class="${done ? "done" : ""}">${value}${done ? " ✓" : ""}</span></li>`).join("");

  const [text, cls] = planMessage();
  $("plan-msg").textContent = text;
  $("plan-msg").className = `plan-msg ${cls}`;
}

/** One line that says where you stand: done, how much is left, or that the week is slipping. */
function planMessage() {
  const { today, goals, week } = progress;
  if (!goals.daily_minutes && !goals.weekly_days && !goals.weekly_minutes) {
    return ["Ustaw cel, a będę pilnować, ile ćwiczysz.", ""];
  }
  if (goals.daily_minutes) {
    const left = goals.daily_minutes - minutes(today.seconds);
    if (left > 0) return [`Do dzisiejszego celu brakuje ${left} min.`, "behind"];
  }  // today's done: still say if the week is slipping
  const daysLeft = 7 - week.findIndex((d) => d.date === today.date);  // including today
  if (goals.weekly_days) {
    const missing = goals.weekly_days.days - progress.week_days;
    if (missing > 0) {
      return missing >= daysLeft
        ? [`Zostały ${daysLeft} dni tygodnia, a brakuje ${missing} dni ćwiczeń — dziś trzeba zagrać.`, "behind"]
        : [`W tym tygodniu brakuje jeszcze ${missing} ${missing === 1 ? "dnia" : "dni"} ćwiczeń.`, "behind"];
    }
  }
  if (goals.weekly_minutes) {
    const left = goals.weekly_minutes - minutes(progress.week_seconds);
    if (left > 0) return [`Do celu na ten tydzień brakuje ${left} min (ok. ${Math.ceil(left / daysLeft)} min dziennie).`, "behind"];
  }
  const weekly = goals.weekly_days || goals.weekly_minutes;
  if (goals.daily_minutes && weekly) return ["Cele na dziś i na ten tydzień zrobione ✓", "met"];
  return [weekly ? "Cel na ten tydzień zrobiony ✓" : "Cel na dziś zrobiony ✓", "met"];
}

function renderHomeCards() {
  const fill = (id, items, empty) => {
    const grid = $(id);
    grid.innerHTML = "";
    grid.dataset.empty = empty;
    items.forEach((item) => grid.appendChild(catalogCard(item, false)));
  };
  const byId = new Map(catalog.items.map((i) => [i.id, i]));
  fill("home-favorites", catalog.items.filter((i) => i.favorite).slice(0, 8),
    "Nie masz jeszcze ulubionych. Dotknij ☆ na kafelku w katalogu.");
  fill("home-next", catalog.recommended.map((id) => byId.get(id)).filter(Boolean), "Brak propozycji.");
}

function renderStats() {
  const days = progress.chart;
  const goal = dayGoalSeconds(progress.goals);
  const top = Math.max(goal || 0, ...days.map((d) => d.seconds), 60);
  const chart = $("stats-chart");
  chart.innerHTML = days.map((d, i) =>
    `<div class="col${goal && d.seconds >= goal ? " met" : ""}" data-i="${i}">`
    + `<i style="height:${(100 * d.seconds) / top}%"></i></div>`).join("")
    + (goal ? `<div class="goal-line" style="bottom:${(100 * goal) / top}%"><span>cel ${minutes(goal)} min</span></div>` : "");
  const total = days.reduce((sum, d) => sum + d.seconds, 0);
  chart.setAttribute("aria-label", `Minuty ćwiczeń z ostatnich ${days.length} dni, razem ${minutes(total)} min`);
  $("stats-total").textContent = `${days.length} dni: ${Math.floor(minutes(total) / 60)} h ${minutes(total) % 60} min`;
  const label = (iso) => new Date(`${iso}T12:00`).toLocaleDateString("pl-PL", { day: "numeric", month: "short" });
  $("stats-axis").innerHTML = [0, Math.floor(days.length / 2), days.length - 1]
    .map((i) => `<span>${label(days[i].date)}</span>`).join("");

  const best = catalog.items.filter((i) => i.progress && i.progress.best)
    .sort((a, b) => b.progress.best - a.progress.best).slice(0, 5);
  $("stats-best").innerHTML = best.length
    ? best.map((i) => `<li>${escapeHtml(i.title)}<span>${i.progress.best}%</span></li>`).join("")
    : '<li class="muted">Zagraj cały utwór w trybie Ćwicz, żeby zobaczyć tu wyniki.</li>';
}

/** Hover (or touch) a bar for its day and minutes. */
function bindChartTip() {
  const chart = $("stats-chart"), tip = $("stats-tip");
  const show = (e) => {
    const col = e.target.closest(".col");
    chart.querySelectorAll(".col.hover").forEach((c) => c.classList.remove("hover"));
    if (!col || !progress) { tip.hidden = true; return; }
    col.classList.add("hover");
    const d = progress.chart[Number(col.dataset.i)];
    const day = new Date(`${d.date}T12:00`).toLocaleDateString("pl-PL", { weekday: "short", day: "numeric", month: "short" });
    tip.textContent = `${day}: ${minutes(d.seconds)} min`;
    tip.hidden = false;
    const box = col.getBoundingClientRect();
    tip.style.left = `${Math.min(window.innerWidth - tip.offsetWidth - 8, Math.max(8, box.left + box.width / 2 - tip.offsetWidth / 2))}px`;
    tip.style.top = `${box.top + box.height - (col.firstChild.offsetHeight || 0) - tip.offsetHeight - 8}px`;
  };
  chart.addEventListener("pointermove", show);
  chart.addEventListener("pointerdown", show);
  chart.addEventListener("pointerleave", () => { tip.hidden = true; });
}

function renderContinue() {
  const title = $("continue-title"), sub = $("continue-sub"), play = $("continue-play");
  if (!song) {
    title.textContent = "Nie wybrano utworu";
    sub.textContent = "Wybierz coś z katalogu albo z ulubionych.";
    play.textContent = "Wybierz z katalogu";
    return;
  }
  const sel = song.selection;
  title.textContent = song.title;
  sub.textContent = [
    sel ? (sel.start === sel.end ? `takt ${sel.start + 1}` : `takty ${sel.start + 1}–${sel.end + 1}`) : "cały utwór",
    `${song.measures} t.`, metronome ? `${Math.round(metronome.bpm)} BPM` : null,
  ].filter(Boolean).join(" · ");
  play.textContent = "Graj dalej";
}

function fillGoalsForm() {
  const g = progress ? progress.goals : {};
  $("g-daily-on").checked = !!g.daily_minutes;
  if (g.daily_minutes) $("g-daily").value = g.daily_minutes;
  $("g-days-on").checked = !!g.weekly_days;
  if (g.weekly_days) { $("g-days").value = g.weekly_days.days; $("g-days-min").value = g.weekly_days.min_minutes; }
  $("g-week-on").checked = !!g.weekly_minutes;
  if (g.weekly_minutes) $("g-week").value = g.weekly_minutes;
}

async function saveGoals(event) {
  event.preventDefault();
  const num = (id) => Number($(id).value);
  const goals = {
    daily_minutes: $("g-daily-on").checked ? num("g-daily") : null,
    weekly_days: $("g-days-on").checked ? { days: num("g-days"), min_minutes: num("g-days-min") } : null,
    weekly_minutes: $("g-week-on").checked ? num("g-week") : null,
  };
  try {
    const res = await fetch("/api/goals", {
      method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(goals),
    });
    if (!res.ok) throw new Error(res.status);
  } catch (e) {
    alert("Nie udało się zapisać celów. Sprawdź liczby i spróbuj jeszcze raz.");
    return;
  }
  $("goals-form").hidden = true;
  refreshHome();
}

function bindHome() {
  ["home-open", "m-home", "st-all"].forEach((id) => $(id).addEventListener("click", showHome));
  $("home-play").addEventListener("click", closeHome);
  $("continue-play").addEventListener("click", () => (song ? closeHome() : openCatalog()));
  $("home-catalog").addEventListener("click", openCatalog);
  $("goals-edit").addEventListener("click", () => {
    fillGoalsForm();
    $("goals-form").hidden = !$("goals-form").hidden;
  });
  $("goals-cancel").addEventListener("click", () => { $("goals-form").hidden = true; });
  $("goals-form").addEventListener("submit", saveGoals);
  bindChartTip();
  showHome();  // the app opens on the start screen
}


// --- connection -------------------------------------------------------------

const CONN_TEXT = { true: "połączono", false: "brak połączenia", null: "—" };

function setChip(id, ok, title) {
  const el = $(id);
  el.classList.toggle("on", ok === true);
  el.classList.toggle("off", ok === false);
  el.title = title || "";
  const text = $(`${id}-text`);
  if (text) text.textContent = ok === true && title ? title : CONN_TEXT[ok ?? null];
  renderConnSummary();
}

/** The play screen shows one chip for all connections; the details live on the start screen. */
function renderConnSummary() {
  const ids = ["st-server", "st-bridge", "st-in", "st-out"];
  const allOn = ids.every((id) => $(id).classList.contains("on"));
  const anyOff = ids.some((id) => $(id).classList.contains("off"));
  const chip = $("st-all");
  chip.classList.toggle("on", allOn);
  chip.classList.toggle("off", !allOn && anyOff);
  chip.textContent = allOn ? "połączono" : "sprawdź połączenie";
}

function applyState(msg) {
  const s = msg.status;
  if (!s.bridge) releaseAll();  // note_off events lost with the bridge would leave keys lit
  setChip("st-bridge", s.bridge);
  setChip("st-in", s.bridge ? !!s.midi_in : null, s.midi_in);
  setChip("st-out", s.bridge ? !!s.midi_out : null, s.midi_out);
  metronome = msg.metronome;
  renderMetronome();
  songs = msg.songs;
  song = msg.song;
  if (!$("home").hidden) renderContinue();
  renderSongList();
  renderSongMeta();
  const songChanged = (song ? song.id : null) !== loadedSongId;
  if (songChanged) loadScore(song);
  else renderSelection();
  applyPractice(msg.practice, songChanged);
  $("practice-toggle").disabled = !song || !s.bridge;
  if (playing && !msg.playing && !practiceActive()) setCurrentMeasure(null);
  playing = !!msg.playing;
  renderListen();
  // a browser joining mid-import, or one that missed the end while it was offline
  if (msg.batch && (!msg.batch.done || msg.batch.id === batchShown)) renderBatch(msg.batch);
  connected = !!(s.bridge && s.midi_in);
  renderTiles();
}

function handle(msg) {
  switch (msg.type) {
    case "state": applyState(msg); break;
    case "note_on":
      held.add(msg.note); setKey(msg.note, true); pushHistory(msg.note); renderHeld(); break;
    case "note_off":
      held.delete(msg.note); setKey(msg.note, false); renderHeld(); break;
    case "sustain": $("pedal").classList.toggle("on", msg.on); break;
    case "tick": onTick(msg); break;
    case "mark": applyMark(msg); break;
    case "extra": flashKey(msg.midi, "extra"); break;
    case "pass_done": onPassDone(msg); break;
    case "next": onNext(msg); break;
    case "play_pos": onPlayPos(msg); break;
    case "batch": renderBatch(msg.batch); break;
    case "notice": showPracticeNotice(NOTICES_PL[msg.message] || msg.message); break;
    case "error": console.warn(msg.message); renderPracticeStatus(translateError(msg.message)); break;
  }
}

const PRACTICE_NOTICE_MS = 6000;  // not an alert: a modal dialog would stall a run that is already counting in
const NOTICES_PL = {
  "hands switched to both": "Wybrana ręka nie ma nut w tym fragmencie, więc ćwiczysz obiema rękami.",
};

const ERRORS_PL = {
  "no notes for this hand in the selected measures": "Ta ręka nie ma nut w zaznaczonych taktach.",
  "no notes in the selected measures": "W zaznaczonych taktach nie ma nut do zagrania.",
  "the score has no notes to play": "W tym utworze nie ma nut do zagrania.",
  "the RPi bridge is not connected": "RPi nie jest połączone.",
  "could not reach the RPi bridge": "Nie udało się połączyć z RPi.",
  "no song selected": "Najpierw wybierz utwór.",
  "unknown catalog entry": "Nie ma takiej pozycji w katalogu.",
  "no music was recognised in this file": "Nie udało się rozpoznać nut w tym pliku.",
  "recognition took too long": "Rozpoznawanie trwało za długo.",
  "the recognition service is not reachable": "Usługa rozpoznawania nut nie działa.",
  "PDF import is not set up on this server": "Import PDF nie jest skonfigurowany na serwerze.",
  "file too large": "Plik jest za duży.",
  "another zip is being imported": "Trwa już import innej paczki. Poczekaj, aż się skończy.",
  "no scores in the zip": "W ZIP-ie nie ma nut (MusicXML, PDF ani zdjęć).",
  "import failed": "Nie udało się zapisać utworu.",
  "the zip is too large once unpacked": "ZIP po rozpakowaniu jest za duży.",
  "broken zip file": "Uszkodzony plik ZIP.",
  "unsupported picture format": "Ten format zdjęcia nie jest obsługiwany. Zapisz je jako JPG albo PNG.",
  "the recognition service is busy": "Rozpoznawanie jest zajęte innym plikiem. Spróbuj za chwilę.",
  "recognition failed": "Rozpoznawanie nie powiodło się.",
  "hands must be one of ['both', 'left', 'right']": "Nieznany wybór ręki.",
};
// messages that carry details (file content, numbers): matched by their start
const ERROR_PREFIXES_PL = [
  ["unsupported score type", "To nie jest plik z nutami MusicXML."],
  ["not valid XML", "To nie jest poprawny plik MusicXML."],
  ["broken .mxl file", "Uszkodzony plik .mxl."],
  ["no MusicXML file inside", "W pliku .mxl nie ma nut."],
  ["the score has no parts", "Plik nie zawiera żadnej partii nut."],
  ["unsupported file type", "Ten typ pliku nie jest obsługiwany."],
  ["too many files in the zip", "Za dużo plików w ZIP-ie (najwyżej 1000)."],
  ["recognition failed", "Rozpoznawanie nie powiodło się."],
  ["recognition took too long", "Rozpoznawanie trwało za długo."],
];
const translateError = (m) =>
  ERRORS_PL[m] || (ERROR_PREFIXES_PL.find(([prefix]) => String(m).startsWith(prefix)) || [])[1] || m;

function send(obj) {
  if (socket && socket.readyState === WebSocket.OPEN) socket.send(JSON.stringify(obj));
}

function connect() {
  const proto = location.protocol === "https:" ? "wss" : "ws";
  socket = new WebSocket(`${proto}://${location.host}/ws`);
  socket.onopen = () => setChip("st-server", true);
  socket.onmessage = (e) => handle(JSON.parse(e.data));
  socket.onclose = () => {
    setChip("st-server", false);
    setChip("st-bridge", null); setChip("st-in", null); setChip("st-out", null);
    releaseAll();
    connected = false;
    if (playing && !practiceActive()) setCurrentMeasure(null);
    playing = false;
    renderListen();
    renderTiles();
    setTimeout(connect, 1500);
  };
}

buildKeyboard();
buildBeatsSelect();
bindMetronome();
bindSongs();
bindSheet();
bindPractice();
bindTiles();
bindCatalog();
bindNoteNames();
bindBatch();
bindHome();
renderBeatDots(4);
connect();
