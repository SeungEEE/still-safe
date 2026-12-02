// 블랙박스 녹화에서 "그 시각에 보여 줄 사진" 고르기. 재생 창(player.ts)이 쓴다.
// recorder/export.py 의 select / rel_label / timeline 과 같아야 한다 (mp4 와 재생 창이 같은 장면을 보여 주게). 바꾸면 둘 다.
//   0.2초 칸, 그 시각 바로 전(같거나 이전) 사진. 없으면 바로 다음 사진.
//   고른 사진이 그 시각과 1초 넘게 떨어져 있으면 "gap"(영상 끊김), 카메라가 아예 없으면 "missing"(녹화 없음).
// 시각은 모두 정수 ms (소수 오차 없이 파이썬과 같은 결과를 내려고).

export const STEP_MS = 200;
export const GAP_MS = 1000;
export const RED_MS = 1000;
export const NOW_MS = 150;

export type Pick = string | "missing" | "gap";
export interface Frame { f: string; t: number }   // t: 초 (index.json 그대로)

export const toMs = (t: number) => Math.round(t * 1000);

// frames: [ [t_ms, 파일 이름], ... ] 시각 순
export function select(frames: [number, string][], atMs: number): Pick {
  if (!frames.length) return "missing";
  let lo = 0, hi = frames.length - 1, ans = -1;
  while (lo <= hi) {
    const mid = (lo + hi) >> 1;
    if (frames[mid][0] <= atMs) { ans = mid; lo = mid + 1; } else hi = mid - 1;
  }
  const [t, f] = ans >= 0 ? frames[ans] : frames[0];
  return Math.abs(atMs - t) <= GAP_MS ? f : "gap";
}

export function relLabel(dMs: number): string {
  if (Math.abs(dMs) < NOW_MS) return "사건 순간";
  // 0.1초 단위 반올림을 정수로 (소수 반올림은 파이썬과 자바스크립트가 달라서: 9.25 → 9.2 / 9.3)
  const tenth = Math.floor((Math.abs(dMs) + 50) / 100);
  return `사건 ${Math.floor(tenth / 10)}.${tenth % 10}초 ${dMs < 0 ? "전" : "후"}`;
}

export function prepare(frames: Frame[]): [number, string][] {
  return frames.map((x) => [toMs(x.t), x.f] as [number, string]).sort((a, b) => a[0] - b[0]);
}

// 시험용: 0.2초 칸마다 (export.py timeline 과 같은 모양)
export function timeline(info: { start: number; end: number; trigger: number; cams: Record<string, Frame[]> }) {
  const start = toMs(info.start), end = toMs(info.end), trig = toMs(info.trigger);
  const cams = ["cam_a", "cam_b"];
  const fr = Object.fromEntries(cams.map((c) => [c, prepare(info.cams[c] ?? [])]));
  const n = Math.max(0, Math.floor((end - start) / STEP_MS)) + 1;
  const out = [];
  for (let k = 0; k < n; k++) {
    const t = start + k * STEP_MS, d = t - trig;
    out.push({ t, rel: relLabel(d), red: Math.abs(d) <= RED_MS, cam_a: select(fr.cam_a, t), cam_b: select(fr.cam_b, t) });
  }
  return out;
}
