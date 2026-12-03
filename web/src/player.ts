// 블랙박스(위험 순간 앞뒤 녹화) 재생 창: 기록 패널의 위험 줄 [▶ 영상] 을 누르면 뜬다.
// 녹화는 사진 묶음(recorder/blackbox.py save_event)이라, 사진을 시간 순서로 바꿔 보여 주는 것으로 재생한다.
// 어느 사진을 보여 줄지는 clipframes.ts 규칙 (mp4 내보내기 recorder/export.py 와 같음).
// 오른쪽 위 [⤓]: 영상(mp4, recorder 가 만들어 둠, 상태는 export.json) / 원본 사진(zip, 웹 서버가 바로 묶음)

import { REC_URL } from "./config";
import { type Frame, RED_MS, gridAt, prepare, relLabel, select, toMs } from "./clipframes";

interface Clip {
  id: string;
  trigger: number;
  start: number;
  end: number;
  entries: number[];                          // 사건 안의 3단계 진입 시각 (초)
  cams: Record<string, [number, string][]>;   // [t_ms, 파일 이름] 시각 순
}

interface ExportStatus { state: string; reason: string | null; size: number | null }

const CAMS = ["cam_a", "cam_b"];
const POLL_MS = 10000;   // 영상이 대기·변환 중일 때만 다시 확인

function $<T extends HTMLElement = HTMLElement>(id: string): T {
  return document.getElementById(id) as T;
}

let clip: Clip | null = null;
let t = 0;                       // 지금 보여 주는 시각 (초, Pi C 시계)
let playing = false;
let raf = 0;
let lastTick = 0;
let opener: HTMLElement | null = null;
let openSeq = 0;
let pollTimer: number | undefined;
const shownSrc: Record<string, string> = {};

function parseClip(data: unknown): Clip | null {
  if (typeof data !== "object" || data === null) return null;
  const d = data as Record<string, unknown>;
  if (typeof d.id !== "string" || typeof d.trigger !== "number" || typeof d.start !== "number" ||
      typeof d.end !== "number" || typeof d.cams !== "object" || d.cams === null) return null;
  const cams: Record<string, [number, string][]> = {};
  for (const [name, list] of Object.entries(d.cams as Record<string, unknown>)) {
    if (!Array.isArray(list)) continue;
    cams[name] = prepare(list.filter((x): x is Frame =>
      typeof x === "object" && x !== null && typeof (x as Frame).f === "string" &&
      /^\d{6}\.jpg$/.test((x as Frame).f) && typeof (x as Frame).t === "number"));
  }
  const entries = Array.isArray(d.entries) ? d.entries.filter((x): x is number => typeof x === "number") : [d.trigger];
  return { id: d.id, trigger: d.trigger, start: d.start, end: Math.max(d.end, d.start + 0.1), entries, cams };
}

function clockText(sec: number): string {
  return new Date(sec * 1000).toLocaleTimeString("ko-KR", { hour12: false, hour: "2-digit", minute: "2-digit", second: "2-digit" });
}

function show() {
  if (!clip) return;
  const at = gridAt(toMs(clip.start), toMs(t));   // mp4 와 같은 0.2초 칸으로 고른다
  for (const cam of CAMS) {
    const img = $<HTMLImageElement>(`pl-${cam}`);
    const msg = $(`pl-${cam}-msg`);
    const pick = select(clip.cams[cam] ?? [], at);
    if (pick === "missing" || pick === "gap") {
      img.classList.add("off");
      msg.textContent = pick === "missing" ? "이 카메라 녹화가 없어요" : "영상 끊김";
      msg.hidden = false;
      continue;
    }
    img.classList.remove("off");
    const src = `${REC_URL}${clip.id}/${cam}/${pick}`;
    if (shownSrc[cam] !== src) {
      shownSrc[cam] = src;
      img.src = src;
    }
  }
  const range = $<HTMLInputElement>("pl-range");
  range.value = String(Math.round(((t - clip.start) / (clip.end - clip.start)) * 1000));
  const d = at - toMs(clip.trigger);
  $("pl-time").textContent = `${clockText(t)} · ${relLabel(d)}`;
  $("pl-time").classList.toggle("now", Math.abs(d) <= RED_MS);   // mp4 자막 빨강과 같은 구간
}

