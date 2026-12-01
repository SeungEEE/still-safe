import mqtt from "mqtt";
import "./style.css";
import {
  CAM_RETRY_MS, CAMS, CMD_TOPIC, CONFIRM_MS, CONTROL, FALL_TOPIC, HAND_TOPIC, MQTT_URL, RESULT_TOPIC,
  RESULT_WAIT_MS, SCREEN_AUTO_QUERY, STALE_MS, STATE_TOPIC, VIEW,
} from "./config";
import {
  type CentralState, type FallMsg, type HandMsg, type Level,
  LEVEL_NAME, LEVEL_TITLE, ZONE_TEXT, parseFall, parseHand, parseResult, parseState, reasonText, restartReasonText,
} from "./state";

const MAX_LOG = 20;

function $<T extends HTMLElement = HTMLElement>(id: string): T {
  const el = document.getElementById(id);
  if (!el) throw new Error(`#${id} 없음`);
  return el as T;
}

const timeText = (d: Date) => d.toLocaleTimeString("ko-KR", { hour12: false, hour: "2-digit", minute: "2-digit", second: "2-digit" });

// ---------- 한 화면 모드 ----------
// <html class="screen"> 이면 스크롤 없이 화면을 꽉 채우는 배치 (style.css 맨 아래)

const screenAuto = window.matchMedia(SCREEN_AUTO_QUERY);
function applyView() {
  const on = VIEW === "screen" || (VIEW !== "full" && screenAuto.matches);
  document.documentElement.classList.toggle("screen", on);
}
screenAuto.addEventListener("change", applyView);
applyView();

// ---------- 시계 ----------
setInterval(() => ($("clock").textContent = timeText(new Date())), 1000);
$("clock").textContent = timeText(new Date());

// ---------- 숫자 카드 ----------

type Tone = "" | "ok" | "warn" | "bad" | "blue" | "off";

function setKpi(id: string, value: string, unit: string, sub: string, tone: Tone) {
  const el = $(id);
  el.className = tone ? `kpi ${tone}` : "kpi";
  el.querySelector(".kpi-value b")!.textContent = value;
  el.querySelector(".kpi-value small")!.textContent = unit;
  el.querySelector(".kpi-sub")!.textContent = sub;
}

// ---------- 장치 목록 ----------

function setDevice(id: string, ok: boolean | null, sub?: string) {
  const value = $(id);
  const row = value.closest("li")!;
  row.className = ok === true ? "ok" : ok === false ? "bad" : "";
  value.textContent = ok === true ? "정상" : ok === false ? "끊김" : "확인 중";
  if (sub !== undefined) row.querySelector("small")!.textContent = sub;
}

// ---------- 기록 표 ----------

function addLog(level: Level, reason: string) {
  const body = $("log-body");
  body.querySelector(".empty")?.remove();
  const tr = document.createElement("tr");
  const tTime = document.createElement("td");
  tTime.textContent = timeText(new Date());
  const tLevel = document.createElement("td");
  const lv = document.createElement("span");
  lv.className = `lv l${level}`;
  lv.textContent = LEVEL_NAME[level];
  tLevel.append(lv);
  const tWhat = document.createElement("td");
  tWhat.textContent = reasonText(reason);
  tr.append(tTime, tLevel, tWhat);
  body.prepend(tr);
  while (body.children.length > MAX_LOG) body.lastElementChild?.remove();
}

// ---------- 중앙 상태 ----------

let lastKey: string | null = null;

function renderState(s: CentralState) {
  const level = s.level;

  const banner = $("banner");
  banner.className = `banner l${level}`;
  $("banner-ic").setAttribute("href", level === 0 ? "#i-shield" : "#i-alert");
  $("banner-title").textContent = LEVEL_TITLE[level];
  $("banner-reason").textContent = reasonText(s.reason);
  banner.querySelectorAll<HTMLElement>(".steps li").forEach((li) => {
    const step = Number(li.dataset.step);
    li.classList.toggle("on", step <= level);
    li.classList.toggle("current", step === level);
  });

  // 기계 카드: 모터 + 잠금
  const lock = s.latched === true ? "정지 잠김" : s.latched === false ? "잠금 풀림" : "잠금 확인 중";
  if (s.motor === true) setKpi("kpi-machine", "돌아가는 중", "", lock, "blue");
  else if (s.motor === false) setKpi("kpi-machine", "멈춤", "", lock, ""); // 멈춤·잠김은 평소 상태라 회색
  else setKpi("kpi-machine", "-", "", "ESP32 확인 중", "off");

  setDevice("dev-central", true);
  setDevice("dev-hand", s.devices.hand);
  setDevice("dev-fall", s.devices.fall);
  setDevice("dev-esp32", s.devices.esp32);

  const key = `${level}:${s.reason}`;
  if (key !== lastKey) {
    addLog(level, s.reason);
    lastKey = key;
  }

  lastState = s;
  updateRestart();
}

