const params = new URLSearchParams(location.search);
const API = params.get("api") || "http://127.0.0.1:8765";
const EMPTY_LOG = "Журнал пуст. Выбери исходник и нажми «Смонтировать».";
const el = (id) => document.getElementById(id);

let events = null;
let running = false;
let lines = [];
let sources = [];
let currentSource = null;
let pendingQuestion = null;
let answering = false;
let outPath = "";
let finalPath = "";
let statusRetries = 0;

function setStatus(text, kind) {
  el("status-text").textContent = text;
  el("dot").className = "dot" + (kind ? " " + kind : "");
}

function syncControls() {
  el("start").disabled = running || !currentSource;
  el("source-trigger").disabled = running || !sources.length;
}

function setRunning(value) {
  running = value;
  const start = el("start");
  start.classList.toggle("loading", value);
  start.textContent = value ? "Монтаж…" : "Смонтировать";
  el("log").setAttribute("aria-busy", value ? "true" : "false");
  el("brief").disabled = value;
  if (value) closeList(false);
  syncControls();
}

function startIndeterminate() {
  el("bar").parentElement.classList.add("indeterminate");
  el("pct").textContent = "…";
}

function stopIndeterminate() {
  el("bar").parentElement.classList.remove("indeterminate");
}

function setProgress(percent) {
  stopIndeterminate();
  const p = Math.max(0, Math.min(100, Number(percent) || 0));
  el("bar").style.transform = "scaleX(" + p / 100 + ")";
  el("pct").textContent = p + "%";
}

const STAGES = ["probe", "transcribe", "storyboard", "plan", "assembly"];
const STAGE_ALIAS = { cut: "assembly", render: "assembly", subtitles: "assembly", gates: "assembly" };
let stageIndex = -1;

function stageNodes() {
  return [...el("steps").querySelectorAll("li")];
}

function resetStages() {
  stageIndex = -1;
  stageNodes().forEach((li) => { li.className = ""; });
}

function setStage(name, text) {
  const key = STAGE_ALIAS[name] || name;
  const index = STAGES.indexOf(key);
  if (index < 0) return;
  stageIndex = Math.max(stageIndex, index);
  stageNodes().forEach((li, i) => {
    li.classList.remove("err");
    li.classList.toggle("done", i < stageIndex);
    li.classList.toggle("active", i === stageIndex);
  });
  if (text) el("state-text").textContent = text;
}

function finishStages() {
  stageIndex = STAGES.length;
  stageNodes().forEach((li) => {
    li.classList.remove("active", "err");
    li.classList.add("done");
  });
}

function failStages() {
  stageNodes().forEach((li, i) => {
    if (i === stageIndex) {
      li.classList.remove("active", "done");
      li.classList.add("err");
    }
  });
}

function logLine(text) {
  if (!lines.length && el("log").textContent === EMPTY_LOG) el("log").textContent = "";
  lines.push(text);
  if (lines.length > 800) lines = lines.slice(-800);
  const log = el("log");
  log.textContent = lines.join("\n");
  log.scrollTop = log.scrollHeight;
}

async function api(path, options) {
  const response = await fetch(API + path, options);
  let data = {};
  try { data = await response.json(); } catch (_) {}
  if (!response.ok) throw new Error(data.error || ("HTTP " + response.status));
  return data;
}

function showFinal(path) {
  if (!path) return;
  finalPath = path;
  el("final-path").textContent = path;
  el("final").classList.remove("hidden");
}

function showNotice(kind, text, hint, action) {
  const card = el("notice");
  card.classList.toggle("stop", kind === "stop");
  el("notice-title").textContent = kind === "stop" ? "Пауза" : "Не получилось";
  el("notice-badge").textContent = kind === "stop" ? "остановлено" : "ошибка";
  el("notice-badge").className = "badge " + (kind === "stop" ? "warn" : "err");
  el("notice-text").textContent = text;
  el("notice-hint").textContent = hint;
  el("retry").textContent = action;
  card.classList.remove("hidden");
  requestAnimationFrame(() => card.focus());
}

