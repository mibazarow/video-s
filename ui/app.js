const params = new URLSearchParams(location.search);
const API = params.get("api") || "http://127.0.0.1:8765";
const el = (id) => document.getElementById(id);
let events = null;
let running = false;
let lines = [];
let pendingQuestion = null;

function setStatus(text, kind) {
  el("status-text").textContent = text;
  const dot = el("dot");
  dot.className = "dot" + (kind ? " " + kind : "");
}

function setRunning(value) {
  running = value;
  el("start").disabled = value || !el("source").value;
  el("source").disabled = value;
}

function logLine(text) {
  lines.push(text);
  if (lines.length > 800) lines = lines.slice(-800);
  const log = el("log");
  log.textContent = lines.join("\n");
  log.scrollTop = log.scrollHeight;
}

function setProgress(percent) {
  const p = Math.max(0, Math.min(100, Number(percent) || 0));
  el("bar").style.width = p + "%";
  el("pct").textContent = p + "%";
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
  el("final-path").textContent = path;
  el("final").classList.remove("hidden");
}

function hideQuestion() {
  pendingQuestion = null;
  el("question").classList.add("hidden");
}

async function answer(value) {
  if (!pendingQuestion) return;
  hideQuestion();
  try {
    await api("/api/answer", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ answer: value }),
    });
    logLine("> " + value);
  } catch (e) {
    logLine("Не удалось ответить: " + e.message);
  }
}

function handleEvent(event) {
  switch (event.type) {
    case "job_started":
      lines = [];
      el("log").textContent = "";
      el("final").classList.add("hidden");
      hideQuestion();
      setProgress(0);
      setRunning(true);
      setStatus("монтаж идёт", "busy");
      el("state-text").textContent = "Идёт монтаж: " + event.source;
      break;
    case "log":
      logLine(event.line);
      break;
    case "progress":
      setProgress(event.percent);
      break;
    case "question":
      pendingQuestion = event;
      el("qtext").textContent = event.prompt;
      el("question").classList.remove("hidden");
      setStatus("нужен ответ", "busy");
      break;
    case "answer":
      hideQuestion();
      setStatus("монтаж идёт", "busy");
      break;
    case "done":
      setRunning(false);
      setStatus("готово", "ok");
      el("state-text").textContent = "Готово. Финал в OUT.";
      showFinal(event.final);
      setProgress(100);
      break;
    case "error":
      setRunning(false);
      setStatus("ошибка", "err");
      el("state-text").textContent = event.message;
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

async function loadSources() {
  try {
    const data = await api("/api/sources");
    const select = el("source");
    select.innerHTML = "";
    if (!data.sources.length) {
      const option = document.createElement("option");
      option.textContent = "нет mp4 в MONTAZ";
      option.value = "";
      select.appendChild(option);
    } else {
      for (const name of data.sources) {
        const option = document.createElement("option");
        option.value = name;
        option.textContent = name;
        select.appendChild(option);
      }
    }
    setRunning(running);
  } catch (e) {
    setStatus("daemon: нет связи", "err");
  }
}

let statusRetries = 0;
async function loadStatus() {
  try {
    const status = await api("/api/status");
    statusRetries = 0;
    el("info").textContent = "OUT: " + status.out;
    if (status.running) {
      setRunning(true);
      setStatus("монтаж идёт", "busy");
    } else if (status.error) {
      setStatus("ошибка", "err");
      el("state-text").textContent = status.error;
    } else if (status.final) {
      setStatus("готово", "ok");
      showFinal(status.final);
    } else {
      setStatus("daemon на связи", "ok");
    }
  } catch (_) {
    setStatus("daemon: нет связи", "err");
    if (statusRetries++ < 10) setTimeout(loadStatus, 1000);
  }
}

async function start() {
  const source = el("source").value;
  if (!source) return;
  el("final").classList.add("hidden");
  hideQuestion();
  lines = [];
  el("log").textContent = "";
  try {
    await api("/api/jobs", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ source }),
    });
  } catch (e) {
    logLine("Не удалось запустить: " + e.message);
  }
}

el("start").addEventListener("click", start);
el("yes").addEventListener("click", () => answer("да"));
el("no").addEventListener("click", () => answer("нет"));
el("clear").addEventListener("click", () => { lines = []; el("log").textContent = ""; });
el("open-out").addEventListener("click", async () => {
  if (window.__TAURI__ && window.__TAURI__.core) {
    try { await window.__TAURI__.core.invoke("open_out"); } catch (e) { logLine(String(e)); }
  } else {
    logLine("OUT откроется в приложении.");
  }
});

connectEvents();
loadSources();
loadStatus();
