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
  no_people: "작업자가 아무도 없어요",
  one_person: "작업자가 1명뿐이에요 (2인 1조)",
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

// ---------- 재가동 결과 (stillsafe/central/cmd_result) ----------

export interface RestartResult {
  ok: boolean;
  reason: string | null;   // 거부 이유 (central/rules.py restart_block), 성공이면 null
  by: string;              // "mqtt" (화면 버튼) / "switch" (ESP32 시작 스위치)
}

const RESTART_REASON_TEXT: Record<string, string> = {
  esp32_no_response: "기계 제어(ESP32)가 응답하지 않아요",
  device_error: "연결이 끊긴 장치가 있어요",
  level_1: "주의 단계라 시작할 수 없어요",
  level_2: "경고 단계라 시작할 수 없어요",
  level_3: "위험 단계라 시작할 수 없어요",
  not_two_people: "2명이 있어야 시작할 수 있어요 (2인 1조)",
  esp32_not_level_0: "기계에 안전 단계를 알리는 중이에요. 잠시 뒤 다시 눌러 주세요",
  send_failed: "기계 제어(ESP32)에 보내지 못했어요",
  // 중앙은 보냈지만 ESP32 가 거부했거나 확인해 주지 않음
  esp32_still_danger: "기계 제어(ESP32)가 아직 위험으로 알고 있어 잠금을 풀지 않았어요",
  esp32_heartbeat_lost: "기계 제어(ESP32)와 연결이 잠깐 끊겼어요. 다시 눌러 주세요",
  esp32_start_blocked: "기계가 잠겨 있어 시작하지 못했어요",
  esp32_switch_off: "시작 스위치가 올라가 있지 않아요",
  esp32_no_confirm: "기계 제어(ESP32)가 시작을 확인해 주지 않았어요",
};

export function restartReasonText(reason: string | null): string {
  return reason ? RESTART_REASON_TEXT[reason] ?? reason : "";
}

export function parseResult(text: string): RestartResult | null {
  const s = parseObject(text);
  if (!s || typeof s.ok !== "boolean" || typeof s.by !== "string") return null;
  if (s.reason !== null && typeof s.reason !== "string") return null;
  return s as unknown as RestartResult;
}

// ---------- 기록 (stillsafe/central/log, 형식은 central/eventlog.py) ----------

export interface LogEvent {
  time: string;          // "2026-12-02 14:03:11" (Pi C 시각)
  kind: string;          // start / level / device / restart / machine / esp32
  level: number | null;
  code: string;
  detail: string;
}

export interface LogSnapshot {
  date: string;                     // 요약을 센 날짜 (Pi C 기준)
  counts: Record<string, number>;   // danger, warning, caution, restart_ok, restart_fail, device_lost
  events: LogEvent[];               // 오래된 것부터
}

export function parseLog(text: string): LogSnapshot | null {
  const s = parseObject(text);
  if (!s || typeof s.date !== "string" || !isObj(s.counts) || !Array.isArray(s.events)) return null;
  const events = s.events.filter(
    (e): e is LogEvent =>
      isObj(e) && typeof e.time === "string" && typeof e.kind === "string" &&
      typeof e.code === "string" && typeof e.detail === "string" &&
      (e.level === null || typeof e.level === "number"),
  );
  return { date: s.date, counts: s.counts as Record<string, number>, events };
}

// 날짜별 기록 CSV(logs/YYYY-MM-DD.csv)를 읽는다. 따옴표 칸("hand_inner,fall"), BOM, CRLF 처리.
// 열이 모자란 줄(전원이 갑자기 꺼져 마지막 줄이 잘린 경우 등)은 버린다.
export function parseCsv(text: string): string[][] {
  if (text.charCodeAt(0) === 0xfeff) text = text.slice(1);
  const rows: string[][] = [];
  let row: string[] = [];
  let field = "";
  let quoted = false;
  for (let i = 0; i < text.length; i++) {
    const c = text[i];
    if (quoted) {
      if (c === '"') {
        if (text[i + 1] === '"') { field += '"'; i++; } else quoted = false;
      } else field += c;
    } else if (c === '"') quoted = true;
    else if (c === ",") { row.push(field); field = ""; }
    else if (c === "\n" || c === "\r") {
      if (c === "\r" && text[i + 1] === "\n") i++;
      row.push(field); rows.push(row); row = []; field = "";
    } else field += c;
  }
  if (field !== "" || row.length) { row.push(field); rows.push(row); }
  return rows;
}