function hideNotice() {
  el("notice").classList.add("hidden");
}

function hideQuestion() {
  pendingQuestion = null;
  el("answer-text").value = "";
  el("chat").innerHTML = "";
  el("chat").classList.add("hidden");
  el("question").classList.add("hidden");
}

function addChat(role, text) {
  const chat = el("chat");
  chat.classList.remove("hidden");
  const msg = document.createElement("div");
  msg.className = "msg " + role;
  msg.textContent = text;
  chat.appendChild(msg);
  chat.scrollTop = chat.scrollHeight;
}

let typingEl = null;

function setChatPending(on) {
  el("answer-text").disabled = on;
  el("send-answer").disabled = on;
  el("yes").disabled = on;
  el("no").disabled = on;
  if (on) {
    if (!typingEl) {
      typingEl = document.createElement("div");
      typingEl.className = "msg agent typing";
      typingEl.textContent = "агент печатает…";
      el("chat").classList.remove("hidden");
      el("chat").appendChild(typingEl);
      el("chat").scrollTop = el("chat").scrollHeight;
    }
  } else if (typingEl) {
    typingEl.remove();
    typingEl = null;
  }
}

function openList() {
  const trigger = el("source-trigger");
  if (trigger.disabled) return;
  el("source-list").hidden = false;
  trigger.setAttribute("aria-expanded", "true");
  const selected = el("source-list").querySelector('[aria-selected="true"]')
    || el("source-list").firstElementChild;
  if (selected) selected.focus();
}

function closeList(refocus) {
  el("source-list").hidden = true;
  el("source-trigger").setAttribute("aria-expanded", "false");
  if (refocus) el("source-trigger").focus();
}

function focusOption(delta) {
  const options = [...el("source-list").querySelectorAll('[role="option"]')];
  if (!options.length) return;
  let index = options.indexOf(document.activeElement);
  index = index < 0 ? 0 : (index + delta + options.length) % options.length;
  options[index].focus();
}

function selectSource(name) {
  currentSource = name;
  renderSources();
  closeList(false);
  el("source-trigger").focus();
}

function renderSources() {
  el("source-value").textContent = currentSource || "нет mp4 в MONTAZ";
  const list = el("source-list");
  list.innerHTML = "";
  sources.forEach((name, index) => {
    const item = document.createElement("li");
    item.id = "source-" + index;
    item.setAttribute("role", "option");
    item.setAttribute("aria-selected", String(name === currentSource));
    item.tabIndex = -1;
    item.textContent = name;
    item.addEventListener("click", () => selectSource(name));
    list.appendChild(item);
  });
  syncControls();
}

async function loadSources() {
  try {
    const data = await api("/api/sources");
    sources = Array.isArray(data.sources) ? data.sources : [];
    if (!sources.includes(currentSource)) currentSource = sources[0] || null;
    renderSources();
  } catch (_) {
    setStatus("daemon: нет связи", "err");
  }
}

async function checkLLM() {
  const pill = el("llm-check");
  pill.className = "status llm";
  pill.textContent = "Qwen: проверка…";
  try {
    const result = await api("/api/llm");
    const loaded = Array.isArray(result.loaded) ? result.loaded : [];
    if (result.ok) {
      pill.className = "status llm ok";
      pill.textContent = "Qwen: ok";
      pill.title = result.base + " · " + result.model
        + (loaded.length ? " · загружен: " + loaded.join(", ") : "");
    } else {
      pill.className = "status llm err";
      pill.textContent = "Qwen: нет связи";
      pill.title = (result.base || "") + " · " + (result.error || "");
    }
  } catch (e) {
    pill.className = "status llm err";
    pill.textContent = "Qwen: нет связи";
    pill.title = String(e);
  }
}

