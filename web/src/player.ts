// 블랙박스(위험 순간 앞뒤 녹화) 재생 창: 기록 패널의 위험 줄 [▶ 영상] 을 누르면 뜬다.
// 녹화는 사진 묶음(recorder/blackbox.py save_event)이라, 사진을 시간 순서로 바꿔 보여 주는 것으로 재생한다.
// 두 카메라를 같은 시각에 맞춰 보여 준다 (각 카메라에서 그 시각 바로 전 사진).

import { REC_URL } from "./config";

interface Frame { f: string; t: number }
interface Clip {
  id: string;
  trigger: number;
  start: number;
  end: number;
  cams: Record<string, Frame[]>;
}

const CAMS = ["cam_a", "cam_b"];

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
const shownSrc: Record<string, string> = {};

function parseClip(data: unknown): Clip | null {
  if (typeof data !== "object" || data === null) return null;
  const d = data as Record<string, unknown>;
  if (typeof d.id !== "string" || typeof d.trigger !== "number" || typeof d.start !== "number" ||
      typeof d.end !== "number" || typeof d.cams !== "object" || d.cams === null) return null;
  const cams: Record<string, Frame[]> = {};
  for (const [name, list] of Object.entries(d.cams as Record<string, unknown>)) {
    if (!Array.isArray(list)) continue;
    cams[name] = list
      .filter((x): x is Frame => typeof x === "object" && x !== null &&
        typeof (x as Frame).f === "string" && /^\d{6}\.jpg$/.test((x as Frame).f) && typeof (x as Frame).t === "number")
      .sort((a, b) => a.t - b.t);
  }
  return { id: d.id, trigger: d.trigger, start: d.start, end: Math.max(d.end, d.start + 0.1), cams };
}

// 그 시각 바로 전(같거나 이전) 사진. 그보다 이르면 첫 사진
function frameAt(frames: Frame[], at: number): Frame | null {
  if (!frames.length) return null;
  let lo = 0, hi = frames.length - 1, ans = 0;
  while (lo <= hi) {
    const mid = (lo + hi) >> 1;
    if (frames[mid].t <= at) { ans = mid; lo = mid + 1; } else hi = mid - 1;
  }
  return frames[ans];
}

function clockText(sec: number): string {
  const d = new Date(sec * 1000);
  return d.toLocaleTimeString("ko-KR", { hour12: false, hour: "2-digit", minute: "2-digit", second: "2-digit" });
}

function show() {
  if (!clip) return;
  for (const cam of CAMS) {
    const img = $<HTMLImageElement>(`pl-${cam}`);
    const msg = $(`pl-${cam}-msg`);
    const fr = frameAt(clip.cams[cam] ?? [], t);
    if (!fr) {
      img.removeAttribute("src");
      img.classList.add("off");
      msg.textContent = "이 카메라 녹화가 없어요";
      msg.hidden = false;
      continue;
    }
    const src = `${REC_URL}${clip.id}/${cam}/${fr.f}`;
    if (shownSrc[cam] !== src) {
      shownSrc[cam] = src;
      img.src = src;
    }
  }
  const range = $<HTMLInputElement>("pl-range");
  range.value = String(Math.round(((t - clip.start) / (clip.end - clip.start)) * 1000));
  const d = t - clip.trigger;
  const rel = Math.abs(d) < 0.15 ? "사건 순간" : d < 0 ? `사건 ${(-d).toFixed(1)}초 전` : `사건 ${d.toFixed(1)}초 후`;
  $("pl-time").textContent = `${clockText(t)} · ${rel}`;
  $("pl-time").classList.toggle("now", Math.abs(d) < 0.5);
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

function close() {
  setPlaying(false);
  clip = null;
  openSeq++;
  $("player").hidden = true;
  document.body.classList.remove("no-scroll");
  opener?.focus();
}

export async function openPlayer(id: string, title: string, from?: HTMLElement) {
  const seq = ++openSeq;
  opener = from ?? null;
  clip = null;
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
    return;
  }

  // 사진을 미리 불러 둔다 (재생이 끊기지 않게)
  for (const cam of CAMS) for (const fr of clip.cams[cam] ?? []) new Image().src = `${REC_URL}${clip.id}/${cam}/${fr.f}`;

  const frac = (clip.trigger - clip.start) / (clip.end - clip.start);
  $("pl-mark").style.setProperty("--at", String(Math.min(1, Math.max(0, frac))));
  t = clip.start;
  show();
  setPlaying(true);
}

export function initPlayer() {
  $("pl-close").addEventListener("click", close);
  $("player").addEventListener("click", (e) => { if (e.target === e.currentTarget) close(); });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape" && !$("player").hidden) close(); });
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