export function parseCsvLog(text: string): LogEvent[] {
  const rows = parseCsv(text);
  if (!rows.length) return [];
  const col = (name: string) => rows[0].indexOf(name);
  const [t, k, l, c, d] = ["time", "kind", "level", "code", "detail"].map(col);
  if ([t, k, l, c, d].some((i) => i < 0)) return [];
  return rows.slice(1)
    .filter((r) => r.length === rows[0].length && /^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$/.test(r[t]) && r[k])
    .map((r) => ({ time: r[t], kind: r[k], level: /^\d$/.test(r[l]) ? Number(r[l]) : null, code: r[c], detail: r[d] }));
}

// 요약 세기: central/eventlog.py 의 count_key 와 같은 규칙 (바꾸면 둘 다)
export function countEvents(events: LogEvent[]): Record<string, number> {
  const counts: Record<string, number> = {};
  const add = (k: string) => (counts[k] = (counts[k] ?? 0) + 1);
  for (const e of events) {
    if (e.kind === "level") {
      const k = ({ 3: "danger", 2: "warning", 1: "caution" } as Record<number, string>)[e.level ?? -1];
      if (k) add(k);
    } else if (e.kind === "restart") add(e.code === "ok" ? "restart_ok" : "restart_fail");
    else if (e.kind === "device" && e.code.endsWith("_lost")) add("device_lost");
  }
  return counts;
}

const DEVICE_NAME: Record<string, string> = {
  hand: "손 감지(Pi A)",
  fall: "쓰러짐 감지(Pi B)",
  esp32: "기계 제어(ESP32)",
};

const MACHINE_TEXT: Record<string, string> = {
  motor_on: "모터가 돌기 시작했어요",
  motor_off: "모터가 멈췄어요",
  latched: "정지 잠금이 걸렸어요",
  unlatched: "정지 잠금이 풀렸어요",
};

const ESP32_ERR_TEXT: Record<string, string> = {
  danger: "위험 단계라 멈추고 잠갔어요",
  heartbeat_lost: "중앙 신호가 끊겨 멈추고 잠갔어요",
  still_danger: "아직 위험이라 잠금을 풀지 않았어요",
  start_blocked: "잠겨 있어 시작하지 않았어요",
  switch_released: "시작 스위치가 내려가 멈췄어요",
};

export function eventText(e: LogEvent): string {
  switch (e.kind) {
    case "start":
      return "중앙이 켜졌어요";
    case "level": {
      // detail: 겹친 이유 전부 (첫 번째가 code). 나머지가 있으면 같이 보여 준다
      const extra = e.detail.split(",").filter((r) => r && r !== e.code && r !== "safe");
      return reasonText(e.code) + (extra.length ? ` (함께: ${extra.map(reasonText).join(", ")})` : "");
    }
    case "device": {
      const i = e.code.lastIndexOf("_");
      const name = e.code.slice(0, i);
      return `${DEVICE_NAME[name] ?? name} ${e.code.slice(i + 1) === "ok" ? "연결됐어요" : "연결이 끊겼어요"}`;
    }
    case "restart": {
      const who = e.detail === "switch" ? "시작 스위치로" : "화면 버튼으로";
      return e.code === "ok" ? `${who} 다시 돌렸어요` : `${who} 재가동 거부: ${restartReasonText(e.code)}`;
    }
    case "machine":
      return MACHINE_TEXT[e.code] ?? e.code;
    case "esp32":
      return ESP32_ERR_TEXT[e.code] ?? `ESP32 오류 (${e.code})`;
  }
  return `${e.kind} ${e.code}`;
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
