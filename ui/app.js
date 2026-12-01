const $ = (sel) => document.querySelector(sel);

const state = {
  enabled: true,
  pages: [],
  activePageId: "",
  activePageIndex: 0,
  pageCount: 0,
  cards: [],
  selected: "",
  dirty: false,
  revision: 0,
  statusTs: 0,
  pasteTs: 0,
  booted: false,
  saving: false,
  capturingShortcut: false,
  shortcutCandidate: "",
  shortcutCandidateValid: false,
  shortcutCaptureReq: 0,
  selectedEnabled: false,
  hotkeysRunning: false,
  hotkeysStarting: true,
};

const els = {
  deck: $("#deck"),
  pagePrevBtn: $("#pagePrevBtn"),
  pageNextBtn: $("#pageNextBtn"),
  pageIndicator: $("#pageIndicator"),
  enabledToggle: $("#enabledToggle"),
  toggleLabel: $("#toggleLabel"),
  editorTitle: $("#editorTitle"),
  editorArmedToggle: $("#editorArmedToggle"),
  editorArmedLabel: $("#editorArmedLabel"),
  labelInput: $("#labelInput"),
  shortcutFieldBtn: $("#shortcutFieldBtn"),
  shortcutFieldBadges: $("#shortcutFieldBadges"),
  shortcutInput: $("#shortcutInput"),
  linesInput: $("#linesInput"),
  lineGutter: $("#lineGutter"),
  lineCount: $("#lineCount"),
  saveBtn: $("#saveBtn"),
  deleteShortcutBtn: $("#deleteShortcutBtn"),
  previewBtn: $("#previewBtn"),
  toast: $("#toast"),
  previewModal: $("#previewModal"),
  previewModalText: $("#previewModalText"),
  previewModalClose: $("#previewModalClose"),
  previewModalDone: $("#previewModalDone"),
  unsavedModal: $("#unsavedModal"),
  unsavedKeepBtn: $("#unsavedKeepBtn"),
  unsavedDiscardBtn: $("#unsavedDiscardBtn"),
  unsavedModalClose: $("#unsavedModalClose"),
  errorModal: $("#errorModal"),
  errorModalTitle: $("#errorModalTitle"),
  errorReport: $("#errorReport"),
  errorModalLead: $("#errorModalLead"),
  errorModalClose: $("#errorModalClose"),
  errorModalOk: $("#errorModalOk"),
  deleteModal: $("#deleteModal"),
  deleteModalClose: $("#deleteModalClose"),
  deleteCancelBtn: $("#deleteCancelBtn"),
  deleteConfirmBtn: $("#deleteConfirmBtn"),
  whatsNewModal: $("#whatsNewModal"),
  versionButton: $("#versionButton"),
  whatsNewClose: $("#whatsNewClose"),
  whatsNewDone: $("#whatsNewDone"),
  whatsNewDontShow: $("#whatsNewDontShow"),
  shortcutHelpModal: $("#shortcutHelpModal"),
  shortcutHelpClose: $("#shortcutHelpClose"),
  shortcutHelpCancel: $("#shortcutHelpCancel"),
  shortcutHelpSave: $("#shortcutHelpSave"),
  shortcutCaptureStatus: $("#shortcutCaptureStatus"),
  shortcutCaptureBadges: $("#shortcutCaptureBadges"),
  shortcutCaptureFeedback: $("#shortcutCaptureFeedback"),
  saveSuccessGif: $("#saveSuccessGif"),
  titlebar: $("#titlebar"),
  winMin: $("#winMin"),
  winClose: $("#winClose"),
  loadingModal: $("#loadingModal"),
};

function api() {
  return window.pywebview?.api ?? null;
}

function apiReady() {
  const a = api();
  return !!a && typeof a.get_state === "function";
}

function sleep(ms) {
  return new Promise((r) => setTimeout(r, ms));
}

async function call(method, ...args) {
  for (let i = 0; i < 40; i += 1) {
    const a = api();
    if (a && typeof a[method] === "function") return a[method](...args);
    await sleep(50);
  }
  throw new Error("Bridge not ready");
}