// ---------- Pi A·B 메시지 (보여 주기용) ----------

const inferText = (ms?: number) => (typeof ms === "number" ? `추론 ${Math.round(ms)}ms` : "");
let handAt = 0;
let fallAt = 0;

function renderHand(m: HandMsg) {
  handAt = Date.now();
  const tone: Tone = m.signal.inner ? "bad" : m.signal.middle ? "warn" : "ok";
  const sub = m.signal.inner ? "기계를 멈춰야 해요" : m.signal.middle ? "손이 가까워요" : "작업대에서 떨어져 있어요";
  setKpi("kpi-hand", ZONE_TEXT[m.zone] ?? m.zone, "", sub, tone);
  $("sub-hand").textContent = ["Pi A", inferText(m.infer_ms)].filter(Boolean).join(" · ");
}

function renderFall(m: FallMsg) {
  fallAt = Date.now();
  const enough = m.people >= 2;
  setKpi("kpi-people", String(m.people), "명", enough ? "2인 1조 지키는 중" : "2명 이상 있어야 해요", enough ? "ok" : "warn");

  if (m.signal.fall) setKpi("kpi-fall", "감지", "", `누운 지 ${m.lying_sec.toFixed(1)}초`, "bad");
  else if (m.lying) setKpi("kpi-fall", m.lying_sec.toFixed(1), "초", "누워 있어요 · 5초면 확정", "warn");
  else setKpi("kpi-fall", "없음", "", "모두 서 있어요", "ok");

  $("sub-fall").textContent = ["Pi B", inferText(m.infer_ms)].filter(Boolean).join(" · ");
}

// 메시지가 끊긴 장치의 카드는 회색으로 (마지막 값을 믿지 않게)
setInterval(() => {
  const now = Date.now();
  if (handAt && now - handAt > STALE_MS) setKpi("kpi-hand", "-", "", "Pi A 메시지가 없어요", "off");
  if (fallAt && now - fallAt > STALE_MS) {
    setKpi("kpi-people", "-", "", "Pi B 메시지가 없어요", "off");
    setKpi("kpi-fall", "-", "", "Pi B 메시지가 없어요", "off");
  }
}, 500);

// ---------- 중앙 응답 없음 ----------
// 중앙은 retain 으로 발행하므로 중앙이 꺼져도 마지막 상태가 남는다.
// 그래서 "받은 지 얼마나 됐나"로 살아 있는지 판단한다.

let brokerOk = false;
let lastReceived = 0;
let centralLive = false;              // 중앙 상태를 3초 안에 받고 있음
let lastState: CentralState | null = null;

function checkStale() {
  const stale = Date.now() - lastReceived > STALE_MS;
  if (!brokerOk) {
    $("stale-title").textContent = "서버에 연결하고 있어요";
    $("stale-text").textContent = `${MQTT_URL} 에 다시 연결하는 중이에요. 같은 와이파이에 연결돼 있는지 확인해 주세요.`;
  } else {
    $("stale-title").textContent = "중앙 응답이 없어요";
    $("stale-text").textContent = "3초 넘게 상태를 받지 못했어요. 화면에 보이는 건 마지막 상태예요.";
  }
  if (lastReceived && stale) setDevice("dev-central", false);
  $("stale").hidden = brokerOk && !stale;
  centralLive = brokerOk && !stale;
  updateRestart();
}
setInterval(checkStale, 500);