function setPlaying(on: boolean) {
  playing = on;
  $("pl-play-ic").setAttribute("href", on ? "#i-pause" : "#i-play");
  $("pl-play").setAttribute("aria-label", on ? "멈춤" : "재생");
  cancelAnimationFrame(raf);
  if (on) {
    lastTick = performance.now();
    raf = requestAnimationFrame(step);
  }
}

function step(now: number) {
  if (!clip || !playing) return;
  t += (now - lastTick) / 1000;
  lastTick = now;
  if (t >= clip.end) {
    t = clip.end;
    show();
    setPlaying(false);
    return;
  }
  show();
  raf = requestAnimationFrame(step);
}

// ---------- 내보내기 ----------

const MP4_NOTE: Record<string, string> = {
  queued: "영상을 만들 차례를 기다리고 있어요",
  running: "영상을 만들고 있어요",
  failed: "영상을 만들지 못했어요. 원본 사진을 받아 주세요",
  unavailable: "이 녹화는 영상으로 만들 수 없어요. 원본 사진을 받아 주세요",
  none: "아직 영상으로 바꾸지 않은 녹화예요. 원본 사진을 받아 주세요",
};

function setMp4(st: ExportStatus | null, id: string) {
  const a = $<HTMLAnchorElement>("pl-mp4");
  const note = $("pl-mp4-note");
  if (st?.state === "done") {
    a.href = `${REC_URL}${id}/export.mp4`;
    a.setAttribute("download", `stillsafe_${id}.mp4`);
    a.removeAttribute("aria-disabled");
    const size = !st.size ? "" : st.size < 1024 * 1024 ? `${Math.max(1, Math.round(st.size / 1024))}KB · ` : `${(st.size / 1024 / 1024).toFixed(1)}MB · `;
    note.textContent = `${size}두 카메라 나란히, 자막`;
  } else {
    a.removeAttribute("href");
    a.removeAttribute("download");
    a.setAttribute("aria-disabled", "true");
    note.textContent = st ? MP4_NOTE[st.state] ?? MP4_NOTE.failed : "상태를 확인하지 못했어요";
  }
}

async function checkExport(id: string, seq: number) {
  clearTimeout(pollTimer);
  let st: ExportStatus | null = null;
  try {
    const res = await fetch(`${REC_URL}${id}/export.json`, { cache: "no-store" });
    if (res.ok) {
      const d = (await res.json()) as Partial<ExportStatus>;
      if (typeof d.state === "string") st = { state: d.state, reason: d.reason ?? null, size: d.size ?? null };
    }
  } catch {
    st = null;
  }
  if (seq !== openSeq) return;
  setMp4(st, id);
  if (!st || st.state === "queued" || st.state === "running") {
    pollTimer = window.setTimeout(() => checkExport(id, seq), POLL_MS);   // 대기·변환 중(또는 잠깐 실패)만 다시
  }
}

function setMenu(open: boolean) {
  $("pl-export-menu").hidden = !open;
  $("pl-export-btn").setAttribute("aria-expanded", String(open));
}

// ---------- 열기, 닫기 ----------

function close() {
  setPlaying(false);
  clearTimeout(pollTimer);
  setMenu(false);
  clip = null;
  openSeq++;
  $("player").hidden = true;
  document.body.classList.remove("no-scroll");
  opener?.focus();
}

