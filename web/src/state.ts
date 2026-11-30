// 중앙이 발행하는 stillsafe/central/state 메시지 (형식은 display/README.md)

export type Level = 0 | 1 | 2 | 3;

export interface CentralState {
  v: number;
  ts: number;
  level: Level;
  reason: string;
  motor: boolean | null;     // 아직 모르면 null
  latched: boolean | null;
  devices: {
    hand: boolean | null;
    fall: boolean | null;
    esp32: boolean | null;
  };
}

// 단계 짧은 이름 (배지, 기록용)
export const LEVEL_NAME: Record<Level, string> = {
  0: "안전",
  1: "주의",
  2: "경고",
  3: "위험",
};

// 단계 큰 제목
export const LEVEL_TITLE: Record<Level, string> = {
  0: "지금은 안전해요",
  1: "주의가 필요해요",
  2: "경고 상태예요",
  3: "위험해요",
};

const REASON_TEXT: Record<string, string> = {
  safe: "이상 없이 작업 중이에요",
  two_people: "2인 1조 인원이 부족해요",
  hand_middle: "손이 경고 구역에 들어왔어요",
  hand_inner: "손이 위험 구역에 들어왔어요",
  fall: "쓰러진 사람이 있어요",
  device_error: "장치 연결에 문제가 있어요",
};

export function reasonText(reason: string): string {
  return REASON_TEXT[reason] ?? reason;
}

const isBoolOrNull = (x: unknown): x is boolean | null => x === null || typeof x === "boolean";

// ---------- Pi A·B 메시지 (보여 주기용, 형식은 common/messages.py) ----------

export interface HandMsg {
  zone: string;                       // inner / middle / visible / none
  signal: { inner: boolean; middle: boolean };
  infer_ms?: number;                  // 선택 값
}

export interface FallMsg {
  people: number;
  lying: boolean;
  lying_sec: number;
  signal: { fall: boolean };
  infer_ms?: number;
}

export const ZONE_TEXT: Record<string, string> = {
  inner: "위험 구역",
  middle: "경고 구역",
  visible: "안전 구역",
  none: "손 없음",
};

function parseObject(text: string): Record<string, unknown> | null {
  try {
    const data: unknown = JSON.parse(text);
    return typeof data === "object" && data !== null ? (data as Record<string, unknown>) : null;
  } catch {
    return null;
  }
}

const isObj = (x: unknown): x is Record<string, unknown> => typeof x === "object" && x !== null;

export function parseHand(text: string): HandMsg | null {
  const s = parseObject(text);
  if (!s || typeof s.zone !== "string" || !isObj(s.signal)) return null;
  if (typeof s.signal.inner !== "boolean" || typeof s.signal.middle !== "boolean") return null;
  return s as unknown as HandMsg;
}

export function parseFall(text: string): FallMsg | null {
  const s = parseObject(text);
  if (!s || typeof s.people !== "number" || typeof s.lying !== "boolean" || typeof s.lying_sec !== "number") return null;
  if (!isObj(s.signal) || typeof s.signal.fall !== "boolean") return null;
  return s as unknown as FallMsg;
}

// 받은 글자를 CentralState 로 바꾼다. 형식이 틀리면 null (그 메시지는 버림)
export function parseState(text: string): CentralState | null {
  let data: unknown;
  try {
    data = JSON.parse(text);
  } catch {
    return null;
  }
  if (typeof data !== "object" || data === null) return null;
  const s = data as Record<string, unknown>;
  const d = s.devices as Record<string, unknown> | undefined;

  const ok =
    typeof s.ts === "number" &&
    (s.level === 0 || s.level === 1 || s.level === 2 || s.level === 3) &&
    typeof s.reason === "string" &&
    isBoolOrNull(s.motor) &&
    isBoolOrNull(s.latched) &&
    typeof d === "object" && d !== null &&
    isBoolOrNull(d.hand) && isBoolOrNull(d.fall) && isBoolOrNull(d.esp32);

  return ok ? (s as unknown as CentralState) : null;
}