// ---------- 재가동 버튼 (?control=1, 7인치 화면) ----------
// 실수로 눌리지 않게 두 번 눌러야 보낸다. 버튼은 요청만 보내고, 시작할지는 중앙이 조건을 보고 정한다.
// 버튼을 막아 두는 것(0단계가 아님 등)은 안내용이고, 진짜 안전 확인은 중앙과 ESP32가 한다.

const restartBtn = $<HTMLButtonElement>("restart");
const restartLabel = $("restart-label");
let armedTimer: number | null = null;   // 한 번 누른 뒤 두 번째 누름을 기다리는 중
let waitTimer: number | null = null;    // 요청을 보내고 중앙 답을 기다리는 중
let toastTimer: number | null = null;

function toast(text: string, tone: "ok" | "bad") {
  const el = $("toast");
  el.textContent = text;
  el.className = `toast ${tone}`;
  el.hidden = false;
  if (toastTimer !== null) clearTimeout(toastTimer);
  toastTimer = window.setTimeout(() => (el.hidden = true), 4000);
}

function disarm() {
  if (armedTimer !== null) clearTimeout(armedTimer);
  armedTimer = null;
}

function updateRestart() {
  if (!CONTROL) return;
  const s = lastState;
  const running = s?.motor === true;
  const can = centralLive && s !== null && s.level === 0 && !running && waitTimer === null;
  if (!can) disarm();

  restartBtn.disabled = !can;
  restartBtn.classList.toggle("armed", armedTimer !== null);
  restartLabel.textContent =
    waitTimer !== null ? "보내는 중" :
    running ? "돌아가는 중" :
    armedTimer !== null ? "한 번 더 누르면 시작" :
    "기계 다시 돌리기";
}

function onRestartResult(ok: boolean, reason: string | null, by: string) {
  if (waitTimer !== null) clearTimeout(waitTimer);
  waitTimer = null;
  const who = by === "switch" ? "시작 스위치: " : "";
  toast(ok ? `${who}기계를 다시 돌렸어요` : `${who}${restartReasonText(reason)}`, ok ? "ok" : "bad");
  updateRestart();
}

if (CONTROL) {
  document.documentElement.classList.add("control");
  restartBtn.hidden = false;
  restartBtn.addEventListener("click", () => {
    if (restartBtn.disabled) return;
    if (armedTimer === null) {
      armedTimer = window.setTimeout(() => {
        armedTimer = null;
        updateRestart();
      }, CONFIRM_MS);
      updateRestart();
      return;
    }
    disarm();
    client.publish(CMD_TOPIC, "start");
    waitTimer = window.setTimeout(() => {
      waitTimer = null;
      toast("중앙이 답하지 않아요", "bad");
      updateRestart();
    }, RESULT_WAIT_MS);
    updateRestart();
  });
}

// ---------- MQTT ----------

const client = mqtt.connect(MQTT_URL, { reconnectPeriod: 2000, connectTimeout: 4000 });
const live = $("conn");

client.on("connect", () => {
  brokerOk = true;
  live.textContent = "실시간";
  live.className = "live ok";
  client.subscribe(CONTROL ? [STATE_TOPIC, HAND_TOPIC, FALL_TOPIC, RESULT_TOPIC] : [STATE_TOPIC, HAND_TOPIC, FALL_TOPIC]);
  checkStale();
});

client.on("close", () => {
  brokerOk = false;
  live.textContent = "연결 끊김";
  live.className = "live bad";
  checkStale();
});

client.on("message", (topic, payload) => {
  const text = payload.toString();
  if (topic === HAND_TOPIC) {
    const m = parseHand(text);
    if (m) renderHand(m);
    return;
  }
  if (topic === FALL_TOPIC) {
    const m = parseFall(text);
    if (m) renderFall(m);
    return;
  }
  if (topic === RESULT_TOPIC) {
    const r = parseResult(text);
    if (r) onRestartResult(r.ok, r.reason, r.by);
    return;
  }
  const s = parseState(text);
  if (!s) return; // 형식이 틀린 메시지는 버림
  lastReceived = Date.now();
  renderState(s);
  checkStale();
});

// ---------- 카메라 (MJPEG, Pi A·B) ----------
// <img> 에 MJPEG 주소를 넣으면 브라우저가 알아서 계속 받아 그린다.
// 끊기면 error 가 나므로 잠시 뒤 주소에 시각을 붙여 다시 연다.
// 원본, 표시 영상 주소가 둘 다 있으면 버튼으로 바꾼다 (랜선/와이파이 선택은 config.ts) (주소를 바꾸면 앞 영상 접속은 브라우저가 끊는다).