// entryIdx: 기록 줄이 사건 안의 몇 번째 3단계 진입인지. 0 이면 처음(직전 10초)부터, 아니면 그 진입 3초 전부터
export async function openPlayer(id: string, title: string, from?: HTMLElement, entryIdx = 0) {
  const seq = ++openSeq;
  opener = from ?? null;
  clip = null;
  setPlaying(false);
  setMenu(false);
  for (const cam of CAMS) {
    delete shownSrc[cam];
    const img = $<HTMLImageElement>(`pl-${cam}`);
    img.removeAttribute("src");
    img.classList.remove("off");
    $(`pl-${cam}-msg`).hidden = true;
  }
  $("pl-title").textContent = title;
  $("pl-time").textContent = "녹화를 불러오고 있어요";
  $("pl-time").classList.remove("now");          // 앞에 연 녹화의 표시가 남지 않게
  $<HTMLInputElement>("pl-range").value = "0";
  $("pl-mark").style.setProperty("--at", "0");
  const zip = $<HTMLAnchorElement>("pl-zip");
  zip.href = `${REC_URL}${id}/export.zip`;
  zip.setAttribute("download", `stillsafe_${id}.zip`);
  setMp4({ state: "queued", reason: null, size: null }, id);
  $("pl-mp4-note").textContent = "확인하고 있어요";
  const note = $("pl-note");
  note.hidden = true;
  $("player").hidden = false;
  document.body.classList.add("no-scroll");
  $("pl-close").focus();

  try {
    const res = await fetch(`${REC_URL}${id}/index.json`, { cache: "no-store" });
    if (seq !== openSeq) return;
    if (res.status === 404) throw new Error("삭제");
    if (!res.ok) throw new Error(String(res.status));
    const c = parseClip(await res.json());
    if (seq !== openSeq) return;
    if (!c) throw new Error("형식");
    clip = c;
  } catch (e) {
    if (seq !== openSeq) return;
    $("pl-time").textContent = "";
    note.textContent = (e as Error).message === "삭제"
      ? "이 녹화는 보관 기간이 지나 삭제됐어요."
      : "녹화를 불러오지 못했어요. 잠시 뒤 다시 시도해 주세요.";
    note.hidden = false;
    setMp4({ state: "unavailable", reason: null, size: null }, id);
    return;
  }

  checkExport(id, seq);

  // 사진을 미리 불러 둔다 (재생이 끊기지 않게)
  for (const cam of CAMS) for (const [, f] of clip.cams[cam] ?? []) new Image().src = `${REC_URL}${clip.id}/${cam}/${f}`;

  const frac = (clip.trigger - clip.start) / (clip.end - clip.start);
  $("pl-mark").style.setProperty("--at", String(Math.min(1, Math.max(0, frac))));
  const entry = clip.entries[entryIdx];
  t = entryIdx > 0 && typeof entry === "number" ? Math.min(clip.end, Math.max(clip.start, entry - 3)) : clip.start;
  show();
  setPlaying(true);
}

export function initPlayer() {
  $("pl-close").addEventListener("click", close);
  $("player").addEventListener("click", (e) => {
    if (e.target === e.currentTarget) close();
    else if (!(e.target as HTMLElement).closest(".pl-export")) setMenu(false);
  });
  document.addEventListener("keydown", (e) => {
    if (e.key !== "Escape" || $("player").hidden) return;
    if (!$("pl-export-menu").hidden) setMenu(false);
    else close();
  });
  $("pl-export-btn").addEventListener("click", () => setMenu($("pl-export-menu").hidden));
  for (const id of ["pl-mp4", "pl-zip"]) $(id).addEventListener("click", () => setMenu(false));
  $("pl-play").addEventListener("click", () => {
    if (!clip) return;
    if (!playing && t >= clip.end) t = clip.start;   // 끝에서 누르면 처음부터
    setPlaying(!playing);
  });
  $("pl-range").addEventListener("input", (e) => {
    if (!clip) return;
    setPlaying(false);
    t = clip.start + (Number((e.target as HTMLInputElement).value) / 1000) * (clip.end - clip.start);
    show();
  });
  for (const cam of CAMS) {
    $<HTMLImageElement>(`pl-${cam}`).addEventListener("error", () => {
      const msg = $(`pl-${cam}-msg`);
      msg.textContent = "사진을 불러오지 못했어요 (녹화가 지워졌을 수 있어요)";
      msg.hidden = false;
    });
    $<HTMLImageElement>(`pl-${cam}`).addEventListener("load", () => ($(`pl-${cam}-msg`).hidden = true));
  }
}
