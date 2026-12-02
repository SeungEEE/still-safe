// 기록 패널: 날짜 고르기, 최근 10개 + 더보기, 고른 날짜 CSV 내려받기, 요약 한 줄.
//
// 데이터
//   Pi C 웹 서버(deploy/web_server.py)로 열었을 때: /logs/index.json 으로 Pi C 날짜와 파일 목록을 받고,
//     고른 날짜의 CSV 전체를 읽어 그린다. 오늘을 보고 있으면 MQTT 로 새 기록이 올 때마다 다시 읽는다.
//   /logs 가 없을 때(노트북 npm run dev): MQTT 로 받은 최근 기록(최대 50개)만 그린다. 날짜·다운로드는 꺼짐.
// "오늘"은 접속한 기기 시계가 아니라 Pi C 날짜 (중앙이 파일 이름을 정하는 기준과 같음).

import { LOG_FILES_REFRESH_MS, LOG_FILES_URL, REC_URL } from "./config";
import { openPlayer } from "./player";
import { type Level, type LogEvent, type LogSnapshot, LEVEL_NAME, countEvents, eventText, parseCsvLog } from "./state";

const CLIP_MATCH_MS = 3000;   // 위험 줄 시각과 녹화 사건 시각이 이만큼 안이면 같은 사건으로 봄

const SHOW = 10;          // 접혀 있을 때
const SHOW_MAX = 500;     // 펼쳤을 때 화면에 그리는 최대 수 (나머지는 CSV 로)

// 단계 변화가 아닌 기록의 아이콘 (index.html 의 <symbol>)
const KIND_ICON: Record<string, string> = {
  start: "#i-server",
  device: "#i-chip",
  machine: "#i-motor",
  restart: "#i-play",
  esp32: "#i-alert",
};

const SUMMARY: [key: string, label: string, tone: string][] = [
  ["danger", "위험", "l3"],
  ["warning", "경고", "l2"],
  ["caution", "주의", "l1"],
  ["restart_ok", "재가동", ""],
  ["restart_fail", "재가동 거부", ""],
  ["device_lost", "장치 끊김", "l3"],
];

function $<T extends HTMLElement = HTMLElement>(id: string): T {
  return document.getElementById(id) as T;
}

let serverOk = false;              // /logs 를 쓸 수 있음
let today: string | null = null;   // Pi C 오늘 날짜
let files: string[] = [];          // 받을 수 있는 날짜 파일 (새 것부터)
let selected: string | null = null;
let events: LogEvent[] = [];       // 고른 날짜의 기록 (오래된 것부터)
let snap: LogSnapshot | null = null;
let expanded = false;
let note = "";
let loadSeq = 0;                   // 늦게 도착한 옛 응답을 버리기 위한 번호
let reloadTimer: number | undefined;
let clips: { id: string; at: number }[] = [];   // 블랙박스 녹화 (recorder), at = 사건 시각(ms, Pi C 시계)

// "2026-12-02 14:30:11" 이나 녹화 id "2026-12-02_143011_..." 의 시각 (같은 Pi C 시계끼리 비교하므로 시간대는 상관없음)
const timeOf = (s: string) => Date.parse(`${s.slice(0, 10)}T${s.slice(11, 19)}`);
const clipTimeOf = (id: string) => Date.parse(`${id.slice(0, 10)}T${id.slice(11, 13)}:${id.slice(13, 15)}:${id.slice(15, 17)}`);

function clipFor(e: LogEvent): string | null {
  const at = timeOf(e.time);
  let best: { id: string; d: number } | null = null;
  for (const c of clips) {
    const d = Math.abs(c.at - at);
    if (d <= CLIP_MATCH_MS && (!best || d < best.d)) best = { id: c.id, d };
  }
  return best?.id ?? null;
}

// ---------- 그리기 ----------

function iconSvg(href: string): SVGSVGElement {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("class", "ic");
  svg.setAttribute("aria-hidden", "true");
  const use = document.createElementNS("http://www.w3.org/2000/svg", "use");
  use.setAttribute("href", href);
  svg.append(use);
  return svg;
}