function escapeHtml(str) {
  return String(str)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

function shortcutBadgesHtml(shortcut) {
  const parts = String(shortcut || "")
    .split("+")
    .map((x) => x.trim())
    .filter(Boolean);
  if (!parts.length) return '<span class="key-badge letter">ADD</span>';
  return parts
    .map((p, i) => `<span class="key-badge ${i < parts.length - 1 ? "mod" : "letter"}">${escapeHtml(p)}</span>`)
    .join("");
}

function renderShortcutField(shortcut) {
  if (!els.shortcutFieldBadges) return;
  els.shortcutFieldBadges.innerHTML = shortcutBadgesHtml(shortcut || "");
}

function renderEditorArmed() {
  const toggle = els.editorArmedToggle;
  const label = els.editorArmedLabel;
  if (!toggle || !label) return;
  const hasSelection = !!state.selected;
  toggle.disabled = !hasSelection || !state.enabled;
  const armed = !!state.selectedEnabled && state.enabled;
  toggle.checked = armed;
  label.textContent = armed ? "Armed" : "Paused";
}

function normalizeCapturedKey(e) {
  const shortcut = shortcutFromKeyEvent(e);
  return shortcut ? shortcut.split("+").pop() : "";
}

function normalizeShortcutText(shortcut) {
  const tokens = String(shortcut || "")
    .split("+")
    .map((t) => t.trim())
    .filter(Boolean);
  if (!tokens.length) return "";

  const modSet = new Set();
  let main = "";
  const modAliases = {
    ctrl: "Ctrl",
    control: "Ctrl",
    alt: "Alt",
    option: "Alt",
    shift: "Shift",
    cmd: "Win",
    command: "Win",
    meta: "Win",
    win: "Win",
    windows: "Win",
    super: "Win",
  };
  const special = {
    space: "Space",
    tab: "Tab",
    enter: "Enter",
    esc: "Esc",
    escape: "Esc",
    backspace: "Backspace",
    delete: "Delete",
    del: "Delete",
    insert: "Insert",
    ins: "Insert",
    home: "Home",
    end: "End",
    pgup: "PgUp",
    pageup: "PgUp",
    pgdn: "PgDn",
    pagedown: "PgDn",
    up: "Up",
    down: "Down",
    left: "Left",
    right: "Right",
  };

  for (const token of tokens) {
    const low = token.toLowerCase();
    if (modAliases[low]) {
      modSet.add(modAliases[low]);
      continue;
    }
    if (main) return "";
    if (/^f([1-9]|1\d|2[0-4])$/i.test(token)) {
      main = token.toUpperCase();
    } else if (/^[a-z]$/i.test(token)) {
      main = token.toUpperCase();
    } else if (/^[0-9]$/.test(token)) {
      main = token;
    } else if (special[low]) {
      main = special[low];
    } else {
      return "";
    }
  }

  if (!main || !modSet.size) return "";
  const ordered = ["Ctrl", "Alt", "Shift", "Win"].filter((m) => modSet.has(m));
  return [...ordered, main].join("+");
}

function shortcutFromKeyEvent(e) {
  const mods = [];
  if (e.ctrlKey) mods.push("Ctrl");
  if (e.altKey) mods.push("Alt");
  if (e.shiftKey) mods.push("Shift");
  if (e.metaKey) mods.push("Win");

  const key = String(e.key || "");
  const low = key.toLowerCase();
  let main = "";
  if (/^f([1-9]|1\d|2[0-4])$/i.test(key)) {
    main = key.toUpperCase();
  } else if (/^[a-z]$/i.test(key)) {
    main = key.toUpperCase();
  } else if (/^Digit[0-9]$/.test(e.code || "")) {
    main = e.code.slice(-1);
  } else if (/^[0-9]$/.test(key)) {
    main = key;
  } else {
    const special = {
      " ": "Space",
      tab: "Tab",
      enter: "Enter",
      escape: "Esc",
      backspace: "Backspace",
      delete: "Delete",
      insert: "Insert",
      home: "Home",
      end: "End",
      pageup: "PgUp",
      pagedown: "PgDn",
      arrowup: "Up",
      arrowdown: "Down",
      arrowleft: "Left",
      arrowright: "Right",
    };
    main = special[low] || "";
  }
  if (!main || !mods.length) return "";
  return [...mods, main].join("+");
}

function previewPasteLine(line) {
  const cleaned = String(line || "").replace(/\r?\n/g, "").trimEnd();
  if (!cleaned) return "";
  if (cleaned.endsWith(",")) return `${cleaned} `;
  return `${cleaned}, `;
}

const locallyHandledPastes = [];
function maybeHandlePreviewHotkey(e) {
  if (!els.previewModal || els.previewModal.hidden) return;
  if (!state.enabled || !state.selectedEnabled) return;
  if (state.capturingShortcut && !(els.shortcutHelpModal?.hidden)) return;
  const active = document.activeElement;
  if (!active || !els.previewModal.contains(active)) return;
  const expected = normalizeShortcutText(els.shortcutInput?.value || "");
  if (!expected) return;
  const pressed = shortcutFromKeyEvent(e);
  if (!pressed || pressed !== expected) return;

  const lines = String(els.linesInput?.value || "")
    .split(/\r?\n/)
    .map((x) => x.trim())
    .filter(Boolean);
  if (!lines.length) return;

  e.preventDefault();
  e.stopPropagation();
  const pick = lines[Math.floor(Math.random() * lines.length)];
  const text = previewPasteLine(pick);
  if (!text) return;
  locallyHandledPastes.push({ key: state.selected, time: Date.now() / 1000 });
  if (locallyHandledPastes.length > 20) locallyHandledPastes.shift();
  insertTextAtCaret(text);
}

function setShortcutFeedback(message = "", tone = "") {
  if (!els.shortcutCaptureFeedback) return;
  els.shortcutCaptureFeedback.className = `shortcut-capture-feedback${tone ? ` ${tone}` : ""}`;
  els.shortcutCaptureFeedback.textContent = message || "\u00A0";
}

function setShortcutSaveEnabled(enabled) {
  state.shortcutCandidateValid = !!enabled;
  if (els.shortcutHelpSave) {
    els.shortcutHelpSave.disabled = !enabled;
  }
}

function updateShortcutCaptureUi(shortcut, statusText = "Press your keys now…") {
  if (els.shortcutCaptureBadges) {
    els.shortcutCaptureBadges.innerHTML = shortcutBadgesHtml(shortcut || "");
  }
  if (els.shortcutCaptureStatus) {
    els.shortcutCaptureStatus.textContent = statusText;
  }
}

async function validateShortcutCandidate(shortcut) {
  const candidate = String(shortcut || "").trim();
  const req = ++state.shortcutCaptureReq;
  state.shortcutCandidate = candidate;
  if (!candidate) {
    setShortcutSaveEnabled(false);
    setShortcutFeedback("", "");
    return;
  }
  try {
    const resp = await call("validate_shortcut", state.selected || "", candidate);
    if (req !== state.shortcutCaptureReq) return;
    if (resp?.ok) {
      setShortcutSaveEnabled(true);
      setShortcutFeedback("Looks good!", "ok");
      return;
    }
    setShortcutSaveEnabled(false);
    if (resp?.code === "duplicate") {
      setShortcutFeedback("This shortcut has already been assigned.", "error");
    } else {
      setShortcutFeedback(resp?.message || "This is not a valid shortcut.", "error");
    }
  } catch (_) {
    if (req !== state.shortcutCaptureReq) return;
    setShortcutSaveEnabled(false);
    setShortcutFeedback("This is not a valid shortcut.", "error");
  }
}

function captureShortcutFromEvent(e) {
  if (!state.capturingShortcut || els.shortcutHelpModal?.hidden) return;
  if (e.repeat) return;
  e.preventDefault();
  e.stopPropagation();

  if (e.key === "Escape" && !e.ctrlKey && !e.altKey && !e.shiftKey && !e.metaKey) {
    closeShortcutHelp();
    return;
  }

  const mods = [];
  if (e.ctrlKey) mods.push("Ctrl");
  if (e.altKey) mods.push("Alt");
  if (e.shiftKey) mods.push("Shift");
  if (e.metaKey) mods.push("Win");

  const main = normalizeCapturedKey(e);
  if (!main) {
    state.shortcutCaptureReq += 1;
    updateShortcutCaptureUi("", "Press your keys now…");
    setShortcutSaveEnabled(false);
    setShortcutFeedback("This is not a valid shortcut.", "error");
    return;
  }
  if (!mods.length) {
    state.shortcutCaptureReq += 1;
    updateShortcutCaptureUi("", "Press your keys now…");
    setShortcutSaveEnabled(false);
    setShortcutFeedback("This is not a valid shortcut.", "error");
    return;
  }
  const shortcut = [...mods, main].join("+");
  state.shortcutCandidate = shortcut;
  updateShortcutCaptureUi(shortcut, "Press your keys now…");
  validateShortcutCandidate(shortcut).catch(() => {});
}

function showToast(message, kind = "") {
  if (!els.toast) return;
  els.toast.hidden = false;
  els.toast.className = "toast" + (kind ? ` ${kind}` : "");
  els.toast.textContent = message;
  clearTimeout(showToast._t);
  showToast._t = setTimeout(() => {
    els.toast.hidden = true;
  }, 2800);
}

function setEditorDisabled(disabled) {
  els.labelInput.disabled = disabled;
  if (els.shortcutFieldBtn) els.shortcutFieldBtn.disabled = disabled;
  els.shortcutInput.disabled = disabled;
  els.linesInput.disabled = disabled;
  els.saveBtn.disabled = disabled;
  els.previewBtn.disabled = disabled;
  els.deleteShortcutBtn.disabled = disabled;
  if (els.editorArmedToggle) els.editorArmedToggle.disabled = disabled;
  if (disabled) {
    els.editorTitle.textContent = "Select a shortcut";
    state.selectedEnabled = false;
    els.labelInput.value = "";
    els.shortcutInput.value = "";
    renderShortcutField("");
    els.linesInput.value = "";
    updateLineGutter();
    els.lineCount.textContent = "0";
    renderEditorArmed();
  }
}

let editorLoadSequence = 0;

async function loadEditor(id) {
  const sequence = ++editorLoadSequence;
  setEditorDisabled(true);
  try {
    const detail = await call("get_key", id);
    if (sequence !== editorLoadSequence || state.selected !== id || state.dirty) return;
    if (!detail?.ok) throw new Error("Could not load this list.");
    fillEditor(detail);
  } catch (err) {
    if (sequence === editorLoadSequence && state.selected === id) {
      showToast(String(err?.message || err), "error");
    }
  }
}

function applyState(payload) {
  if (!payload) return;
  refreshGeneration += 1;
  state.enabled = !!payload.enabled;
  state.hotkeysRunning = !!payload.hotkeysRunning;
  state.hotkeysStarting = !!payload.hotkeysStarting;
  state.pages = payload.pages || [];
  state.activePageId = payload.activePageId || state.activePageId;
  state.activePageIndex = Number(payload.activePageIndex || 0);
  state.pageCount = Number(payload.pageCount || state.pages.length || 0);
  state.cards = payload.cards || [];
  state.revision = payload.revision || state.revision;
  state.statusTs = payload.statusTs || state.statusTs;

  if (els.enabledToggle) els.enabledToggle.checked = state.enabled;
  renderEngineStatus();

  renderPageNav();
  if (payload.activeKey?.key) {
    state.selected = payload.activeKey.key;
  }

  if (payload.activeKey?.ok && !state.dirty) {
    ++editorLoadSequence;
    fillEditor(payload.activeKey);
    renderDeck();
    return;
  }

  if (!state.selected && state.cards.length) {
    state.selected = state.cards[0].key;
  }

  const selected = state.cards.find((c) => c.key === state.selected);
  if (selected) {
    state.selectedEnabled = !!selected.enabled;
  } else {
    state.selectedEnabled = false;
  }
  renderEditorArmed();
  if (selected && !state.dirty) {
    loadEditor(selected.key);
  } else if (!selected) {
    ++editorLoadSequence;
    setEditorDisabled(true);
  }
  renderDeck();
}

let engineUnavailableSince = 0;
let engineUnavailableReported = false;
function renderEngineStatus() {
  if (!els.toggleLabel) return;
  const unavailable = state.enabled && !state.hotkeysRunning && !state.hotkeysStarting;
  els.toggleLabel.textContent = !state.enabled || unavailable ? "Paused" : state.hotkeysStarting ? "Starting…" : "Armed";
  if (els.enabledToggle) els.enabledToggle.checked = state.enabled && !unavailable;
  if (unavailable) {
    if (!engineUnavailableSince) engineUnavailableSince = Date.now();
  } else {
    engineUnavailableSince = 0;
    engineUnavailableReported = false;
  }
}

function renderPageNav() {
  const total = Math.max(1, state.pageCount || state.pages.length || 1);
  const index = Math.min(Math.max(0, state.activePageIndex || 0), total - 1);
  if (els.pageIndicator) {
    els.pageIndicator.textContent = `Page ${index + 1} / ${total}`;
  }
  if (els.pagePrevBtn) {
    els.pagePrevBtn.disabled = index <= 0;
  }
  if (els.pageNextBtn) {
    els.pageNextBtn.disabled = index >= total - 1;
  }
}

function renderDeck() {
  if (!els.deck) return;
  els.deck.innerHTML = "";
  for (const card of state.cards) {
    const isPlaceholder = !!card.placeholder;
    const keyOn = !isPlaceholder && state.enabled && card.enabled !== false;
    const row = document.createElement("div");
    row.className = "deck-row" + (keyOn ? "" : " key-off") + (isPlaceholder ? " slot-empty" : "");
    row.dataset.key = card.key;
    row.innerHTML = `
      <div class="key-combo">${shortcutBadgesHtml(card.shortcut)}</div>
      <button type="button" class="card${state.selected === card.key ? " active" : ""}" data-key="${card.key}">
        <div class="card-label">${escapeHtml(isPlaceholder ? "" : card.label)}</div>
      </button>
      <button type="button" class="row-drag" title="Drag to reorder" aria-label="Drag ${escapeHtml(card.label || "shortcut")} to reorder" ${isPlaceholder ? "disabled" : ""}>
        <span aria-hidden="true">⠿</span>
      </button>
      <label class="toggle toggle-sm row-toggle" title="Shortcut on/off">
        <input type="checkbox" class="key-enabled" data-key="${card.key}" ${keyOn ? "checked" : ""} ${(state.enabled && !isPlaceholder) ? "" : "disabled"} />
        <span class="toggle-track"><span class="toggle-thumb"></span></span>
      </label>
      <button type="button" class="row-delete" title="Delete shortcut" aria-label="Delete ${escapeHtml(card.label || "shortcut")}" ${isPlaceholder ? "disabled" : ""}>
        <img src="x.svg" alt="" aria-hidden="true" />
      </button>
    `;
    row.querySelector(".card")?.addEventListener("click", () => selectKey(card.key));
    row.querySelector(".key-enabled")?.addEventListener("change", async (e) => {
      const checked = !!e.target.checked;
      const next = await call("set_key_enabled", card.key, checked);
      applyState(next);
    });
    row.querySelector(".row-delete")?.addEventListener("click", () => {
      deleteShortcut(card.key).catch((e) => openError(String(e)));
    });
    row.querySelector(".row-drag")?.addEventListener("pointerdown", e => startShortcutDrag(e, card));
    els.deck.appendChild(row);
  }
}

let shortcutDrag = null;
let dragPageTimer = null;
let dragNav = null;
let dragNavigation = null;

function clearDropMarkers() {
  document.querySelectorAll(".deck-row.drop-before, .deck-row.drop-after").forEach(row => {
    row.classList.remove("drop-before", "drop-after");
  });
}

function stopShortcutDrag() {
  clearTimeout(dragPageTimer);
  dragPageTimer = null;
  dragNav = null;
  clearDropMarkers();
  shortcutDrag?.ghost.remove();
  shortcutDrag = null;
  document.body.classList.remove("reordering");
}

function startShortcutDrag(event, card) {
  if (event.button !== 0 || card.placeholder || shortcutDrag) return;
  if (state.dirty || state.saving) {
    showToast("Save or discard your edits before reordering.", "error");
    return;
  }
  event.preventDefault();
  const ghost = document.createElement("div");
  ghost.className = "drag-ghost";
  ghost.textContent = card.label || "Shortcut";
  document.body.appendChild(ghost);
  shortcutDrag = {id: card.key, pointerId: event.pointerId, ghost};
  document.body.classList.add("reordering");
  updateShortcutDrag(event);
}

function scheduleDragNavigation(nav) {
  if (!shortcutDrag || dragNav !== nav || nav.disabled) return;
  const direction = nav === els.pagePrevBtn ? -1 : 1;
  dragPageTimer = setTimeout(() => {
    if (!shortcutDrag || dragNav !== nav || dragNavigation || nav.disabled) return;
    dragNavigation = shiftPage(direction).catch(err => showToast(String(err), "error"))
      .finally(() => {
        dragNavigation = null;
        if (shortcutDrag && dragNav === nav) scheduleDragNavigation(nav);
      });
  }, 650);
}

function updateShortcutDrag(event) {
  if (!shortcutDrag || shortcutDrag.pointerId !== event.pointerId) return;
  shortcutDrag.ghost.style.left = `${event.clientX + 12}px`;
  shortcutDrag.ghost.style.top = `${event.clientY + 12}px`;
  const target = document.elementFromPoint(event.clientX, event.clientY);
  const nav = target?.closest?.("#pagePrevBtn, #pageNextBtn");
  if (nav !== dragNav) {
    clearTimeout(dragPageTimer);
    dragPageTimer = null;
    dragNav = nav;
    if (nav && !nav.disabled) scheduleDragNavigation(nav);
  }
  clearDropMarkers();
  const row = target?.closest?.(".deck-row");
  if (row && !nav) {
    const bounds = row.getBoundingClientRect();
    row.classList.add(event.clientY >= bounds.top + bounds.height / 2 ? "drop-after" : "drop-before");
  }
}

async function finishShortcutDrag(event) {
  if (!shortcutDrag || shortcutDrag.pointerId !== event.pointerId) return;
  clearTimeout(dragPageTimer);
  if (dragNavigation) await dragNavigation;
  if (!shortcutDrag) return;
  const id = shortcutDrag.id;
  const target = document.elementFromPoint(event.clientX, event.clientY)?.closest?.(".deck-row");
  const targetId = target?.dataset.key;
  const after = !!target && event.clientY >= target.getBoundingClientRect().top + target.getBoundingClientRect().height / 2;
  stopShortcutDrag();
  if (!targetId || targetId === id) return;
  try {
    const next = await call("move_shortcut", id, targetId, after);
    state.selected = "";
    applyState(next);
  } catch (err) {
    openError(String(err?.message || err), "Could not reorder");
  }
}

async function selectKey(id) {
  if (state.selected === id && state.dirty) return;
  if (state.dirty && state.selected && state.selected !== id) {
    const discard = await askDiscard();
    if (!discard) return;
  }
  state.selected = id;
  state.dirty = false;
  renderDeck();
  await loadEditor(id);
}

function fillEditor(card) {
  setEditorDisabled(false);
  els.editorTitle.textContent = card.label || "Untitled";
  els.labelInput.value = card.label || "";
  els.shortcutInput.value = card.shortcut || "";
  renderShortcutField(card.shortcut || "");
  state.selectedEnabled = !!card.enabled;
  renderEditorArmed();
  els.linesInput.value = (card.lines || []).join("\n");
  els.lineCount.textContent = String((card.lines || []).filter((x) => String(x).trim()).length);
  updateLineGutter();
}

function markDirty() {
  if (!state.selected) return;
  state.dirty = true;
  els.editorTitle.textContent = els.labelInput.value.trim() || "Untitled";
  els.lineCount.textContent = String(
    els.linesInput.value
      .split(/\r?\n/)
      .map((x) => x.trim())
      .filter(Boolean).length
  );
  updateLineGutter();
}

function updateLineGutter() {
  if (!els.lineGutter || !els.linesInput) return;
  const rows = Math.max(1, els.linesInput.value.split(/\r?\n/).length);
  const out = [];
  for (let i = 1; i <= rows; i += 1) out.push(String(i));
  els.lineGutter.textContent = out.join("\n");
  els.lineGutter.scrollTop = els.linesInput.scrollTop;
}

let _unsavedResolver = null;
function askDiscard() {
  return new Promise((resolve) => {
    _unsavedResolver = resolve;
    els.unsavedModal.hidden = false;
    document.body.style.overflow = "hidden";
  });
}
function closeUnsaved(discard) {
  els.unsavedModal.hidden = true;
  document.body.style.overflow = "";
  if (_unsavedResolver) {
    _unsavedResolver(!!discard);
    _unsavedResolver = null;
  }
}

let currentInsertionAlert = null;
let acknowledgingInsertionAlert = false;
const pendingErrors = [];
function openError(msg, title = "Cannot save", githubLink = false) {
  if (!els.errorModal.hidden) {
    pendingErrors.push({msg, title, githubLink});
    return;
  }
  if (els.errorModalTitle) els.errorModalTitle.textContent = title;
  els.errorModalLead.textContent = msg || "Something went wrong.";
  if (els.errorReport) els.errorReport.hidden = !githubLink;
  els.errorModal.hidden = false;
  document.body.style.overflow = "hidden";
}
function openInstanceWarning() {
  openError("Another instance of the app seems to be running and armed. You'll have to switch it off before arming this one.\n\nIf it looks like the issue has another cause, please report it on GitHub so we can investigate.", "Unable to arm shortcuts", true);
}
function closeError() {
  els.errorModal.hidden = true;
  document.body.style.overflow = "";
  if (currentInsertionAlert !== null) {
    const id = currentInsertionAlert;
    currentInsertionAlert = null;
    acknowledgingInsertionAlert = true;
    call("acknowledge_alert", id).catch(() => {}).finally(() => {
      acknowledgingInsertionAlert = false;
    });
  }
  if (pendingErrors.length) {
    const next = pendingErrors.shift();
    openError(next.msg, next.title, next.githubLink);
  }
}

let _deleteResolver = null;
function askDelete() {
  if (_deleteResolver) return Promise.resolve(false);
  return new Promise((resolve) => {
    _deleteResolver = resolve;
    els.deleteModal.hidden = false;
    document.body.style.overflow = "hidden";
  });
}
function closeDelete(confirmDelete) {
  els.deleteModal.hidden = true;
  document.body.style.overflow = "";
  if (_deleteResolver) {
    _deleteResolver(!!confirmDelete);
    _deleteResolver = null;
  }
}

const WHATS_NEW_VERSION = "1.2";

function openWhatsNew() {
  if (!els.whatsNewModal) return;
  els.whatsNewModal.hidden = false;
  document.body.style.overflow = "hidden";
}

async function closeWhatsNew() {
  if (!els.whatsNewModal) return;
  if (els.whatsNewDontShow?.checked) {
    try {
      await call("dismiss_whats_new", WHATS_NEW_VERSION);
    } catch (err) {
      showToast(`Could not save preference: ${err?.message || err}`, "error");
      return;
    }
  }
  els.whatsNewModal.hidden = true;
  document.body.style.overflow = "";
}

function openShortcutHelp() {
  if (!els.shortcutHelpModal) return;
  state.capturingShortcut = true;
  els.shortcutHelpModal.hidden = false;
  document.body.style.overflow = "hidden";
  state.shortcutCandidate = String(els.shortcutInput.value || "").trim();
  updateShortcutCaptureUi(state.shortcutCandidate || "", "Press your keys now…");
  setShortcutSaveEnabled(false);
  setShortcutFeedback("", "");
  validateShortcutCandidate(state.shortcutCandidate).catch(() => {});
}

function closeShortcutHelp() {
  if (!els.shortcutHelpModal) return;
  state.shortcutCaptureReq += 1;
  state.capturingShortcut = false;
  els.shortcutHelpModal.hidden = true;
  document.body.style.overflow = "";
  setShortcutSaveEnabled(false);
  setShortcutFeedback("", "");
  els.shortcutInput?.focus();
}

function confirmShortcutCapture() {
  if (!state.shortcutCandidateValid) return;
  const next = String(state.shortcutCandidate || "").trim();
  if (!next) return;
  els.shortcutInput.value = next;
  renderShortcutField(next);
  markDirty();
  closeShortcutHelp();
}

function flashSaveSuccessGif() {
  const gif = els.saveSuccessGif;
  if (!gif) return;
  gif.hidden = true;
  try {
    const src = gif.getAttribute("src") || "success.gif";
    gif.setAttribute("src", "");
    gif.offsetWidth;
    gif.setAttribute("src", src);
  } catch (_) {}
  gif.hidden = false;
  clearTimeout(flashSaveSuccessGif._t);
  flashSaveSuccessGif._t = setTimeout(() => {
    gif.hidden = true;
  }, 6000);
}

async function saveList() {
  if (!state.selected || state.saving) return;
  const title = (els.labelInput.value || "").trim();
  if (!title) {
    openError("Please enter a list name before saving.");
    return;
  }
  state.saving = true;
  const savedKey = state.selected;
  const savedText = els.linesInput.value;
  const savedShortcut = (els.shortcutInput.value || "").trim();
  try {
    const next = await call(
      "save_key",
      savedKey,
      title,
      savedText,
      savedShortcut
    );
    if (next?.ok === false) {
      openError(next.message || "Could not save this list.");
      return;
    }
    if (state.selected === savedKey && (els.labelInput.value || "").trim() === title &&
        els.linesInput.value === savedText && (els.shortcutInput.value || "").trim() === savedShortcut) {
      state.dirty = false;
      applyState(next);
    }
    flashSaveSuccessGif();
  } catch (err) {
    openError(String(err?.message || err));
  } finally {
    state.saving = false;
  }
}

async function toggleEditorArmed() {
  if (!state.selected || !state.enabled) return;
  const next = await call("set_key_enabled", state.selected, !state.selectedEnabled);
  if (next?.ok === false) {
    openError(next.message || "Could not change shortcut state.");
    return;
  }
  applyState(next);
  const detail = await call("get_key", state.selected);
  if (detail?.ok) {
    state.selectedEnabled = !!detail.enabled;
    renderEditorArmed();
  }
}

async function deleteSelected() {
  if (!state.selected) return;
  await deleteShortcut(state.selected);
}

async function deleteShortcut(id) {
  if (!id) return;
  const confirmDelete = await askDelete();
  if (!confirmDelete) return;
  const next = await call("delete_shortcut", id);
  if (state.selected === id) {
    state.selected = "";
    state.dirty = false;
  }
  applyState(next);
}

let pageChangePending = false;
let refreshGeneration = 0;

async function shiftPage(delta) {
  if (pageChangePending) return;
  const pages = state.pages || [];
  if (!pages.length) return;
  const index = Math.min(Math.max(0, state.activePageIndex || 0), pages.length - 1);
  const nextIndex = index + delta;
  if (nextIndex < 0 || nextIndex >= pages.length) return;
  pageChangePending = true;
  refreshGeneration += 1;
  try {
    if (state.dirty) {
      const discard = await askDiscard();
      if (!discard) return;
    }
    const next = await call("set_active_page", pages[nextIndex].id);
    state.selected = "";
    state.dirty = false;
    applyState(next);
  } finally {
    pageChangePending = false;
  }
}

async function toggleEnabled() {
  const next = await call("set_enabled", !!els.enabledToggle.checked);
  applyState(next);
}

function openPreviewModal() {
  els.previewModal.hidden = false;
  document.body.style.overflow = "hidden";
  els.previewModalText.focus();
}

function closePreviewModal() {
  els.previewModal.hidden = true;
  document.body.style.overflow = "";
}

function wireWindowControls() {
  els.winMin?.addEventListener("click", () => call("window_minimize").catch(() => {}));
  els.winClose?.addEventListener("click", () => call("window_close").then(result => {
    if (result?.ok === false) openError(result.message, "Could not hide WildKeys");
  }).catch(err => openError(String(err?.message || err), "Could not hide WildKeys")));

  let dragging = false;
  let originX = 0;
  let originY = 0;
  let startX = 0;
  let startY = 0;
  let dragSequence = 0;
  let pointerId = null;
  let moving = false;
  let pendingMove = null;
  const bar = els.titlebar;
  if (!bar) return;

  bar.addEventListener("pointerdown", async (e) => {
    if (e.button !== 0) return;
    if (e.target?.closest?.("button,input,label")) return;
    const sequence = ++dragSequence;
    pointerId = e.pointerId;
    originX = e.screenX;
    originY = e.screenY;
    try {
      const pos = await call("window_drag_start");
      if (sequence !== dragSequence) return;
      startX = Number(pos?.x) || 0;
      startY = Number(pos?.y) || 0;
      dragging = true;
    } catch (_) {
      stopDragging();
    }
  });
  async function flushMove() {
    if (moving || !pendingMove) return;
    moving = true;
    const move = pendingMove;
    pendingMove = null;
    try {
      await call("window_drag_move", move.x, move.y);
    } catch (_) {} finally {
      moving = false;
      if (dragging && pendingMove) flushMove();
    }
  }
  function stopDragging() {
    dragSequence += 1;
    dragging = false;
    pointerId = null;
    pendingMove = null;
  }
  bar.addEventListener("pointermove", (e) => {
    if (!dragging || e.pointerId !== pointerId || !(e.buttons & 1)) return;
    const x = startX + (e.screenX - originX);
    const y = startY + (e.screenY - originY);
    pendingMove = { x, y };
    flushMove();
  });
  window.addEventListener("pointerup", stopDragging);
  window.addEventListener("pointercancel", stopDragging);
  window.addEventListener("blur", stopDragging);
}

async function refreshFull() {
  const generation = refreshGeneration;
  const s = await call("get_state");
  if (generation === refreshGeneration && !pageChangePending && !state.dirty) applyState(s);
}

function insertTextAtCaret(text) {
  const el = document.activeElement;
  if (!el) return false;
  const tag = (el.tagName || "").toLowerCase();
  if (tag !== "textarea" && tag !== "input") return false;
  const start = el.selectionStart ?? el.value.length;
  const end = el.selectionEnd ?? start;
  el.value = el.value.slice(0, start) + text + el.value.slice(end);
  const pos = start + text.length;
  try {
    el.setSelectionRange(pos, pos);
  } catch (_) {}
  el.dispatchEvent(new Event("input", { bubbles: true }));
  return true;
}

let tickPending = false;
async function tick() {
  if (tickPending) return;
  if (!apiReady()) return;
  tickPending = true;
  try {
  if (!state.booted) {
    const s = await call("boot");
    state.booted = true;
    applyState(s);
    return;
  }
  try {
    const p = await call("poll");
    if (!p) return;
    state.hotkeysRunning = !!p.hotkeysRunning;
    state.hotkeysStarting = !!p.hotkeysStarting;
    renderEngineStatus();
    if (engineUnavailableSince && !engineUnavailableReported && Date.now() - engineUnavailableSince >= 1500 &&
        document.visibilityState !== "hidden" && document.hasFocus() &&
        !document.querySelector(".modal-root:not([hidden])")) {
      engineUnavailableReported = true;
      openInstanceWarning();
    }
    for (const event of p.pastes || []) {
      const match = locallyHandledPastes.findIndex(item => item.key === event.key && Math.abs(item.time - event.ts) < 1.5);
      if (match >= 0) locallyHandledPastes.splice(match, 1);
      else if (!insertTextAtCaret(String(event.text || ""))) {
        showToast("Choose a text field in WildKeys before using the shortcut.", "error");
      }
    }
    if (currentInsertionAlert === null && !acknowledgingInsertionAlert && p.alerts?.length &&
        document.visibilityState !== "hidden" && document.hasFocus() &&
        !document.querySelector(".modal-root:not([hidden])")) {
      currentInsertionAlert = p.alerts[0].id;
      openError(p.alerts[0].message, "Insertion failed");
    } else if (p.statusTs > state.statusTs && /Tab shortcuts cannot/i.test(p.status || "")) {
      showToast(p.status, "error");
    }
    state.statusTs = Math.max(state.statusTs || 0, p.statusTs || 0);
    if (p.revision && p.revision !== state.revision && !state.dirty && !pageChangePending) {
      await refreshFull();
    }
  } catch (_) {}
  } finally {
    tickPending = false;
  }
}

function wire() {
  wireWindowControls();
  window.addEventListener("pointermove", updateShortcutDrag);
  window.addEventListener("pointerup", e => finishShortcutDrag(e));
  window.addEventListener("pointercancel", stopShortcutDrag);
  window.addEventListener("blur", stopShortcutDrag);
  let quitPending = false;
  window.addEventListener("wildkeys-quit-request", async () => {
    if (quitPending || _unsavedResolver) return;
    quitPending = true;
    try {
      if (state.dirty && !await askDiscard()) return;
      await call("quit_app");
    } catch (err) {
      showToast(String(err?.message || err), "error");
    } finally {
      quitPending = false;
    }
  });
  setEditorDisabled(true);

  els.enabledToggle.addEventListener("change", () => toggleEnabled().catch((e) => showToast(String(e), "error")));
  els.pagePrevBtn?.addEventListener("click", () => shiftPage(-1).catch((e) => showToast(String(e), "error")));
  els.pageNextBtn?.addEventListener("click", () => shiftPage(1).catch((e) => showToast(String(e), "error")));

  els.labelInput.addEventListener("input", markDirty);
  els.shortcutInput.addEventListener("input", () => {
    renderShortcutField(els.shortcutInput.value || "");
    markDirty();
  });
  els.shortcutFieldBtn?.addEventListener("click", () => {
    if (!els.shortcutFieldBtn.disabled) openShortcutHelp();
  });
  els.editorArmedToggle?.addEventListener("change", () => toggleEditorArmed().catch((e) => openError(String(e))));
  document.addEventListener("keydown", captureShortcutFromEvent, true);
  document.addEventListener("keydown", maybeHandlePreviewHotkey, true);
  els.linesInput.addEventListener("input", markDirty);
  els.linesInput.addEventListener("scroll", () => {
    els.lineGutter.scrollTop = els.linesInput.scrollTop;
  });

  els.saveBtn.addEventListener("click", () => saveList().catch((e) => openError(String(e))));
  els.deleteShortcutBtn.addEventListener("click", () => deleteSelected().catch((e) => openError(String(e))));
  els.previewBtn.addEventListener("click", openPreviewModal);

  els.previewModalClose?.addEventListener("click", closePreviewModal);
  els.previewModalDone?.addEventListener("click", closePreviewModal);
  els.previewModal?.addEventListener("click", (e) => {
    if (e.target?.dataset?.closeModal) closePreviewModal();
  });

  els.unsavedKeepBtn?.addEventListener("click", () => closeUnsaved(false));
  els.unsavedModalClose?.addEventListener("click", () => closeUnsaved(false));
  els.unsavedDiscardBtn?.addEventListener("click", () => closeUnsaved(true));
  els.unsavedModal?.addEventListener("click", (e) => {
    if (e.target?.dataset?.closeUnsaved === "cancel") closeUnsaved(false);
  });

  els.errorModalOk?.addEventListener("click", closeError);
  els.errorModalClose?.addEventListener("click", closeError);
  els.errorModal?.addEventListener("click", (e) => {
    if (e.target?.dataset?.closeError) closeError();
  });

  els.deleteCancelBtn?.addEventListener("click", () => closeDelete(false));
  els.deleteModalClose?.addEventListener("click", () => closeDelete(false));
  els.deleteConfirmBtn?.addEventListener("click", () => closeDelete(true));
  els.deleteModal?.addEventListener("click", (e) => {
    if (e.target?.dataset?.closeDelete === "cancel") closeDelete(false);
  });

  els.versionButton?.addEventListener("click", openWhatsNew);
  els.whatsNewClose?.addEventListener("click", closeWhatsNew);
  els.whatsNewDone?.addEventListener("click", closeWhatsNew);
  els.whatsNewModal?.addEventListener("click", (e) => {
    if (e.target?.dataset?.closeWhatsNew) closeWhatsNew();
  });

  els.shortcutHelpClose?.addEventListener("click", closeShortcutHelp);
  els.shortcutHelpCancel?.addEventListener("click", closeShortcutHelp);
  els.shortcutHelpSave?.addEventListener("click", confirmShortcutCapture);
  els.shortcutHelpModal?.addEventListener("click", (e) => {
    if (e.target?.dataset?.closeShortcutHelp) closeShortcutHelp();
  });
}

async function bootUi() {
  wire();
  const tips = [...document.querySelectorAll("#deckTips .deck-tip")];
  let tipIndex = 0;
  const nextTip = () => {
    tips[tipIndex].hidden = true;
    tipIndex = (tipIndex + 1) % tips.length;
    tips[tipIndex].hidden = false;
  };
  document.querySelector("#nextTipBtn")?.addEventListener("click", nextTip);
  setInterval(() => {
    const box = document.querySelector("#deckTips");
    if (!box || box.matches(":hover") || box.contains(document.activeElement)) return;
    nextTip();
  }, 10000);
  for (let i = 0; i < 60; i += 1) {
    if (apiReady()) break;
    await sleep(50);
  }
  const s = await call("boot");
  state.booted = true;
  applyState(s);
  setInterval(() => tick().catch(() => {}), 220);
  if (els.loadingModal) els.loadingModal.hidden = true;
  document.body.style.overflow = "";
  if (s.whatsNewSeen !== WHATS_NEW_VERSION) {
    openWhatsNew();
  }
}

document.addEventListener("DOMContentLoaded", () => {
  bootUi().catch((err) => {
    if (els.loadingModal) els.loadingModal.hidden = true;
    showToast(String(err?.message || err), "error");
  });
});