type CamMode = "view" | "raw";
const MODE_LABEL: Record<CamMode, string> = { view: "표시 영상", raw: "원본" };

function loadMode(id: string): CamMode | null {
  try {
    const m = localStorage.getItem(`cam-mode-${id}`);
    return m === "view" || m === "raw" ? m : null;
  } catch {
    return null;
  }
}

function saveMode(id: string, mode: CamMode) {
  try {
    localStorage.setItem(`cam-mode-${id}`, mode);
  } catch {
    // 저장이 안 되면 다음에 기본값으로 연다
  }
}

function setupCam({ id, raw, view }: (typeof CAMS)[number]) {
  const img = $<HTMLImageElement>(id);
  const msg = $(`${id}-msg`);
  const dot = $(`${id}-dot`);
  const modeBtn = $<HTMLButtonElement>(`${id}-mode`);
  img.classList.add("off"); // 영상이 오기 전에는 숨김 (깨진 그림 아이콘이 안 보이게)
  if (!raw && !view) return;

  // 기본은 표시 영상. 하나만 있으면 그것만 쓰고 버튼은 숨긴다
  let mode: CamMode = view ? (raw ? loadMode(id) ?? "view" : "view") : "raw";
  let retry: number | undefined;

  const start = () => {
    clearTimeout(retry);
    const url = (mode === "view" ? view : raw)!;
    const sep = url.includes("?") ? "&" : "?";
    img.src = `${url}${sep}t=${Date.now()}`;
  };
  const showMode = () => {
    const other: CamMode = mode === "view" ? "raw" : "view";
    modeBtn.textContent = MODE_LABEL[mode];
    modeBtn.setAttribute("aria-label", `지금 ${MODE_LABEL[mode]}, 누르면 ${MODE_LABEL[other]}`);
  };

  msg.textContent = "카메라에 연결하고 있어요";
  img.addEventListener("load", () => {
    img.classList.remove("off");
    msg.hidden = true;
    dot.classList.add("on");
  });
  img.addEventListener("error", () => {
    img.classList.add("off");
    msg.hidden = false;
    dot.classList.remove("on");
    msg.textContent = "카메라가 연결되지 않았어요. 다시 시도하고 있어요";
    clearTimeout(retry);
    retry = window.setTimeout(start, CAM_RETRY_MS);
  });

  if (raw && view) {
    modeBtn.hidden = false;
    showMode();
    modeBtn.addEventListener("click", (e) => {
      e.stopPropagation(); // 카메라를 누르면 크게 보기가 되므로 막는다
      mode = mode === "view" ? "raw" : "view";
      saveMode(id, mode);
      showMode();
      msg.textContent = "카메라에 연결하고 있어요";
      start();
    });
  }
  start();
}

for (const cam of CAMS) setupCam(cam);

// ---------- 카메라 크게 보기 ----------
// 같은 <img> 를 화면 가득 키운다 (새로 접속하지 않으므로 Pi 부담이 늘지 않는다)

function setExpanded(item: HTMLElement, on: boolean) {
  item.classList.toggle("expanded", on);
  document.body.classList.toggle("no-scroll", on);
  const btn = item.querySelector<HTMLButtonElement>(".cam-btn")!;
  const name = item.querySelector(".cam-tag")?.textContent ?? "카메라";
  btn.setAttribute("aria-label", `${name} ${on ? "작게 보기" : "크게 보기"}`);
  btn.querySelector("use")!.setAttribute("href", on ? "#i-x" : "#i-expand");
}

document.querySelectorAll<HTMLElement>(".cam").forEach((item) => {
  const toggle = () => setExpanded(item, !item.classList.contains("expanded"));
  item.querySelector(".cam-btn")!.addEventListener("click", (e) => {
    e.stopPropagation();
    toggle();
  });
  item.querySelector(".cam-box")!.addEventListener("click", toggle);
});

document.addEventListener("keydown", (e) => {
  if (e.key !== "Escape") return;
  document.querySelectorAll<HTMLElement>(".cam.expanded").forEach((item) => setExpanded(item, false));
});