function row(e: LogEvent, date: string | null): HTMLLIElement {
  const li = document.createElement("li");
  const isLevel = e.kind === "level" && e.level !== null && e.level >= 0 && e.level <= 3;
  li.className = isLevel ? `log-row lv-row l${e.level}` : "log-row minor";

  const time = document.createElement("time");
  // 고른 날짜의 것은 시각만, 다른 날짜(MQTT 대체 모드에서 섞일 때)는 월-일까지
  time.textContent = date && e.time.startsWith(date) ? e.time.slice(11) : e.time.slice(5, 16);

  const mark = document.createElement("span");
  mark.className = "log-mark";
  if (isLevel) {
    const lv = document.createElement("span");
    lv.className = `lv l${e.level}`;
    lv.textContent = LEVEL_NAME[e.level as Level];
    mark.append(lv);
  } else {
    const lock = e.kind === "machine" && e.code.endsWith("latched");   // latched / unlatched
    mark.append(iconSvg(lock ? "#i-lock" : KIND_ICON[e.kind] ?? "#i-alert"));
  }

  const text = document.createElement("span");
  text.className = "log-text";
  text.textContent = eventText(e);

  li.append(time, mark, text);

  // 블랙박스: 3단계 줄에 그 순간 녹화가 있으면 [▶ 영상]
  if (isLevel && e.level === 3) {
    const id = clipFor(e);
    if (id) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "clip-btn";
      btn.append(iconSvg("#i-play"), "영상");
      btn.setAttribute("aria-label", `${time.textContent} 녹화 보기`);
      btn.addEventListener("click", () => openPlayer(id, `${e.time.slice(11)} ${text.textContent}`, btn));
      li.append(btn);
    }
  }
  return li;
}

function render() {
  const fallback = !serverOk;
  const date = fallback ? snap?.date ?? null : selected;

  // 요약 한 줄 (대체 모드는 중앙이 센 오늘 요약)
  const counts = fallback ? snap?.counts ?? {} : countEvents(events);
  const sum = $("log-sum");
  sum.replaceChildren();
  SUMMARY.forEach(([key, label, tone], i) => {
    const n = counts[key] ?? 0;
    if (i) sum.append(" · ");
    const s = document.createElement("span");
    s.className = n > 0 && tone ? `sum ${tone}` : "sum";
    s.textContent = `${label} ${n}`;
    sum.append(s);
  });

  // 목록 (새 것이 위)
  const all = events.slice().reverse();
  const shown = all.slice(0, expanded ? SHOW_MAX : SHOW);
  const list = $("log-list");
  list.classList.toggle("open", expanded);
  if (shown.length) list.replaceChildren(...shown.map((e) => row(e, date)));
  else {
    const li = document.createElement("li");
    li.className = "log-empty";
    li.textContent = note || "아직 기록이 없어요";
    list.replaceChildren(li);
  }

  // 더보기 / 접기
  const more = $<HTMLButtonElement>("log-more");
  more.hidden = all.length <= SHOW;
  more.textContent = expanded ? "접기" : `더보기 (${all.length - SHOW}개 더)`;
  more.setAttribute("aria-expanded", String(expanded));

  // 안내 (목록이 있을 때만, 없으면 빈 줄에 보여 줌)
  const noteEl = $("log-note");
  const tooMany = expanded && all.length > SHOW_MAX ? `화면에는 최근 ${SHOW_MAX}개까지 보여요. 전체는 CSV로 받아 보세요.` : "";
  noteEl.textContent = shown.length ? [note, tooMany].filter(Boolean).join(" ") : "";
  noteEl.hidden = !noteEl.textContent;

  // 날짜 고르기, 다운로드
  const pick = $<HTMLSelectElement>("log-date");
  pick.disabled = fallback || files.length === 0;
  const dl = $<HTMLAnchorElement>("log-download");
  const name = selected ? `${selected}.csv` : "";
  if (!fallback && selected && files.includes(name)) {
    dl.href = `${LOG_FILES_URL}${name}`;
    dl.setAttribute("download", name);
    dl.removeAttribute("aria-disabled");
    dl.title = `${selected} 기록 내려받기 (CSV)`;
  } else {
    dl.removeAttribute("href");
    dl.removeAttribute("download");
    dl.setAttribute("aria-disabled", "true");
    dl.title = "내려받을 기록이 없어요";
  }
}

function renderDates() {
  const pick = $<HTMLSelectElement>("log-date");
  const dates = files.map((f) => f.slice(0, 10));
  if (today && !dates.includes(today)) dates.unshift(today);   // 오늘 파일이 아직 없어도 고를 수 있게
  pick.replaceChildren(
    ...dates.map((d) => {
      const o = document.createElement("option");
      o.value = d;
      o.textContent = d === today ? `${d.slice(5)} (오늘)` : d.slice(5);
      return o;
    }),
  );
  if (selected) pick.value = selected;
}