async function loadStatus() {
  try {
    const status = await api("/api/status");
    statusRetries = 0;
    outPath = status.out || "";
    if (status.brief && !el("brief").value) el("brief").value = status.brief;
    el("info").textContent = outPath ? "OUT: " + outPath : "";
    if (status.running) {
      setRunning(true);
      hideNotice();
      setStatus("монтаж идёт", "busy");
      el("state-text").textContent = "Идёт монтаж: " + (status.source || "");
    } else if (status.error) {
      setRunning(false);
      setStatus("ошибка", "err");
      el("state-text").textContent = status.error;
      showNotice("error", status.error,
                 status.error_hint || "Нажми «Повторить». Поле «Что учесть» не меняй.",
                 "Повторить");
    } else if (status.final) {
      setRunning(false);
      finishStages();
      hideNotice();
      setStatus("готово", "ok");
      el("state-text").textContent = "Готово. Финал в OUT.";
      showFinal(status.final);
      setProgress(100);
    } else {
      setRunning(false);
      hideNotice();
      setStatus("daemon на связи", "ok");
    }
  } catch (_) {
    setStatus("daemon: нет связи", "err");
    if (statusRetries++ < 10) setTimeout(loadStatus, 1000);
  }
}

async function answer(value) {
  if (!pendingQuestion || answering) return;
  const text = String(value || "").trim();
  if (!text) return;
  answering = true;
  addChat("user", text);
  el("answer-text").value = "";
  try {
    await api("/api/answer", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ answer: text }),
    });
  } catch (e) {
    addChat("agent", "Не удалось отправить: " + e.message);
  } finally {
    answering = false;
  }
}

function sendAnswer() {
  const input = el("answer-text");
  const text = input.value.trim();
  if (!text) return;
  answer(text);
}

async function start() {
  if (!currentSource || running) return;
  el("final").classList.add("hidden");
  hideQuestion();
  lines = [];
  el("log").textContent = "";
  try {
    await api("/api/jobs", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ source: currentSource, brief: el("brief").value.trim() }),
    });
  } catch (e) {
    logLine("Не удалось запустить: " + e.message);
  }
}

function handleEvent(event) {
  switch (event.type) {
    case "job_started":
      lines = [];
      el("log").textContent = "";
      el("final").classList.add("hidden");
      hideQuestion();
      hideNotice();
      resetStages();
      setProgress(0);
      startIndeterminate();
      setRunning(true);
      setStatus("монтаж идёт", "busy");      el("state-text").textContent = "Идёт монтаж: " + event.source;
      break;
    case "stage":
      setStage(event.stage, event.text);
      break;    case "log":
      logLine(event.line);
      break;
    case "progress":
      setProgress(event.percent);
      break;
    case "question":
      pendingQuestion = event;
      el("qtext").textContent = event.prompt;
      el("answer-text").value = "";
      el("chat").innerHTML = "";
      el("chat").classList.add("hidden");
      typingEl = null;
      setChatPending(false);
      el("question").classList.remove("hidden");
      setStatus("нужен ответ", "busy");
      el("state-text").textContent = "Ждёт ответа.";
      requestAnimationFrame(() => {
        el("answer-text").focus();
        el("question").scrollIntoView({ behavior: "smooth", block: "nearest" });
      });
      break;
    case "chat":
      setChatPending(false);
      addChat("agent", event.text);
      break;
    case "chat_pending":
      setChatPending(Boolean(event.on));
      break;
    case "answer":
      setChatPending(false);
      hideQuestion();
      setStatus("монтаж идёт", "busy");
      el("state-text").textContent = "Монтаж идёт.";
      break;
    case "done":
      setRunning(false);
      finishStages();
      hideNotice();
      setStatus("готово", "ok");
      el("state-text").textContent = "Готово. Финал в OUT.";
      showFinal(event.final);
      setProgress(100);
      requestAnimationFrame(() => el("final").focus());
      break;
    case "aborted":
      setRunning(false);
      failStages();
      stopIndeterminate();
      hideQuestion();
      setStatus("остановлено", "err");
      el("state-text").textContent = event.message;
      showNotice("stop", event.message,
                 "Поправь и нажми «Продолжить» — этап продолжится с этого места. Поле «Что учесть» не меняй.",
                 "Продолжить");
      logLine("ОСТАНОВЛЕНО: " + event.message);
      break;
    case "error":
      setRunning(false);
      failStages();
      stopIndeterminate();
      setStatus("ошибка", "err");
      el("state-text").textContent = event.human || "Монтаж остановился.";
      showNotice("error", event.human || "Монтаж остановился.",
                 event.hint || "Нажми «Повторить». Поле «Что учесть» не меняй.",
                 "Повторить");
      logLine("ОШИБКА: " + event.message);
      break;
  }
}