// ---------- 불러오기 ----------

async function load() {
  const seq = ++loadSeq;
  if (!serverOk) {
    events = snap?.events ?? [];
    // 날짜 칸이 지난 날짜로 남아 있어도 목록은 MQTT 최근 기록이라는 걸 알린다
    note = "기록 파일에 연결하지 못해서, 중앙이 보낸 최근 기록만 보여요.";
    render();
    return;
  }
  const name = `${selected}.csv`;
  if (!files.includes(name)) {
    events = [];
    note = selected === today ? "오늘 기록이 아직 없어요. 중앙이 첫 기록을 남기면 보여요." : "이 날짜의 기록이 없어요.";
    render();
    return;
  }
  try {
    const res = await fetch(`${LOG_FILES_URL}${name}`, { cache: "no-store" });
    if (!res.ok) throw new Error(String(res.status));
    const text = await res.text();
    if (seq !== loadSeq) return;
    events = parseCsvLog(text);
    note = "";
  } catch {
    if (seq !== loadSeq) return;
    events = [];
    note = "기록 파일을 읽지 못했어요. 잠시 뒤 다시 시도해요.";
  }
  render();
}

async function refreshClips() {
  try {
    const res = await fetch(`${REC_URL}index.json`, { cache: "no-store" });
    if (!res.ok) throw new Error(String(res.status));
    const data = (await res.json()) as { events?: unknown };
    clips = (Array.isArray(data.events) ? data.events : [])
      .filter((x): x is string => typeof x === "string" && /^\d{4}-\d{2}-\d{2}_\d{6}_/.test(x))
      .map((id) => ({ id, at: clipTimeOf(id) }));
  } catch {
    clips = [];                               // 녹화가 없거나 서버에 /recordings 가 없으면 ▶ 없이
  }
}

async function refreshIndex() {
  await refreshClips();
  try {
    const res = await fetch(`${LOG_FILES_URL}index.json`, { cache: "no-store" });
    if (!res.ok) throw new Error(String(res.status));
    const data: unknown = await res.json();
    const { today: t, files: f } = (data ?? {}) as { today?: unknown; files?: unknown };
    if (typeof t !== "string" || !Array.isArray(f)) throw new Error("형식");
    const recovered = !serverOk;              // 직전까지 /logs 를 못 써서 MQTT 기록을 보여 주고 있었음
    const wasToday = selected === null || selected === today;
    serverOk = true;
    today = t;
    files = f.filter((x): x is string => typeof x === "string");
    let moved = false;
    if (wasToday) {
      moved = selected !== today;             // 오늘을 보고 있었으면 날짜가 바뀌어도(자정) 오늘을 따라감
      selected = today;
    } else if (!files.includes(`${selected}.csv`)) {
      selected = today;                       // 보던 지난 날짜 파일이 지워졌으면(보관 기간) 오늘로
      expanded = false;
      moved = true;
    }
    renderDates();
    // 다시 읽는 경우: 오늘(계속 바뀜), 연결 복구(목록이 MQTT 기록이었음), 날짜가 바뀜. 그 밖의 지난 날짜는 그대로
    if (selected === today || recovered || moved) await load();
    else render();
  } catch {
    serverOk = false;
    files = [];
    load();
  }
}

// ---------- 바깥에서 부르는 것 ----------

// 중앙이 MQTT 로 최근 기록을 보낼 때마다 (stillsafe/central/log)
export function onLogSnapshot(s: LogSnapshot) {
  snap = s;
  if (!serverOk) {
    load();
    return;
  }
  // 오늘을 보고 있으면 파일을 다시 읽는다 (새 기록이 한꺼번에 와도 한 번만)
  if (selected === today) {
    clearTimeout(reloadTimer);
    reloadTimer = window.setTimeout(refreshIndex, 500);
  }
}

export function initLogView() {
  $<HTMLSelectElement>("log-date").addEventListener("change", (e) => {
    selected = (e.target as HTMLSelectElement).value;
    expanded = false;
    load();
  });
  $("log-more").addEventListener("click", () => {
    expanded = !expanded;
    render();
    if (!expanded) $("log").scrollIntoView({ block: "nearest" });
  });
  render();
  refreshIndex();
  setInterval(refreshIndex, LOG_FILES_REFRESH_MS);
}