function connectEvents() {
  if (events) events.close();
  events = new EventSource(API + "/api/events");
  events.onopen = () => {
    setStatus("daemon на связи", "ok");
    loadSources();
    loadStatus();
  };
  events.onerror = () => setStatus("daemon: переподключение", "err");
  events.onmessage = (message) => {
    try { handleEvent(JSON.parse(message.data)); } catch (_) {}
  };
}

const trigger = el("source-trigger");
const list = el("source-list");

trigger.addEventListener("click", () => {
  if (trigger.disabled) return;
  if (list.hidden) openList(); else closeList(true);
});

trigger.addEventListener("keydown", (event) => {
  if (event.key === "ArrowDown" || event.key === "ArrowUp") {
    event.preventDefault();
    if (list.hidden) openList();
    else focusOption(event.key === "ArrowDown" ? 1 : -1);
  } else if (event.key === "Enter" || event.key === " ") {
    event.preventDefault();
    if (list.hidden) openList();
    else {
      const selected = list.querySelector('[aria-selected="true"]') || list.firstElementChild;
      if (selected) selectSource(selected.textContent);
    }
  } else if (event.key === "Escape") {
    closeList(true);
  }
});

list.addEventListener("keydown", (event) => {
  const options = [...list.querySelectorAll('[role="option"]')];
  const index = options.indexOf(document.activeElement);
  if (event.key === "ArrowDown") {
    event.preventDefault();
    focusOption(1);
  } else if (event.key === "ArrowUp") {
    event.preventDefault();
    focusOption(-1);
  } else if (event.key === "Home") {
    event.preventDefault();
    if (options[0]) options[0].focus();
  } else if (event.key === "End") {
    event.preventDefault();
    if (options.length) options[options.length - 1].focus();
  } else if (event.key === "Enter" || event.key === " ") {
    event.preventDefault();
    if (index >= 0) selectSource(options[index].textContent);
  } else if (event.key === "Escape") {
    event.preventDefault();
    closeList(true);
  } else if (event.key === "Tab") {
    closeList(false);
  }
});

document.addEventListener("click", (event) => {
  if (!event.target.closest(".field")) closeList(false);
});

el("start").addEventListener("click", start);
el("retry").addEventListener("click", start);
el("llm-check").addEventListener("click", checkLLM);
el("journal").addEventListener("click", () => {
  el("log").scrollIntoView({ behavior: "smooth", block: "center" });
  el("log").focus();
});
el("answer-form").addEventListener("submit", (event) => {
  event.preventDefault();
  sendAnswer();
});
el("yes").addEventListener("click", () => answer("да"));
el("no").addEventListener("click", () => answer("нет"));
el("clear").addEventListener("click", () => { lines = []; el("log").textContent = EMPTY_LOG; });
el("open-final").addEventListener("click", async () => {
  if (window.__TAURI__ && window.__TAURI__.core) {
    try { await window.__TAURI__.core.invoke("open_final"); } catch (e) { logLine(String(e)); }
  } else if (finalPath) {
    logLine("Финал: " + finalPath);
  }
});
el("open-out").addEventListener("click", async () => {
  if (window.__TAURI__ && window.__TAURI__.core) {
    try { await window.__TAURI__.core.invoke("open_out"); } catch (e) { logLine(String(e)); }
  } else if (outPath) {
    logLine("OUT: " + outPath);
  }
});

document.addEventListener("keydown", (event) => {
  if ((event.metaKey || event.ctrlKey) && event.key === "Enter" && !running) {
    event.preventDefault();
    start();
  }
});

el("log").textContent = EMPTY_LOG;
setRunning(false);
connectEvents();
loadSources();
loadStatus();
checkLLM();
