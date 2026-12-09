// Still Safe 3D 시각화 데이터 (지금 코드 기준: central/, common/, firmware/, fall/, hand/, web/, recorder/, speaker/)
// 숫자·토픽·핀 번호를 바꿀 때는 실제 코드와 먼저 맞춰 볼 것. 근거 파일은 각 항목의 files 에 적어 둔다.

export const PROTOCOL_COLORS = {
  SAFE: '#03b26c',
  WARN: '#fe9800',
  DANGER: '#f04452',
  MQTT: '#3182f6',
  WS: '#7c3aed',
  SERIAL: '#d97706',
  MJPEG: '#0d9488',
  POWER_MOTOR: '#ea580c',
  AUDIO: '#4f46e5',
  FAULT: '#f04452',
};

export const LEVEL_META = {
  0: { name: '안전', title: '지금은 안전해요', color: '#03b26c', ink: '#03b26c', badgeBg: '#e5f8ef', border: '#a7e8cb' },
  1: { name: '주의', title: '주의가 필요해요', color: '#ffc342', ink: '#c48c00', badgeBg: '#fff8e6', border: '#ffe099' },
  2: { name: '경고', title: '경고 상태예요', color: '#fe9800', ink: '#d97706', badgeBg: '#fff3e0', border: '#ffd08a' },
  3: { name: '위험', title: '위험해요 · 기계 멈춤', color: '#f04452', ink: '#f04452', badgeBg: '#ffeeee', border: '#fbc2c7' },
};

// ============================================================================
// 시나리오 (central/rules.py decide_level + esp32_controller.ino updateOutputs 그대로)
// ============================================================================

// 평소 AI 값 (쓰러짐 없음). 시나리오마다 people 등만 바꿔 쓴다
const AI_NORMAL = {
  people: 2,
  poseConf: 0.92,
  torsoDeg: 8.4,
  aspectRatio: 2.15,
  vy: 0.02,
  relHeight: 1.94,
  motion: 0.031,
  probs: [0.96, 0.03, 0.01],
  fsmState: 'NORMAL',
  lyingSec: 0.0,
  fallConfirmed: false,
  inferMs: 93.8,
};

const ALL_ALIVE = { hand: true, fall: true, central: true, esp32: true };
const DEVICES_OK = { hand: true, fall: true, esp32: true };

function handMsg(seq, zone, inner = false, middle = false) {
  return { v: 1, seq, ts: 1764134400 + seq / 10, zone, signal: { inner, middle } };
}
function fallMsg(seq, people, lyingSec = 0, fall = false) {
  return {
    v: 1, seq, ts: 1764134400 + seq / 10,
    people, lying: lyingSec > 0, lying_sec: lyingSec,
    signal: { fall },
    conf: 0.92, infer_ms: 94,
  };
}
function centralState(level, reason, motor, latched, devices = DEVICES_OK) {
  return { v: 1, level, reason, motor, latched, devices, ts: 1764134420.1 };
}

// 3단계 공통: ESP32 가 LEVEL:3 을 받으면 setLevel(3) → stopAndLatch("danger")
const ESP_STOP = {
  tx: 'LEVEL:3 · PING (0.2초마다)',
  rx: 'MOTOR:0 · LATCH:1 · ERR:danger',
  note: 'LEVEL:3을 받으면 바로 멈춰요. IN1·IN2를 둘 다 HIGH로 0.3초 브레이크 → 전원 끔 → 잠금(LATCH:1). RGB LED가 빨강으로 빠르게 깜빡이고, 돌다가 잠겼으니 부저가 잠금이 풀릴 때까지 울려요. 다시 돌리려면 0단계로 돌아온 뒤 화면의 재가동 버튼.',
};

export const SCENARIOS = [
  {
    id: 'normal',
    shortLabel: '안전',
    title: '정상 작업',
    level: 0,
    reason: 'safe',
    reasonKo: '2명이 일하고 있고 손도 안전한 곳에 있어요',
    ruleExpr: '장치 정상 · inner·fall 없음 · people=2 · middle 없음 → (0, "safe")',
    motor: true,
    latched: false,
    latchQuiet: false,
    buzzerMode: 'off', // off | once | blink | continuous
    ledMode: 'green',  // green | yellow_solid | yellow_blink | red_fast | blue_solid | blue_blink (RGB LED 하나)
    speakerAlert: null,
    mqttAlive: ALL_ALIVE,
    watchdogAlive: true,
    handMsg: handMsg(1420, 'visible'),
    fallMsg: fallMsg(2815, 2),
    centralState: centralState(0, 'safe', true, false),
    esp32Serial: {
      tx: 'LEVEL:0 · PING (0.2초마다)',
      rx: 'PONG · MOTOR:1 · LATCH:0',
      note: '모터는 PWM 255(100%)로 돌아요. RGB LED 초록, 부저 없음.',
    },
    aiPipeline: AI_NORMAL,
  },
  {
    id: 'caution',
    shortLabel: '주의',
    title: '혼자 10초 넘게 작업',
    level: 1,
    reason: 'two_people',
    reasonKo: '작업자가 1명뿐인 상태가 10초 넘게 이어졌어요 (2인 1조)',
    ruleExpr: 'people=1 이 12.4초 이어짐 ≥ TWO_PERSON_SEC(10) → (1, "two_people")',
    motor: true,
    latched: false,
    latchQuiet: false,
    buzzerMode: 'once',
    ledMode: 'yellow_solid',
    speakerAlert: '2인 1조 인원이 부족해요.',
    mqttAlive: ALL_ALIVE,
    watchdogAlive: true,
    handMsg: handMsg(1451, 'none'),
    fallMsg: fallMsg(2856, 1),
    centralState: centralState(1, 'two_people', true, false),
    esp32Serial: {
      tx: 'LEVEL:1 · PING (0.2초마다)',
      rx: 'PONG · MOTOR:1 · LATCH:0',
      note: 'RGB LED 노랑 켜짐, 부저 0.5초 한 번. 모터는 계속 돌아요. 2명이 되면 2초(HOLD_SEC) 뒤 0단계로 내려가요.',
    },
    aiPipeline: { ...AI_NORMAL, people: 1, torsoDeg: 11.2, probs: [0.94, 0.04, 0.02] },
  },
  {
    id: 'warning',
    shortLabel: '경고',
    title: '손이 경고 구역에',
    level: 2,
    reason: 'hand_middle',
    reasonKo: '손이 롤러 가까운 경고 구역(middle)에 들어왔어요',
    ruleExpr: 'hand.signal.middle = true → (2, "hand_middle")',
    motor: true,
    latched: false,
    latchQuiet: false,
    buzzerMode: 'blink',
    ledMode: 'yellow_blink',
    speakerAlert: '손이 경고 구역에 들어왔어요. 손을 빼 주세요.',
    mqttAlive: ALL_ALIVE,
    watchdogAlive: true,
    handMsg: handMsg(1492, 'middle', false, true),
    fallMsg: fallMsg(2899, 2),
    centralState: centralState(2, 'hand_middle', true, false),
    esp32Serial: {
      tx: 'LEVEL:2 · PING (0.2초마다)',
      rx: 'PONG · MOTOR:1 · LATCH:0',
      note: 'RGB LED가 노랑으로 0.5초 간격으로 깜빡이고 부저도 같이 울려요. 모터는 아직 돌아요. 손이 더 들어가 위험 구역(inner)이 되면 3단계로 멈춰요.',
    },
    aiPipeline: { ...AI_NORMAL, torsoDeg: 14.5 },
  },
  {
    id: 'danger_inner',
    shortLabel: '위험 · 손',
    title: '손이 위험 구역에',
    level: 3,
    reason: 'hand_inner',
    reasonKo: '손이 롤러 바로 앞 위험 구역(inner)에 들어와 기계를 멈췄어요',
    ruleExpr: 'hand.signal.inner = true → (3, "hand_inner")',
    motor: false,
    latched: true,
    latchQuiet: false,
    buzzerMode: 'continuous',
    ledMode: 'red_fast',
    speakerAlert: '위험합니다. 손이 위험 구역에 들어와 기계를 멈춥니다.',
    mqttAlive: ALL_ALIVE,
    watchdogAlive: true,
    handMsg: handMsg(1520, 'inner', true, false),
    fallMsg: fallMsg(2930, 2),
    centralState: centralState(3, 'hand_inner', false, true),
    esp32Serial: ESP_STOP,
    aiPipeline: AI_NORMAL,
  },
  {
    id: 'danger_fall',
    shortLabel: '위험 · 쓰러짐',
    title: '쓰러진 사람',
    level: 3,
    reason: 'fall',
    reasonKo: '누운 자세가 5초 넘게 이어져 쓰러짐으로 확정했어요',
    ruleExpr: 'fall.signal.fall = true (누움 5.4초 ≥ 5초) → (3, "fall")',
    motor: false,
    latched: true,
    latchQuiet: false,
    buzzerMode: 'continuous',
    ledMode: 'red_fast',
    speakerAlert: '위험합니다. 쓰러진 사람이 있어 기계를 멈춥니다.',
    mqttAlive: ALL_ALIVE,
    watchdogAlive: true,
    handMsg: handMsg(1550, 'none'),
    fallMsg: fallMsg(2982, 2, 5.4, true),
    centralState: centralState(3, 'fall', false, true),
    esp32Serial: ESP_STOP,
    aiPipeline: {
      ...AI_NORMAL,
      poseConf: 0.95,
      torsoDeg: 78.6,
      aspectRatio: 0.42,
      vy: 0.01,
      relHeight: 0.24,
      motion: 0.018,
      probs: [0.02, 0.07, 0.91],
      fsmState: 'FALLEN',
      lyingSec: 5.4,
      fallConfirmed: true,
      inferMs: 94.2,
    },
  },
  {
    id: 'danger_empty',
    shortLabel: '위험 · 0명',
    title: '작업자가 5초 넘게 없음',
    level: 3,
    reason: 'no_people',
    reasonKo: '작업 구역에 아무도 없는 상태가 5초 이어져서 멈췄어요 (그 전 5초는 1단계 주의)',
    ruleExpr: 'people=0 이 5.2초 이어짐 ≥ NO_PEOPLE_SEC(5) → (3, "no_people")',
    motor: false,
    latched: true,
    latchQuiet: false,
    buzzerMode: 'continuous',
    ledMode: 'red_fast',
    speakerAlert: '작업자가 아무도 없어 기계를 멈춥니다.',
    mqttAlive: ALL_ALIVE,
    watchdogAlive: true,
    handMsg: handMsg(1580, 'none'),
    fallMsg: fallMsg(3010, 0),
    centralState: centralState(3, 'no_people', false, true),
    esp32Serial: ESP_STOP,
    aiPipeline: { ...AI_NORMAL, people: 0, poseConf: 0, probs: [1, 0, 0] },
  },
  {
    id: 'comm_fault',
    shortLabel: '장치 이상',
    title: 'Pi A 연결 끊김',
    level: 3,
    reason: 'device_error',
    reasonKo: 'Pi A 메시지가 3초 넘게 안 와서 (또는 offline) 기계를 멈췄어요',
    ruleExpr: 'Pi A 3초 동안 정상 메시지 없음 (TIMEOUT_SEC) 또는 offline → (3, "device_error")',
    motor: false,
    latched: true,
    latchQuiet: false,
    buzzerMode: 'continuous',
    ledMode: 'red_fast',
    speakerAlert: '장치 연결이 끊겨 기계를 멈춥니다.',
    mqttAlive: { hand: false, fall: true, central: true, esp32: true },
    watchdogAlive: true,
    handMsg: { ...handMsg(1550, 'none'), status: 'offline (Last Will)' },
    fallMsg: fallMsg(3040, 2),
    centralState: centralState(3, 'device_error', false, true, { hand: false, fall: true, esp32: true }),
    esp32Serial: {
      ...ESP_STOP,
      note: 'Pi C가 LEVEL:3을 보내 멈춰요. Pi C 자체가 죽어 PING이 0.5초 넘게 끊기면 ESP32가 명령 없이도 스스로 멈추고 잠가요 (ERR:heartbeat_lost).',
    },
    aiPipeline: AI_NORMAL,
  },
];

// ============================================================================
// 화면 1: 장치 설명 (부품을 누르면 오른쪽에 나옴)
// ============================================================================
export const HARDWARE_NODES = {
  pi_a: {
    id: 'pi_a',
    category: 'board',
    name: 'Pi A · 손 감지',
    subtitle: 'Raspberry Pi + AI 카메라(IMX500) + 카메라 방향 서보 2개',
    badge: '손 감지',
    color: '#3182f6',
    files: [
      'hand/imx500_angle_integrated_320.py',
      'hand/runtime/angle_zone_runtime.py',
      'hand/runtime/angle_zones.py',
      'hand/config/angle_zones_calibrated.json',
      'hand/runtime/hand_mqtt_runtime.py',
      'hand/camera_tilt.py',
      'common/messages.py',
      'common/mjpeg.py',
    ],
    classesAndFuncs: [
      'AI 카메라가 손 모양(마스크)을 찾음 → 지금 카메라 방향에 맞는 구역과 비교',
      'AngleZones.interpolate(pan, tilt): 미리 보정해 둔 각도들 사이를 이어 그 방향의 구역 만들기',
      'AngleZoneTracker · AngleDecisionRuntime: 손이 어느 구역인지 (inner / middle / visible / none), 이어서 확인된 값만 확정',
      'MQTT 보냄: stillsafe/hand · 끊기면 Last Will stillsafe/status/hand = offline',
      'start_mjpeg_server: 원본 :8000 · 구역 그린 영상 :8001',
      'camera_tilt.py: 서보로 카메라 방향 조절 → 그 각도에 맞춰 구역도 따라감 (움직이는 동안은 판단 보류)',
    ],
    pinout: [
      { pin: 'CSI', role: 'AI 카메라 (IMX500)', spec: '롤러 위에서 손을 내려다봄. 손 찾기를 카메라 안에서 함' },
      { pin: 'GPIO 12 / 13', role: '카메라 방향 서보 (좌우 / 위아래)', spec: '하드웨어 PWM 50Hz (hand/camera_tilt.py)' },
      { pin: 'LAN', role: 'MQTT · 영상', spec: 'MQTT 1883 → Pi C · MJPEG :8000 원본 / :8001 표시 영상' },
    ],
    ioSpec: '입력: AI 카메라 → 출력: MQTT stillsafe/hand, 영상 :8000 / :8001',
    summary:
      '롤러 근처 작업자의 손이 어느 구역에 있는지 봐요. 카메라 방향을 바꿔도 구역이 따라오도록 각도별 구역을 미리 보정해 두었어요 (hand/config/angle_zones_calibrated.json). 구역은 4가지예요: inner(위험, 롤러 바로 앞) · middle(경고) · visible(보이지만 안전) · none(손 없음). 한 프레임만 보고 바로 정하지 않고, 이어서 확인된 값만 signal.inner / signal.middle로 보내요. Pi C와는 랜선 MQTT로만 연결돼요 (직접 연결된 신호선 없음).',
    codeSample: `# stillsafe/hand (common/messages.py SCHEMA)
{
  "v": 1, "seq": 1492, "ts": 1764134408.5,
  "zone": "middle",          # inner / middle / visible / none (지금 보이는 곳)
  "signal": {                # 판단에 쓰는 확정값
    "inner": false,          # true → 3단계 (hand_inner)
    "middle": true           # true → 2단계 (hand_middle)
  }
}`,
  },

  pi_b: {
    id: 'pi_b',
    category: 'board',
    name: 'Pi B · 쓰러짐 + 인원',
    subtitle: 'Raspberry Pi + 카메라 (YOLOv11n-pose INT8 + ARFDNetLite)',
    badge: '쓰러짐 감지',
    color: '#03b26c',
    files: [
      'fall/deploy/main.py',
      'fall/configs/config.py',
      'fall/core/preprocess.py',
      'fall/core/multi_tracker.py',
      'fall/core/state_tracker.py',
      'fall/deploy/mqtt_client.py',
      'fall/deploy/camera.py',
    ],
    classesAndFuncs: [
      'FallDetectionSystem: 카메라 · 추론 · MQTT · 영상 스레드',
      'MultiPersonFallManager.update(): 사람마다 따로 추적, 작업 구역 안 인원 세기',
      'FallStateTracker.update(): 누운 시간 재기, 5초면 쓰러짐 확정',
      'FallMqttClient.publish_frame(): stillsafe/fall 초당 10번 + Last Will',
      'SubCameraReceiver: 보조 카메라 Pi D 결과 받기 → 쓰러짐은 둘 중 하나만 봐도 인정, 인원은 Pi B 것만',
    ],
    pinout: [
      { pin: 'CSI', role: '작업장 전체 카메라', spec: '640×480, 초당 10번 판단 (한 번에 약 94ms)' },
      { pin: 'LAN', role: 'MQTT · 영상', spec: 'MQTT 1883 → Pi C · MJPEG :8000 원본 / :8001 표시 영상' },
      { pin: 'LAN', role: 'Pi D 결과 받기', spec: 'Pi B 안의 Mosquitto (127.0.0.1:1883) · stillsafe/fall_sub, 1.5초 없으면 Pi B 혼자 판단' },
    ],
    ioSpec: '입력: 카메라 640×480 + Pi D 결과 → 사람 관절 찾기 → 사람마다 2초 흐름 분류 → 두 카메라 합치기 → 출력: MQTT stillsafe/fall, 영상 :8000 / :8001',
    summary:
      '두 가지를 봐요. ① 작업 구역 안에 몇 명 있는지(people): 2인 1조 확인용. ② 쓰러졌는지: 사람마다 최근 2초(20프레임) 자세 변화를 모델이 보고, 누운 자세가 5초(FALL_CONFIRM_SEC) 이어지면 signal.fall=true로 보내요. 보조 카메라 Pi D의 결과도 받아 합쳐요 (쓰러짐은 둘 중 하나만 봐도 인정). Pi C와는 랜선 MQTT로만 연결돼요.',
    codeSample: `# stillsafe/fall (common/messages.py SCHEMA)
{
  "v": 1, "seq": 2982, "ts": 1764134416.81,
  "people": 2,          # 0 → 바로 1단계·5초면 3단계, 1이 10초 → 1단계·15초면 3단계
  "lying": true,
  "lying_sec": 5.4,
  "signal": { "fall": true },   # true → 3단계 (fall)
  "conf": 0.95, "infer_ms": 94  # 선택 값 (판단에 안 씀)
}`,
  },

  pi_d: {
    id: 'pi_d',
    category: 'board',
    name: 'Pi D · 보조 쓰러짐 카메라',
    subtitle: 'Raspberry Pi + 카메라 · Pi B와 같은 프로그램 (--role sub)',
    badge: '보조 카메라',
    color: '#0d9488',
    files: [
      'fall/deploy/main.py',
      'fall/deploy/mqtt_client.py',
      'fall/core/multi_tracker.py',
      'fall/configs/config.py',
    ],
    classesAndFuncs: [
      'FallDetectionSystem(role="sub"): Pi B와 같은 관절 찾기 · 쓰러짐 판단',
      'FallMqttClient: 결과를 Pi B 브로커로 보냄 (stillsafe/fall_sub) + Last Will stillsafe/status/fall_sub',
      'Pi C와는 직접 연결 없음 (중앙은 Pi D를 따로 모름)',
    ],
    pinout: [
      { pin: 'CSI', role: '작업장 보조 카메라', spec: 'Pi B와 다른 각도에서 봄. 640×480, 초당 10번 판단' },
      { pin: 'LAN', role: 'MQTT → Pi B', spec: 'Pi B 안의 Mosquitto :1883 · stillsafe/fall_sub' },
    ],
    ioSpec: '입력: 카메라 640×480 → 사람 관절 찾기 → 쓰러짐 판단 → 출력: MQTT stillsafe/fall_sub (Pi B로)',
    summary:
      'Pi B 카메라에서 가려지는 곳을 다른 각도에서 보는 두 번째 쓰러짐 카메라예요. Pi B와 같은 프로그램을 sub 역할로 돌리고, 결과는 Pi C가 아니라 Pi B로 보내요. Pi B는 두 결과를 합쳐서 둘 중 하나만 쓰러짐을 봐도 쓰러짐으로 보고 Pi C에 보내요. 인원수는 같은 사람을 두 번 세지 않도록 Pi B 카메라 것만 써요. Pi D 메시지가 1.5초 넘게 안 오면 Pi B는 Pi D를 빼고 혼자 판단해요. 중앙은 Pi D를 따로 모르기 때문에 Pi D가 꺼져도 경보는 없고, Pi B 로그에 PiD=OFF로 나와요.',
    codeSample: `# fall/deploy/main.py (Pi B, role=main): 두 카메라 합치기
if sub_alive:                        # Pi D 소식이 1.5초 안에 있었으면
    people    = res["people"]        # 인원은 Pi B 카메라만 (두 번 세기 방지)
    lying     = res["lying"] or sub["lying"]
    lying_sec = max(res["lying_sec"], sub["lying_sec"])
    fall      = res["fall_confirmed"] or sub["fall_confirmed"]
else:                                # Pi D 없음 → Pi B 혼자
    people, lying, lying_sec, fall = res[...]`,
  },

  pi_c: {
    id: 'pi_c',
    category: 'board',
    name: 'Pi C · 중앙 판단',
    subtitle: 'Raspberry Pi · 브로커 + 판단 + 화면 + 녹화 + 스피커',
    badge: '중앙',
    color: '#7c3aed',
    files: [
      'central/main.py',
      'central/core.py',
      'central/rules.py',
      'central/esp32.py',
      'central/eventlog.py',
      'recorder/main.py',
      'speaker/main.py',
      'deploy/web_server.py',
    ],
    classesAndFuncs: [
      'Central.step(): 0.1초마다 판단하고 ESP32·화면에 알림 [central/core.py]',
      'decide_level(): 0~3단계와 이유 정하기 [central/rules.py]',
      'Esp32: USB 시리얼로 PING · LEVEL 보내고 MOTOR · LATCH 받기 [central/esp32.py]',
      'EventLog: 사건 기록 logs/날짜.csv [central/eventlog.py]',
      'recorder: 3단계 순간 앞뒤 10초씩 두 카메라 녹화 [recorder/]',
      'speaker: 이유별 음성 안내 [speaker/]',
    ],
    pinout: [
      { pin: 'LAN', role: 'Mosquitto 브로커', spec: 'MQTT 1883 (Pi A·B·중앙) · 웹소켓 9001 (웹) · 웹 :8080' },
      { pin: 'USB', role: 'ESP32 시리얼', spec: '/dev/ttyUSB0, 115200 · PING 0.2초 / LEVEL:0~3 / UNLOCK / START' },
      { pin: 'DSI', role: '7인치 터치 화면', spec: '모니터링 웹을 화면 가득 (?view=screen&control=1&admin=1)' },
      { pin: 'USB', role: '스피커', spec: '이유별 한국어 음성 (speaker/sounds/*.wav)' },
    ],
    ioSpec: '받음: stillsafe/hand, stillsafe/fall, stillsafe/status/#, stillsafe/central/cmd → 보냄: stillsafe/central/state (retain), ESP32 LEVEL',
    summary:
      '모든 판단은 여기서 해요. 받은 메시지는 common/messages.py 형식으로 검사하고, 3초(TIMEOUT_SEC) 동안 정상 메시지가 없거나 offline이 오면 장치 이상(3단계)이에요. 주의·경고는 조건이 사라져도 2초(HOLD_SEC) 기다렸다 내려가서 깜빡임을 막아요. 3단계에서 0단계로 돌아와도 기계는 저절로 다시 돌지 않고, 화면의 재가동 버튼을 눌러야 해요.',
    codeSample: `# central/rules.py — 위에서부터 먼저 걸리는 것
def decide_level(hand, fall, all_ok, short_sec, empty_sec):
    if not all_ok:                 return 3, "device_error"
    if hand["signal"]["inner"]:    return 3, "hand_inner"
    if fall["signal"]["fall"]:     return 3, "fall"
    if fall["people"] == 0 and empty_sec >= NO_PEOPLE_SEC:
                                   return 3, "no_people"   # 5초
    if fall["people"] == 1 and short_sec >= ONE_PERSON_SEC:
                                   return 3, "one_person"  # 15초
    if hand["signal"]["middle"]:   return 2, "hand_middle"
    if fall["people"] == 0 or short_sec >= TWO_PERSON_SEC:
                                   return 1, "two_people"  # 0명은 바로, 1명은 10초
    return 0, "safe"`,
  },

  esp32: {
    id: 'esp32',
    category: 'board',
    name: 'ESP32 · 기계 제어',
    subtitle: 'ESP32 DevKit · firmware/esp32_controller/esp32_controller.ino',
    badge: '기계 제어',
    color: '#fe9800',
    files: [
      'firmware/esp32_controller/esp32_controller.ino',
      'firmware/esp32_controller/README.md',
      'firmware/esp32_controller/test_pi.py',
      'tools/fake_esp32.py',
    ],
    classesAndFuncs: [
      'loop(): 시리얼 읽기 → 워치독 → 브레이크 → LED·부저 → 보고',
      'setLevel(n): 3이면 stopAndLatch("danger")',
      'checkWatchdog(): PING이 0.5초 넘게 없으면 정지 + 잠금',
      'unlock() / startMotor(): 재가동 (0단계일 때만)',
    ],
    pinout: [
      { pin: 'GPIO 23 / 22 / 21', role: 'L293D EN(PWM) / IN1 / IN2', spec: 'PWM 255 (100%)로 돎. 멈출 때 IN1·IN2 HIGH로 0.3초 브레이크' },
      { pin: 'GPIO 16 / 4 / 17', role: 'RGB LED 빨강 / 초록 / 파랑', spec: '0 초록 · 1 노랑 · 2 노랑 깜빡 · 3 빨강 빠르게 깜빡 · 잠긴 뒤 파랑' },
      { pin: 'GPIO 18', role: '부저', spec: '모터가 돌 때(또는 돌다가 잠겼을 때)만 울림' },
    ],
    ioSpec: 'Pi C와 USB 시리얼(115200) 한 줄에 명령 하나 → 모터 · RGB LED · 부저',
    summary:
      '모터를 직접 켜고 끄는 건 ESP32뿐이에요. 전원을 켜면 잠긴 상태로 시작하고, Pi C가 LEVEL:3을 보내거나 PING이 0.5초 넘게 끊기면(Pi C가 죽거나 USB가 빠짐) 스스로 멈추고 잠가요. 잠금은 Pi C가 0단계를 먼저 알린 뒤 UNLOCK → START로만 풀려요.',
    codeSample: `// esp32_controller.ino
void checkWatchdog() {
  if (!latched && millis() - lastPing > WATCHDOG_MS)   // 500ms
    stopAndLatch("heartbeat_lost");
}
void setLevel(int n) {
  if (n != level) { level = n; levelSince = millis(); }
  if (level == 3) stopAndLatch("danger");
}`,
  },

  motors: {
    id: 'motors',
    category: 'actuator',
    name: 'L293D + TT 모터 (롤러)',
    subtitle: '모터 1개 · 브레이크 0.3초',
    badge: '모터',
    color: '#ea580c',
    files: ['firmware/esp32_controller/esp32_controller.ino'],
    classesAndFuncs: [
      'motorStart(): IN1=HIGH, IN2=LOW, PWM 255',
      'motorStop(): IN1=HIGH, IN2=HIGH (브레이크)',
      'updateBrake(): 0.3초 뒤 EN=0, IN1·IN2=LOW (전원 끔)',
    ],
    pinout: [
      { pin: 'EN', role: 'ESP32 GPIO 23', spec: 'PWM 1kHz 8비트 (START_SPEED 255 · SPEED 255)' },
      { pin: 'IN1', role: 'ESP32 GPIO 22', spec: '돌 때 HIGH / 브레이크 HIGH' },
      { pin: 'IN2', role: 'ESP32 GPIO 21', spec: '돌 때 LOW / 브레이크 HIGH' },
      { pin: 'OUT1 / OUT2', role: 'TT 모터 1개', spec: '작업대 롤러 역할' },
    ],
    ioSpec: 'ESP32 3선(EN · IN1 · IN2) → L293D → TT 모터 1개',
    summary:
      '작업대 롤러 역할을 하는 TT 모터 1개와 L293D 드라이버예요. 멈출 때 그냥 전원만 끄지 않고, IN1·IN2를 둘 다 HIGH로 0.3초(BRAKE_MS) 걸어 브레이크를 건 뒤 전원을 꺼서 빨리 서요.',
    codeSample: `void motorStop() {
  digitalWrite(MOTOR_IN1, HIGH);
  digitalWrite(MOTOR_IN2, HIGH);   // 둘 다 HIGH = 브레이크
  ledcWrite(MOTOR_EN, 255);
  braking = true; brakeStart = millis();   // 0.3초 뒤 전원 끔
}`,
  },

  safety_io: {
    id: 'safety_io',
    category: 'actuator',
    name: '현장 경보 (RGB LED · 부저)',
    subtitle: 'GPIO 16/4/17 RGB LED · 18 부저',
    badge: '경보',
    color: '#f04452',
    files: ['firmware/esp32_controller/esp32_controller.ino', 'firmware/esp32_controller/README.md'],
    classesAndFuncs: [
      'updateOutputs(): 단계별 LED 색, 모터가 돌 때만 부저',
      'writeColor(r, g, b): RGB LED 하나로 색 만들기 (노랑 = 빨강 + 약한 초록)',
    ],
    pinout: [
      { pin: 'GPIO 16 / 4 / 17', role: 'RGB LED 빨강 / 초록 / 파랑', spec: '공통 캐소드 (COMMON_ANODE=false) · 노랑은 초록을 8%만 켜서 만듦 (YELLOW_G)' },
      { pin: 'GPIO 18', role: '부저', spec: '주의 0.5초 1번 · 경고 0.5초 간격 · 돌다가 잠기면 계속' },
    ],
    ioSpec: 'ESP32에 바로 연결: RGB LED 1개, 부저',
    summary:
      '기계 옆의 경보예요. RGB LED 하나가 색으로 단계를 보여 줘요: 안전 초록 · 주의 노랑 · 경고 노랑 깜빡 · 위험 빨강 빠르게 깜빡. 잠긴 뒤에는 아직 위험이면 빨강 깜빡, Pi C 신호(PING)가 끊기면 파랑 깜빡, 안전해져 재가동을 기다리면 파랑 켜짐이에요. 부저는 모터가 돌고 있을 때만 울리고, 모터가 서 있을 때는 경보 없이 재가동만 막아요. 시작 스위치는 없고, 재가동은 7인치 화면 버튼으로만 해요.',
    codeSample: `// esp32_controller.ino updateOutputs()
if (latched) {
  if (level == 3)    { r = 빠르게 깜빡; bz = !latchQuiet; }  // 아직 위험
  else if (commLost) { b = 0.5초 깜빡; }                    // PING 끊김
  else               { b = 켜짐; }                          // 재가동 대기
}
else if (level == 2) { y = 0.5초 깜빡; bz = y; }
else if (level == 1) { y = 켜짐; bz = 처음 0.5초; }
else                 { g = 켜짐; }
if (!latched && !motorOn) bz = false;   // 모터가 서 있으면 부저 없음`,
  },

  monitor: {
    id: 'monitor',
    category: 'hmi',
    name: '7인치 화면 · 모니터링 웹',
    subtitle: 'Pi C 화면 + 휴대폰·노트북 브라우저 (web/ :8080)',
    badge: '화면',
    color: '#4f46e5',
    files: [
      'web/src/main.ts',
      'web/src/config.ts',
      'web/src/state.ts',
      'web/src/logview.ts',
      'web/src/player.ts',
      'deploy/web_server.py',
      'deploy/labwc-autostart',
    ],
    classesAndFuncs: [
      'mqtt.connect("ws://<Pi C>:9001"): 중앙 상태 · 손 · 쓰러짐 · 기록 받기',
      '3초(STALE_MS) 동안 중앙 소식이 없으면 "중앙 응답 없음"으로 덮기',
      '카메라 영상 2개 (MJPEG), 누르면 크게 보기',
      '기록 패널 + 블랙박스 영상 다시 보기',
      '재가동 버튼 (?control=1, 7인치 화면만): stillsafe/central/cmd = "start"',
    ],
    pinout: [
      { pin: 'HTTP :8080', role: '웹 페이지', spec: 'deploy/web_server.py 가 web/dist 와 녹화 파일을 줌' },
      { pin: 'WS :9001', role: 'MQTT 웹소켓', spec: 'stillsafe/central/state (retain) · log · hand · fall' },
      { pin: 'HTTP :8000 / :8001', role: 'Pi A · Pi B 영상', spec: '원본 / 표시 영상 (구역·관절 그린 것)' },
      { pin: 'DSI', role: 'Pi C 7인치 터치 화면', spec: '800×480, 켜지면 키오스크로 웹을 화면 가득 띄움' },
    ],
    ioSpec: '보기 위주. 바꾸는 것은 재가동 요청 하나뿐이고, 받아 줄지는 중앙이 정해요',
    summary:
      'Pi C 7인치 화면과 같은 망의 휴대폰·노트북에서 같은 웹을 봐요. 중앙 상태는 retain이라 나중에 열어도 바로 보이지만, 중앙이 죽었을 때 옛 "안전"에 속지 않도록 3초 동안 새 소식이 없으면 화면을 "중앙 응답 없음"으로 덮어요. 브라우저가 꺼져도 판단과 기계 제어에는 영향이 없어요.',
    codeSample: `// stillsafe/central/state (retain, 바뀌면 바로 · 아니면 1초마다)
{
  "v": 1, "level": 2, "reason": "hand_middle",
  "motor": true, "latched": false,
  "devices": { "hand": true, "fall": true, "esp32": true },
  "ts": 1764134408.52
}`,
  },

  speaker: {
    id: 'speaker',
    category: 'hmi',
    name: '스피커 · 음성 안내',
    subtitle: 'Pi C USB 스피커 · speaker/main.py',
    badge: '음성',
    color: '#7c3aed',
    files: ['speaker/main.py', 'speaker/README.md', 'deploy/stillsafe-speaker.service'],
    classesAndFuncs: [
      'stillsafe/central/state 의 reason 이 바뀌면 그 이유의 wav 재생 (aplay)',
      '위험(3단계)과 중앙 응답 없음은 풀릴 때까지 반복',
    ],
    pinout: [
      { pin: 'USB', role: 'Pi C 스피커', spec: '미리 만든 wav (speaker/sounds)' },
    ],
    ioSpec: '받음: 중앙 상태(reason) → 소리: 이유별 한국어 안내',
    summary:
      'ESP32 부저가 "삐" 하고 알린다면, 스피커는 왜 그런지 말로 알려 줘요. 판단은 하지 않고 중앙 상태만 따라가요.',
    codeSample: `# speaker/main.py TEXT
"two_people":   "2인 1조 인원이 부족해요."
"hand_middle":  "손이 경고 구역에 들어왔어요. 손을 빼 주세요."
"hand_inner":   "위험합니다. 손이 위험 구역에 들어와 기계를 멈춥니다."
"fall":         "위험합니다. 쓰러진 사람이 있어 기계를 멈춥니다."
"no_people":    "작업자가 아무도 없어 기계를 멈춥니다."
"one_person":   "작업자가 한 명뿐이라 기계를 멈춥니다."
"device_error": "장치 연결이 끊겨 기계를 멈춥니다."`,
  },
};

// ============================================================================
// 화면 1: 통신선 (누르면 오른쪽에 설명)
// ============================================================================
export const COMM_WIRES = [
  {
    id: 'wire_pia_mqtt',
    label: 'Pi A → Pi C · MQTT stillsafe/hand',
    shortLabel: 'MQTT 손 위치',
    protocol: 'MQTT TCP :1883 (QoS 0 + Last Will)',
    category: 'mqtt',
    fromNode: 'Pi A (hand/)',
    fromPin: '랜선 MQTT',
    toNode: 'Pi C (central/)',
    toPin: 'Mosquitto :1883',
    points: [
      [-5.6, 0.72, -3.9],
      [-3.0, 2.25, -4.4],
      [-0.6, 2.25, -4.2],
      [0.4, 0.72, -3.7],
    ],
    codeLang: 'json',
    codeBlock: `// stillsafe/hand · 끊기면 stillsafe/status/hand = "offline"
{
  "v": 1, "seq": 1492, "ts": 1764134408.5,
  "zone": "middle",
  "signal": { "inner": false, "middle": true }
}`,
    dualSafetyNote:
      '중앙은 3초(TIMEOUT_SEC) 동안 정상 메시지가 없으면 장치 이상으로 보고 기계를 멈춰요. Pi A가 비정상으로 끊기면 브로커가 Last Will(offline)을 바로 전해 줘서 3초를 기다리지 않아요.',
    getDynamicState: (sc) => ({
      active: sc.mqttAlive.hand,
      danger: sc.handMsg.signal.inner,
      fault: !sc.mqttAlive.hand,
      color: !sc.mqttAlive.hand
        ? PROTOCOL_COLORS.FAULT
        : sc.handMsg.signal.inner
          ? PROTOCOL_COLORS.DANGER
          : sc.handMsg.signal.middle
            ? PROTOCOL_COLORS.WARN
            : PROTOCOL_COLORS.MQTT,
      statusText: !sc.mqttAlive.hand
        ? '끊김 (3초 넘게 없음 / offline)'
        : `구역 ${sc.handMsg.zone} · inner=${sc.handMsg.signal.inner} · middle=${sc.handMsg.signal.middle}`,
      packetSpeed: !sc.mqttAlive.hand ? 0 : 1.35,
    }),
  },
  {
    id: 'wire_pib_mqtt',
    label: 'Pi B → Pi C · MQTT stillsafe/fall',
    shortLabel: 'MQTT 인원 · 쓰러짐',
    protocol: 'MQTT TCP :1883 (초당 10번 + Last Will)',
    category: 'mqtt',
    fromNode: 'Pi B (fall/deploy/mqtt_client.py)',
    fromPin: '랜선 MQTT',
    toNode: 'Pi C (central/)',
    toPin: 'Mosquitto :1883',
    points: [
      [-5.6, 0.72, 2.2],
      [-3.6, 2.35, 0.4],
      [-1.4, 2.35, -1.6],
      [0.3, 0.72, -2.9],
    ],
    codeLang: 'json',
    codeBlock: `// stillsafe/fall · 끊기면 stillsafe/status/fall = "offline"
{
  "v": 1, "seq": 2982, "ts": 1764134416.81,
  "people": 2, "lying": true, "lying_sec": 5.4,
  "signal": { "fall": true },
  "conf": 0.95, "infer_ms": 94
}`,
    dualSafetyNote:
      '인원 수(people), 누운 시간(lying_sec), 쓰러짐 확정(signal.fall)을 초당 10번 보내요. 쓰러짐은 Pi D 결과까지 합친 값이에요. 끊기면 Pi A와 똑같이 3초 또는 Last Will로 장치 이상이 돼요.',
    getDynamicState: (sc) => ({
      active: sc.mqttAlive.fall,
      danger: sc.fallMsg.signal.fall || sc.fallMsg.people === 0,
      fault: !sc.mqttAlive.fall,
      color: !sc.mqttAlive.fall
        ? PROTOCOL_COLORS.FAULT
        : sc.fallMsg.signal.fall || sc.fallMsg.people === 0
          ? PROTOCOL_COLORS.DANGER
          : sc.fallMsg.people < 2
            ? PROTOCOL_COLORS.WARN
            : PROTOCOL_COLORS.MQTT,
      statusText: !sc.mqttAlive.fall
        ? '끊김 (3초 넘게 없음 / offline)'
        : `${sc.fallMsg.people}명 · 누움 ${sc.fallMsg.lying_sec}초 · fall=${sc.fallMsg.signal.fall}`,
      packetSpeed: !sc.mqttAlive.fall ? 0 : 1.5,
    }),
  },
  {
    id: 'wire_pid_pib_mqtt',
    label: 'Pi D → Pi B · MQTT stillsafe/fall_sub',
    shortLabel: 'MQTT 보조 카메라',
    protocol: 'MQTT TCP :1883 (Pi B 안의 브로커)',
    category: 'mqtt',
    fromNode: 'Pi D (fall/deploy/main.py --role sub)',
    fromPin: '랜선 MQTT',
    toNode: 'Pi B (SubCameraReceiver)',
    toPin: 'Mosquitto 127.0.0.1:1883',
    points: [
      [-5.3, 0.6, 5.1],
      [-4.7, 1.45, 4.3],
      [-5.3, 0.6, 3.4],
    ],
    codeLang: 'json',
    codeBlock: `// stillsafe/fall_sub (Pi D → Pi B), stillsafe/fall 과 같은 모양
{
  "people": 2, "lying": true, "lying_sec": 5.4,
  "signal": { "fall": true }
}
// Pi B: 쓰러짐은 OR, 누운 시간은 큰 값, 인원은 Pi B 것만`,
    dualSafetyNote:
      'Pi D는 Pi C가 아니라 Pi B로 보내요. Pi B는 1.5초(SUB_STALE_SEC) 넘게 소식이 없으면 Pi D를 빼고 혼자 판단해서, Pi D가 꺼져도 옛 "쓰러짐"이 남지 않아요. 중앙은 Pi D를 모르기 때문에 Pi D가 꺼져도 기계는 멈추지 않아요.',
    getDynamicState: (sc) => ({
      active: sc.mqttAlive.fall,
      danger: sc.fallMsg.signal.fall,
      fault: false,
      color: sc.fallMsg.signal.fall ? PROTOCOL_COLORS.DANGER : PROTOCOL_COLORS.MQTT,
      statusText: `보조 카메라 · 누움 ${sc.fallMsg.lying_sec}초 · fall=${sc.fallMsg.signal.fall}`,
      packetSpeed: sc.mqttAlive.fall ? 1.5 : 0,
    }),
  },
  {
    id: 'wire_pic_esp32_serial',
    label: 'Pi C ↔ ESP32 · USB 시리얼 115200',
    shortLabel: 'USB 시리얼 (PING · LEVEL)',
    protocol: 'USB 시리얼 115200',
    category: 'serial',
    fromNode: 'Pi C (central/esp32.py)',
    fromPin: '/dev/ttyUSB0 (시험: socket://127.0.0.1:7000)',
    toNode: 'ESP32 (esp32_controller.ino)',
    toPin: 'USB',
    points: [
      [1.2, 0.56, -2.5],
      [2.0, 0.85, -0.4],
      [2.6, 0.85, 1.0],
      [2.9, 0.56, 2.25],
    ],
    codeLang: 'text',
    codeBlock: `# 한 줄에 명령 하나 (통신 약속 6장)
Pi C → ESP32
  PING        0.2초마다. 0.5초 넘게 없으면 ESP32가 스스로 정지 + 잠금
  LEVEL:0~3   바뀌면 바로, 그대로여도 0.2초마다. 3이면 정지 + 잠금
  UNLOCK      잠금 풀기 (0단계일 때만)
  START       모터 시작

ESP32 → Pi C
  PONG · MOTOR:0/1 · LATCH:0/1 · ERR:<이유>`,
    dualSafetyNote:
      'Pi C 프로그램이 멈추거나 USB가 빠져 PING이 0.5초 넘게 끊기면, ESP32가 Pi C 명령 없이도 스스로 멈추고 잠가요 (ERR:heartbeat_lost). Pi C는 1초 동안 PONG이 없으면 ESP32 응답 없음으로 보고 포트를 다시 열어요.',
    getDynamicState: (sc) => ({
      active: sc.watchdogAlive,
      danger: sc.level === 3,
      fault: !sc.watchdogAlive,
      color: !sc.watchdogAlive
        ? PROTOCOL_COLORS.FAULT
        : sc.level === 3
          ? PROTOCOL_COLORS.DANGER
          : PROTOCOL_COLORS.SERIAL,
      statusText: !sc.watchdogAlive
        ? 'PING 끊김 (0.5초 넘음) → ERR:heartbeat_lost'
        : `보냄 ${sc.esp32Serial.tx} · 받음 ${sc.esp32Serial.rx}`,
      packetSpeed: !sc.watchdogAlive ? 0 : 1.7,
    }),
  },
  {
    id: 'wire_pic_monitor_ws',
    label: 'Pi C → 화면 · 웹소켓 :9001',
    shortLabel: '웹소켓 (중앙 상태)',
    protocol: 'MQTT 웹소켓 :9001',
    category: 'ws',
    fromNode: 'Pi C (Mosquitto)',
    fromPin: 'WS :9001',
    toNode: '7인치 화면 · 웹 (web/src/main.ts)',
    toPin: 'mqtt.js',
    points: [
      [1.7, 0.7, -3.5],
      [3.6, 1.35, -3.7],
      [5.5, 1.5, -3.5],
    ],
    codeLang: 'json',
    codeBlock: `// stillsafe/central/state (retain)
{
  "v": 1, "level": 2, "reason": "hand_middle",
  "motor": true, "latched": false,
  "devices": { "hand": true, "fall": true, "esp32": true },
  "ts": 1764134408.52
}
// 화면 → 중앙: stillsafe/central/cmd = "start" (재가동 요청, ?control=1)`,
    dualSafetyNote:
      '화면은 보기 위주예요. 브라우저가 꺼져도 판단과 기계 제어에는 영향이 없어요. retain으로 남은 옛 상태에 속지 않도록 3초 동안 새 소식이 없으면 "중앙 응답 없음"을 띄워요.',
    getDynamicState: (sc) => ({
      active: true,
      danger: sc.level === 3,
      fault: false,
      color: sc.level === 3 ? PROTOCOL_COLORS.DANGER : PROTOCOL_COLORS.WS,
      statusText: `level=${sc.level} · reason=${sc.reason}`,
      packetSpeed: 1.3,
    }),
  },
  {
    id: 'wire_mjpeg_streams',
    label: 'Pi A · Pi B → 화면 · 카메라 영상 (MJPEG)',
    shortLabel: '카메라 영상 :8000 / :8001',
    protocol: 'HTTP MJPEG',
    category: 'mjpeg',
    fromNode: 'Pi A · Pi B (common/mjpeg.py)',
    fromPin: ':8000 원본 / :8001 표시 영상',
    toNode: '웹 · 블랙박스 녹화 (recorder/)',
    toPin: '<img src=".../stream.mjpg">',
    points: [
      [-6.0, 0.85, 2.0],
      [-2.5, 3.05, 0.2],
      [2.2, 3.05, -2.0],
      [5.6, 1.9, -3.2],
    ],
    branchPoints: [
      [-6.0, 0.85, -3.5],
      [-1.5, 3.05, -3.6],
      [2.2, 3.05, -2.0],
    ],
    codeLang: 'text',
    codeBlock: `# common/mjpeg.py — Pi A·B 같이 씀
:8000  원본 영상
:8001  표시 영상 (Pi A: 구역·손 / Pi B: 사람 박스·관절)
보는 사람이 없으면 JPEG로 바꾸지 않음 → AI 판단에 부담 없음

# recorder/ (Pi C): :8001 을 늘 받아 최근 10초를 메모리에 두었다가
# 3단계가 되면 직전 10초 + 직후 10초를 저장`,
    dualSafetyNote:
      '영상은 보기와 녹화에만 쓰고 판단에는 쓰지 않아요. 영상이 끊겨도 AI 판단 스레드는 멈추지 않아요.',
    getDynamicState: (sc) => ({
      active: sc.mqttAlive.fall,
      danger: false,
      fault: false,
      color: PROTOCOL_COLORS.MJPEG,
      statusText: sc.level === 3 ? '3단계 → 블랙박스 저장 중 (앞뒤 10초)' : '영상 보는 중',
      packetSpeed: 1.1,
    }),
  },
  {
    id: 'wire_esp32_l293d',
    label: 'ESP32 → L293D → TT 모터',
    shortLabel: '모터 EN 23 · IN 22/21',
    protocol: 'PWM 1kHz + H브리지',
    category: 'actuator',
    fromNode: 'ESP32',
    fromPin: 'GPIO 23 (EN), 22 (IN1), 21 (IN2)',
    toNode: 'L293D → TT 모터 1개',
    toPin: 'EN / IN1 / IN2',
    points: [
      [3.9, 0.48, 2.7],
      [5.1, 0.56, 2.7],
      [6.2, 0.48, 2.7],
    ],
    codeLang: 'cpp',
    codeBlock: `const int MOTOR_EN = 23, MOTOR_IN1 = 22, MOTOR_IN2 = 21;
// 시작: IN1=HIGH, IN2=LOW, PWM 255 (100%)
// 정지: IN1=HIGH, IN2=HIGH 0.3초 브레이크 → 전원 끔`,
    dualSafetyNote:
      '모터를 움직이는 건 ESP32뿐이에요. LEVEL:3이나 PING 끊김(0.5초) 중 하나라도 생기면 브레이크로 멈춰요.',
    getDynamicState: (sc) => ({
      active: sc.motor,
      danger: sc.latched,
      fault: false,
      color: sc.motor ? PROTOCOL_COLORS.POWER_MOTOR : PROTOCOL_COLORS.DANGER,
      statusText: sc.motor ? '도는 중 (PWM 255)' : '브레이크로 멈춤 · 잠금 (LATCH:1)',
      packetSpeed: sc.motor ? 2.0 : 0,
    }),
  },
  {
    id: 'wire_esp32_io',
    label: 'ESP32 → RGB LED · 부저',
    shortLabel: 'RGB LED · 부저',
    protocol: 'GPIO',
    category: 'actuator',
    fromNode: 'ESP32',
    fromPin: 'GPIO 16, 4, 17, 18',
    toNode: 'RGB LED 1개 · 부저',
    toPin: 'LED_R/G/B, BUZZER',
    points: [
      [3.4, 0.45, 3.3],
      [3.4, 0.52, 4.5],
      [3.4, 0.45, 5.4],
    ],
    codeLang: 'cpp',
    codeBlock: `const int LED_R = 16, LED_G = 4, LED_B = 17, BUZZER = 18;
const bool COMMON_ANODE = false;  // 공통 캐소드 RGB LED
const int YELLOW_G = 8;           // 노랑 = 빨강 + 초록 8%`,
    dualSafetyNote:
      'LED와 부저는 ESP32에 바로 붙어 있어서 네트워크가 끊겨도 현장에서 단계를 볼 수 있어요.',
    getDynamicState: (sc) => ({
      active: true,
      danger: sc.level === 3,
      fault: false,
      color: LEVEL_META[sc.level].color,
      statusText: `LED ${LED_TEXT[sc.ledMode]} · 부저 ${BUZZER_TEXT[sc.buzzerMode]}`,
      packetSpeed: sc.level >= 2 ? 1.8 : 0.7,
    }),
  },
  {
    id: 'wire_pic_speaker',
    label: 'Pi C → 스피커 · 음성 안내',
    shortLabel: '스피커 (음성)',
    protocol: 'USB 오디오',
    category: 'ws',
    fromNode: 'Pi C (speaker/main.py)',
    fromPin: 'USB',
    toNode: '스피커',
    toPin: 'aplay',
    points: [
      [1.3, 0.48, -4.1],
      [2.6, 0.65, -4.9],
      [3.8, 0.55, -5.1],
    ],
    codeLang: 'text',
    codeBlock: `# speaker/main.py: 중앙 상태의 reason 이 바뀌면 그 소리
safe         "안전 상태로 돌아왔어요."
two_people   "2인 1조 인원이 부족해요."
hand_middle  "손이 경고 구역에 들어왔어요. 손을 빼 주세요."
hand_inner · fall · no_people · one_person · device_error → 멈춤 안내 (반복)`,
    dualSafetyNote:
      '부저는 "삐" 소리로 바로 알리고, 스피커는 왜 그런지 말로 알려요.',
    getDynamicState: (sc) => ({
      active: sc.level >= 1,
      danger: sc.level === 3,
      fault: false,
      color: sc.level >= 1 ? LEVEL_META[sc.level].color : PROTOCOL_COLORS.AUDIO,
      statusText: sc.speakerAlert ? `"${sc.speakerAlert}"` : '조용함',
      packetSpeed: sc.level >= 1 ? 1.5 : 0,
    }),
  },
];

export const LED_TEXT = {
  green: '초록 켜짐',
  yellow_solid: '노랑 켜짐',
  yellow_blink: '노랑 깜빡',
  red_fast: '빨강 빠르게 깜빡',
  blue_solid: '파랑 켜짐',
  blue_blink: '파랑 깜빡',
};

export const BUZZER_TEXT = {
  off: '꺼짐',
  once: '0.5초 1번',
  blink: '0.5초 간격',
  continuous: '계속',
};

// ============================================================================
// View 2: Pi B 내부 AI 파이프라인 X-Ray (fall/ 실코드 9단계)
// ============================================================================
export const AI_PIPELINE_STAGES = [
  {
    id: 'ai_cam',
    step: '01',
    name: 'Camera Capture',
    koName: '카메라 사진 받기',
    file: 'fall/deploy/camera.py',
    func: 'init_camera(640, 480) / read_frame()',
    tensorIn: 'CSI Sensor',
    tensorOut: 'RGB888 (480, 640, 3)',
    latencyMs: 'Async Thread',
    color: '#38bdf8',
    position: [-8.2, 1.1, -2.0],
    summary:
      '_camera_worker 데몬 스레드가 Picamera2(640×480, RGB888)에서 최신 프레임을 비동기로 읽어 frame_lock 보호 하에 self.latest_frame을 갱신합니다. 추론 스레드는 항상 가장 최신 프레임만 가져가므로 지연 누적(Queue Lag)이 발생하지 않습니다.',
    codeSample: `# fall/deploy/camera.py
config = picam2.create_preview_configuration(
    main={"size": (640, 480), "format": "RGB888"}
)
frame_rgb = picam2.capture_array()`,
  },
  {
    id: 'ai_letterbox',
    step: '02',
    name: 'letterbox 320×320',
    koName: '크기 맞추기',
    file: 'fall/core/preprocess.py',
    func: 'letterbox() → preprocess_frame()',
    tensorIn: '(480, 640, 3) uint8',
    tensorOut: '(1, 3, 320, 320) float32',
    latencyMs: '~7.55 ms',
    color: '#2dd4bf',
    position: [-5.5, 1.1, -2.0],
    summary:
      '종횡비를 유지한 채 320×320 정사각형으로 리사이즈하고 여백을 회색(114)으로 패딩합니다. 이후 BGR→RGB 반전, HWC→NCHW 축 변환, /255.0 float32 정규화를 수행해 YOLOv11n-pose 입력 텐서를 생성합니다.',
    codeSample: `# fall/core/preprocess.py
lb, ratio, (padl, padt) = letterbox(frame, size=320, color=114)
x = (lb[..., ::-1].transpose(2, 0, 1)[None] / 255.0).astype(np.float32)`,
  },
  {
    id: 'ai_yolo',
    step: '03',
    name: 'YOLOv11n-pose INT8',
    koName: '사람 관절 17개 찾기',
    file: 'fall/deploy/main.py & config.py',
    func: 'sess_yolo.run(None, {"images": x})',
    tensorIn: '(1, 3, 320, 320)',
    tensorOut: '(1, 56, 2100) → N×(17, 3)',
    latencyMs: '~85.12 ms',
    color: '#818cf8',
    position: [-2.6, 1.3, -2.0],
    summary:
      '정적 양자화(INT8 PTQ)로 11.11 MB → 3.30 MB(3.37배) 경량화한 yolo11n-pose_int8.onnx를 ONNX Runtime CPU(threads=2)로 실행합니다. 전체 93.84 ms 예산 중 85.12 ms를 차지하며, 사람 박스와 COCO 17개 관절(x, y, conf)을 추출합니다.',
    codeSample: `# fall/deploy/main.py & preprocess.py
raw_onnx = self.sess_yolo.run(None, {"images": x})[0]   # (1, 56, 2100)
boxes, scores, kpts_all = decode_all_people(
    raw_onnx, padl, padt, ratio
) # PERSON_CONF_THRESH=0.5, IOU_THRESH=0.7`,
  },
  {
    id: 'ai_tracker',
    step: '04',
    name: 'MultiPersonFallManager',
    koName: '사람마다 따라가기 · 인원',
    file: 'fall/core/multi_tracker.py',
    func: 'MultiPersonFallManager.update()',
    tensorIn: 'boxes(N,4), kpts(N,17,3)',
    tensorOut: 'PersonTrack[id] + people',
    latencyMs: '~0.15 ms',
    color: '#c084fc',
    position: [0.5, 1.1, -2.0],
    summary:
      '화면 면적 0.5%(MIN_BOX_AREA_RATIO) 미만 노이즈를 제거하고, 발목 중점(15, 16)이 작업 구역(WORK_ZONE_ROI) 내부인지 판정합니다. 0.5*IoU + 0.5*중심거리(≥0.25) Greedy 매칭으로 각 작업자별 독립 PersonTrack을 유지하며 hits≥2인 인원으로 2인 1조(people)를 집계합니다.',
    codeSample: `# fall/core/multi_tracker.py
score = 0.5 * _compute_iou(prev, curr) + 0.5 * dist_score
people_in_zone = sum(
    1 for t in self.tracks.values()
    if t.in_zone and t.missed == 0 and t.hits >= 2
)`,
  },
  {
    id: 'ai_feat38',
    step: '05',
    name: '38D Feature Extract',
    koName: '자세를 숫자 38개로',
    file: 'fall/core/preprocess.py',
    func: 'extract_person_step() / extract_math_features()',
    tensorIn: 'kpts (17, 3) + prev_head_y',
    tensorOut: 'feat_38 (38,) + geom',
    latencyMs: '~0.28 ms',
    color: '#34d399',
    position: [3.4, 1.1, -2.0],
    summary:
      '골반 중심(11,12)을 원점으로 옮기고 몸통 길이(어깨-골반 거리)로 나눈 17관절 정규화 좌표 34D([-5,5] 클립)에, 몸통 각도(torso_angle), 종횡비(H/W aspect_ratio), 머리 수직속도(vy), 상대 신장(rel_height) 4D를 결합해 총 38D 피처를 만듭니다.',
    codeSample: `# fall/core/preprocess.py
norm_xy = np.clip((xy - hip) / torso_len, -5.0, 5.0).flatten() # 34D
torso_angle  = np.arctan2(abs(dx), max(-dy, 1e-3))
aspect_ratio = np.clip(h / (w + 1e-6), 0.0, 10.0)
vy           = np.clip((head_y - prev_head_y) / torso_len, -5.0, 5.0)
rel_height   = np.clip((ankle[1] - shoulder[1]) / torso_len, -5.0, 5.0)
feat_38      = [*norm_xy, torso_angle, aspect_ratio, vy, rel_height]`,
  },
  {
    id: 'ai_deque',
    step: '06',
    name: 'deque(1×38×20)',
    koName: '최근 2초 모으기',
    file: 'fall/core/multi_tracker.py',
    func: 'PersonTrack.dq = deque(maxlen=20)',
    tensorIn: 'feat_38 × 20 frames',
    tensorOut: 'x_seq (1, 38, 20) float32',
    latencyMs: 'O(1) RingBuf',
    color: '#fbbf24',
    position: [3.4, 1.1, 2.2],
    summary:
      '각 작업자 트랙마다 10 FPS × 2.0초 = 20프레임(WINDOW_SIZE=20) 순환 버퍼를 유지합니다. 최초 유효 프레임에서는 20칸을 즉시 채워 워밍업 지연을 없애고, 매 프레임 (1, 38, 20) 연속 메모리 텐서로 전치(transpose)합니다.',
    codeSample: `# fall/core/multi_tracker.py
if len(tr.dq) == 0:
    tr.dq.extend([feat_38] * WINDOW_SIZE) # 20프레임 즉시 초기화
else:
    tr.dq.append(feat_38)
x_seq = np.ascontiguousarray(np.asarray(dq, np.float32).T[None, ...]) # (1,38,20)`,
  },
  {
    id: 'ai_arfdnet',
    step: '07',
    name: 'ARFDNetLite ONNX',
    koName: '2초 흐름 분류',
    file: 'fall/train_pipeline/model.py & export_onnx.py',
    func: 'ARFDNetLite.forward() → fall_arfdnet.onnx',
    tensorIn: '(1, 38, 20)',
    tensorOut: 'probs (3,) [normal, falling, fallen]',
    latencyMs: '~0.63 ms',
    color: '#f97316',
    position: [-0.2, 1.35, 2.2],
    summary:
      '1D-CNN(38→64, MaxPool 20→10, 64→64)으로 순간 급변 동작을 추출하고, 1-Layer GRU(64→32)로 2초 흐름을 인코딩한 뒤 평균(AvgPool 32) + 최댓값(MaxPool 32)을 결합(Latent Feature Pooling 64D)해 3클래스 확률을 출력합니다. Test Recall 100.0%, PR-AUC 0.9476 달성.',
    codeSample: `# fall/train_pipeline/model.py (opset=17 ONNX 변환)
feat = self.conv(x)                     # (B, 38, 20) -> (B, 64, 10)
seq_out, _ = self.gru(feat.transpose(1,2)) # (B, 10, 32)
pooled = torch.cat([seq_out.mean(1), seq_out.max(1).values], dim=1) # (B, 64)
logits = self.classifier(pooled)        # (B, 3): normal / falling / fallen`,
  },
  {
    id: 'ai_fsm',
    step: '08',
    name: 'FallStateTracker',
    koName: '누움 5초면 확정',
    file: 'fall/core/state_tracker.py',
    func: 'FallStateTracker.update(pred_cls, geom, ts)',
    tensorIn: 'pred_cls + geom + motion',
    tensorOut: 'lying, lying_sec, fall_confirmed',
    latencyMs: '~0.10 ms',
    color: '#ef4444',
    position: [-4.0, 1.1, 2.2],
    summary:
      '단순 프레임 오탐을 막기 위해 NORMAL ↔ FALLING → FALLEN 3상태 머신을 운용합니다. FALLING 진입(2연속=0.2s) 후 바닥 안착(motion<0.15, 5프레임=0.5s) 또는 정적 바닥 방치(30프레임=3.0s, torso≥65°) 시 FALLEN이 되며, 누적 누움 시간 lying_sec ≥ 5.0초에서 fall_confirmed=True가 확정됩니다.',
    codeSample: `# fall/core/state_tracker.py & config.py
TRIGGER_STREAK = 2        # 0.2s -> FALLING
LYING_CONFIRM_FRAMES = 5  # 0.5s & motion < 0.15 -> FALLEN
STATIC_LYING_FRAMES = 30  # 3.0s 정적 방치 -> FALLEN
RECOVER_FRAMES = 10       # 1.0s 기립(torso<45°, AR>1.3) -> NORMAL
fall_confirmed = any_lying and (max_lying_sec >= 5.0)`,
  },
  {
    id: 'ai_outputs',
    step: '09',
    name: 'MQTT / MJPEG',
    koName: '결과 보내기',
    file: 'fall/deploy/main.py & mqtt_client.py',
    func: 'FallMqttClient.publish_frame + start_mjpeg_server',
    tensorIn: 'res (people, lying_sec, fall_confirmed)',
    tensorOut: 'MQTT :1883 · MJPEG :8000/:8001',
    latencyMs: 'Total ~93.84 ms',
    color: '#ec4899',
    position: [-7.6, 1.1, 2.2],
    summary:
      '판단 결과를 두 곳으로 보내요. ① MQTT stillsafe/fall (초당 10번, 끊기면 Last Will offline) → Pi C가 판단. ② 영상 :8000(원본) · :8001(박스·관절 그린 표시 영상) → 웹과 블랙박스. GPIO17 출력 코드도 남아 있지만 선을 꽂지 않아 지금은 쓰지 않아요.',
    codeSample: `# fall/deploy/main.py — 결과 보내기
self.mqtt.publish_frame(...)                      # MQTT stillsafe/fall → Pi C
self.view_frame = draw_control_hud(...)           # 표시 영상 :8001
# self.gpio.set_safe(...)  GPIO17: 코드는 있지만 선 없음 (쓰지 않음)`,
  },
];

// ============================================================================
// View 3: 전체 코드베이스 모듈 의존성 3D 네트워크 (실제 파일 & 의존성)
// ============================================================================
export const CODEBASE_CLUSTERS = [
  { id: 'common', label: 'common/ (같이 쓰는 형식)', color: '#2dd4bf', center: [0, 3.2, 0], size: [4.6, 0.18, 2.2] },
  { id: 'hand', label: 'hand/ (Pi A 손 감지)', color: '#38bdf8', center: [-6.5, 1.6, -3.5], size: [2.8, 0.18, 2.0] },
  { id: 'fall', label: 'fall/ (Pi B 쓰러짐)', color: '#34d399', center: [-5.8, 0.0, 2.4], size: [6.4, 0.18, 5.2] },
  { id: 'central', label: 'central/ (Pi C 중앙)', color: '#a855f7', center: [0.8, 0.0, -2.5], size: [4.8, 0.18, 3.4] },
  { id: 'pic_apps', label: 'recorder/ · speaker/', color: '#e879f9', center: [4.3, 0.0, -0.4], size: [3.0, 0.18, 1.4] },
  { id: 'firmware', label: 'firmware/ (ESP32)', color: '#f59e0b', center: [6.2, 0.0, 2.6], size: [4.0, 0.18, 2.8] },
  { id: 'web', label: 'web/ (모니터링 웹)', color: '#818cf8', center: [6.4, 1.8, -3.2], size: [4.6, 0.18, 3.4] },
  { id: 'tools', label: 'tools/ (시험 도구)', color: '#94a3b8', center: [1.0, -2.4, 3.0], size: [4.2, 0.18, 2.2] },
];

export const CODEBASE_NODES = [
  // common/
  {
    id: 'mod_messages', cluster: 'common', label: 'common/messages.py', short: 'messages.py',
    pos: [-1.1, 3.7, 0.0], color: '#2dd4bf',
    exports: ['SCHEMA["stillsafe/hand"]', 'SCHEMA["stillsafe/fall"]', 'ZONES', 'check(data, schema)'],
    summary: 'Pi A·Pi B·Pi C가 공통으로 import하는 MQTT JSON 스키마 및 엄격한 타입 검증기(True가 int로 통과하는 Python 함정 방지).',
  },
  {
    id: 'mod_mjpeg', cluster: 'common', label: 'common/mjpeg.py', short: 'mjpeg.py',
    pos: [1.2, 3.7, 0.0], color: '#2dd4bf',
    exports: ['start_mjpeg_server(get_frame, port=8000, fps=10)', '_Hub', '_encode'],
    summary: 'Pi A·Pi B 추론 프로세스 내부에서 카메라를 재오픈하지 않고 최신 프레임만 온디맨드 JPEG 인코딩해 스트리밍하는 공용 서버.',
  },
  // hand/
  {
    id: 'mod_hand', cluster: 'hand', label: 'hand/ (Pi A 손 감지)', short: 'imx500_angle_integrated_320.py',
    pos: [-6.5, 2.1, -3.5], color: '#38bdf8',
    exports: ['MQTT stillsafe/hand', 'Last Will stillsafe/status/hand', 'AngleZoneTracker (각도별 구역)', 'MJPEG :8000 / :8001', 'camera_tilt.py (서보 GPIO 12/13)'],
    summary: 'AI 카메라(IMX500)로 손 모양을 찾고, 카메라 방향(서보 각도)에 맞춰 보정해 둔 구역과 비교해 손이 어느 구역(inner / middle / visible / none)인지 Pi C로 MQTT를 보내는 Pi A 코드 (--operational).',
  },
  // fall/
  {
    id: 'mod_fall_config', cluster: 'fall', label: 'fall/configs/config.py', short: 'config.py',
    pos: [-5.8, 0.55, 0.7], color: '#34d399',
    exports: ['IMG_SIZE=320', 'WINDOW_SIZE=20', 'NUM_FEATURES=38', 'FALL_CONFIRM_SEC=5.0', 'TARGET_FPS=10'],
    summary: '학습과 라즈베리파이 배포가 100% 동일한 하이퍼파라미터·임계값·MQTT/GPIO 상수를 공유하는 SSOT 설정 모듈.',
  },
  {
    id: 'mod_fall_preprocess', cluster: 'fall', label: 'fall/core/preprocess.py', short: 'preprocess.py',
    pos: [-7.9, 0.55, 2.3], color: '#34d399',
    exports: ['preprocess_frame()', 'decode_all_people()', 'extract_person_step()', 'extract_math_features()'],
    summary: 'letterbox 320×320 전처리, YOLO 포즈 NMS 디코딩, 38차원 기하·속도 피처 벡터 추출을 담당.',
  },
  {
    id: 'mod_fall_state', cluster: 'fall', label: 'fall/core/state_tracker.py', short: 'state_tracker.py',
    pos: [-5.8, 0.55, 4.1], color: '#34d399',
    exports: ['FallStateTracker.update()', 'NORMAL / FALLING / FALLEN', 'LYING_CONFIRM_FRAMES=5'],
    summary: '단일 작업자의 낙상 전이·바닥 안착·정적 방치(3초)·기립 복귀(1초)·관절 가림 유예(1.5초)를 관리하는 3-State FSM.',
  },
  {
    id: 'mod_fall_multi', cluster: 'fall', label: 'fall/core/multi_tracker.py', short: 'multi_tracker.py',
    pos: [-5.8, 0.55, 2.4], color: '#34d399',
    exports: ['MultiPersonFallManager', 'PersonTrack(dq=deque(20))', 'is_in_work_zone()'],
    summary: '다중 작업자 ID 매칭, 작업 구역(ROI) 인원 집계(2인 1조), 인원별 ARFDNetLite 추론 및 최위험 작업자 요약.',
  },
  {
    id: 'mod_fall_main', cluster: 'fall', label: 'fall/deploy/main.py', short: 'deploy/main.py',
    pos: [-3.5, 0.55, 2.4], color: '#10b981',
    exports: ['FallDetectionSystem', '--role main (Pi B) / sub (Pi D)', 'SubCameraReceiver (stillsafe/fall_sub)', 'MJPEG :8000 / :8001'],
    summary: 'Pi B·Pi D 시작 파일. 카메라·추론·MQTT·영상 스레드를 돌리고, Pi B는 Pi D 결과를 받아 합쳐서 보내요 (GPIO17 출력 코드는 남아 있지만 선을 꽂지 않음).',
  },
  {
    id: 'mod_fall_mqtt', cluster: 'fall', label: 'fall/deploy/mqtt_client.py', short: 'mqtt_client.py',
    pos: [-3.5, 0.55, 0.7], color: '#10b981',
    exports: ['FallMqttClient.publish_frame()', 'will_set("stillsafe/status/fall", "offline")'],
    summary: 'common/messages.py 스키마 검증 후 stillsafe/fall 10 FPS 발행 및 LWT offline 자동 등록을 처리.',
  },
  {
    id: 'mod_fall_cam', cluster: 'fall', label: 'fall/deploy/camera.py', short: 'camera.py',
    pos: [-7.9, 0.55, 4.0], color: '#10b981',
    exports: ['init_camera(640, 480)', 'read_frame(picam2)'],
    summary: 'Raspberry Pi OS용 Picamera2 640×480 RGB888 캡처 래퍼.',
  },
  {
    id: 'mod_fall_model', cluster: 'fall', label: 'fall/train_pipeline/model.py & export_onnx.py', short: 'model.py / export_onnx.py',
    pos: [-3.6, 0.55, 4.1], color: '#059669',
    exports: ['ARFDNetLite(38→64→GRU32→3)', 'export_all() → fall_arfdnet.onnx'],
    summary: '1D-CNN + GRU + Latent Feature Pooling 모델 정의 및 PyTorch↔ONNX 무결성 검증(opset 17) 변환 파이프라인.',
  },
  // central/
  {
    id: 'mod_central_main', cluster: 'central', label: 'central/main.py · core.py', short: 'main.py · core.py',
    pos: [0.8, 0.55, -2.4], color: '#a855f7',
    exports: ['Central.step() 0.1초마다', 'TIMEOUT_SEC=3', 'HOLD_SEC=2', 'PING_SEC=0.2', 'stillsafe/central/state'],
    summary: 'Pi C 중앙. main.py가 MQTT·ESP32·기록을 이어 붙이고, core.py의 Central이 받기·검사·끊김 감지·단계 유지·ESP32 제어·상태 발행을 해요 (시험: central/test_core.py).',
  },
  {
    id: 'mod_central_rules', cluster: 'central', label: 'central/rules.py', short: 'central/rules.py',
    pos: [-0.8, 0.55, -3.4], color: '#c084fc',
    exports: ['decide_level(hand, fall, all_ok, short_sec, empty_sec)', 'active_reasons()', 'restart_block()', 'TWO_PERSON_SEC=10', 'ONE_PERSON_SEC=15', 'NO_PEOPLE_SEC=5'],
    summary: '단계(0~3)를 정하는 함수. 먼저 걸리는 순서: device_error > hand_inner > fall > no_people > one_person > hand_middle > two_people > safe.',
  },
  {
    id: 'mod_central_esp32', cluster: 'central', label: 'central/esp32.py', short: 'central/esp32.py',
    pos: [2.2, 0.55, -1.6], color: '#c084fc',
    exports: ['Esp32(port, BAUD=115200)', 'send()', '_read_loop()', 'motor / latched / last_pong'],
    summary: 'ESP32와 USB 시리얼로 주고받는 부분. 포트가 끊기면 2초마다 다시 열어 봐요.',
  },
  // firmware/
  {
    id: 'mod_esp32_ino', cluster: 'firmware', label: 'firmware/esp32_controller/esp32_controller.ino', short: 'esp32_controller.ino',
    pos: [6.0, 0.55, 2.2], color: '#f59e0b',
    exports: ['WATCHDOG_MS=500', 'L293D PWM / 브레이크', 'RGB LED · 부저', 'PING · LEVEL · UNLOCK · START'],
    summary: 'ESP32 펌웨어. PING 끊김 감시(워치독), 브레이크, 정지 잠금(LATCH), LED·부저를 맡아요.',
  },
  {
    id: 'mod_test_pi', cluster: 'firmware', label: 'firmware/esp32_controller/test_pi.py', short: 'test_pi.py',
    pos: [6.5, 0.55, 3.5], color: '#fbbf24',
    exports: ['자동 PING 0.2s', '수동 LEVEL/UNLOCK/START CLI'],
    summary: 'Pi C 없이 PC에서 실물 ESP32 펌웨어의 워치독·잠금·모터·LED를 수동 검증하는 CLI 도구.',
  },
  // web/ & display/
  {
    id: 'mod_web_main', cluster: 'web', label: 'web/src/main.ts', short: 'web/src/main.ts',
    pos: [5.5, 2.35, -2.8], color: '#818cf8',
    exports: ['mqtt.connect(WS :9001)', '중앙 응답 없음 (3초)', '카메라 영상 · 크게 보기', '기록 패널 · 블랙박스 재생', '재가동 버튼 (?control=1)'],
    summary: '모니터링 웹 (TypeScript + Vite). Pi C 7인치 화면과 휴대폰·노트북에서 같은 페이지를 봐요.',
  },
  {
    id: 'mod_web_config', cluster: 'web', label: 'web/src/config.ts & state.ts', short: 'config.ts / state.ts',
    pos: [7.5, 2.35, -2.3], color: '#6366f1',
    exports: ['MQTT_URL', 'CAMS', 'parseState/Hand/Fall', 'LEVEL_NAME / REASON_TEXT'],
    summary: 'URL 파라미터/?env 기반 브로커·카메라 주소 결정 및 수신 JSON 타입 가드 파서.',
  },
  {
    id: 'mod_web_server', cluster: 'web', label: 'deploy/web_server.py', short: 'web_server.py',
    pos: [6.5, 2.35, -4.1], color: '#818cf8',
    exports: [':8080 web/dist', '녹화 파일 내보내기'],
    summary: 'Pi C에서 웹(web/dist)과 블랙박스 녹화를 :8080으로 내주는 작은 서버. 7인치 화면은 켜지면 이 주소를 화면 가득 띄워요.',
  },
  // Pi C 의 다른 프로그램
  {
    id: 'mod_eventlog', cluster: 'central', label: 'central/eventlog.py', short: 'eventlog.py',
    pos: [-0.6, 0.55, -1.4], color: '#c084fc',
    exports: ['logs/날짜.csv', 'stillsafe/central/log (retain)'],
    summary: '사건 기록. 단계가 바뀌거나 기계가 멈추고 다시 돌 때 날짜별 CSV에 한 줄씩 남기고, 웹 기록 패널에 보낼 요약을 만들어요.',
  },
  {
    id: 'mod_recorder', cluster: 'pic_apps', label: 'recorder/ (블랙박스)', short: 'recorder/',
    pos: [3.6, 0.55, -0.4], color: '#e879f9',
    exports: ['3단계 순간 직전 10초 + 직후 10초', 'recordings/날짜_이유/'],
    summary: '두 카메라의 표시 영상(:8001)을 늘 받아 최근 10초를 메모리에 두었다가, 중앙이 3단계가 되면 앞뒤 10초를 사진 묶음으로 저장해요.',
  },
  {
    id: 'mod_speaker', cluster: 'pic_apps', label: 'speaker/ (음성 안내)', short: 'speaker/',
    pos: [5.0, 0.55, -0.4], color: '#e879f9',
    exports: ['reason → wav (aplay)', '위험은 풀릴 때까지 반복'],
    summary: '중앙 상태의 이유(reason)가 바뀌면 미리 만든 한국어 안내 소리를 틀어요.',
  },
  // tools/
  {
    id: 'mod_fake_esp32', cluster: 'tools', label: 'tools/fake_esp32.py', short: 'fake_esp32.py',
    pos: [2.0, -1.85, 3.0], color: '#94a3b8',
    exports: ['TCP socket://127.0.0.1:7000', 'PING/PONG', '0.5s Watchdog', 'MOTOR/LATCH'],
    summary: '실물 ESP32 없이 노트북에서 central/esp32.py의 시리얼 프로토콜과 워치독을 테스트하는 TCP 가짜 ESP32.',
  },
  {
    id: 'mod_fake_cam', cluster: 'tools', label: 'tools/fake_cam.py', short: 'fake_cam.py',
    pos: [0.0, -1.85, 3.0], color: '#94a3b8',
    exports: ['HTTP :8000/stream.mjpg', 'Pillow 640×480 @ 10 FPS'],
    summary: '카메라 없이 web/ 대시보드의 MJPEG 스트림 및 재연결 로직을 테스트하는 가짜 카메라 서버.',
  },
];

export const CODEBASE_EDGES = [
  // Python imports
  { id: 'e1', from: 'mod_central_main', to: 'mod_central_rules', kind: 'import', label: 'import decide_level', color: '#c084fc' },
  { id: 'e2', from: 'mod_central_main', to: 'mod_central_esp32', kind: 'import', label: 'import Esp32', color: '#c084fc' },
  { id: 'e3', from: 'mod_central_main', to: 'mod_messages', kind: 'import', label: 'import SCHEMA, check', color: '#2dd4bf' },
  { id: 'e4', from: 'mod_fall_mqtt', to: 'mod_messages', kind: 'import', label: 'import SCHEMA, check', color: '#2dd4bf' },
  { id: 'e5', from: 'mod_fall_main', to: 'mod_mjpeg', kind: 'import', label: 'start_mjpeg_server (:8000/:8001)', color: '#2dd4bf' },
  { id: 'e6', from: 'mod_fall_main', to: 'mod_fall_config', kind: 'import', label: 'import SSOT config', color: '#34d399' },
  { id: 'e7', from: 'mod_fall_main', to: 'mod_fall_preprocess', kind: 'import', label: 'preprocess_frame / decode_all_people', color: '#34d399' },
  { id: 'e8', from: 'mod_fall_main', to: 'mod_fall_multi', kind: 'import', label: 'MultiPersonFallManager', color: '#34d399' },
  { id: 'e9', from: 'mod_fall_multi', to: 'mod_fall_state', kind: 'import', label: 'FallStateTracker', color: '#34d399' },
  { id: 'e10', from: 'mod_fall_main', to: 'mod_fall_mqtt', kind: 'import', label: 'FallMqttClient', color: '#34d399' },
  { id: 'e11', from: 'mod_fall_main', to: 'mod_fall_cam', kind: 'import', label: 'init_camera / read_frame', color: '#34d399' },
  { id: 'e12', from: 'mod_fall_model', to: 'mod_fall_main', kind: 'onnx', label: 'fall_arfdnet.onnx (opset 17)', color: '#10b981' },
  { id: 'e13', from: 'mod_web_main', to: 'mod_web_config', kind: 'import', label: 'import config & state parsers', color: '#818cf8' },
  // Runtime Protocols
  { id: 'e14', from: 'mod_hand', to: 'mod_central_main', kind: 'mqtt', label: 'MQTT stillsafe/hand (:1883)', color: '#38bdf8' },
  { id: 'e15', from: 'mod_fall_mqtt', to: 'mod_central_main', kind: 'mqtt', label: 'MQTT stillsafe/fall + LWT (:1883)', color: '#38bdf8' },
  { id: 'e16', from: 'mod_central_esp32', to: 'mod_esp32_ino', kind: 'serial', label: 'USB Serial 115200 (PING/LEVEL/MOTOR)', color: '#fbbf24' },
  { id: 'e25', from: 'mod_hand', to: 'mod_messages', kind: 'import', label: 'import SCHEMA, check', color: '#2dd4bf' },
  { id: 'e26', from: 'mod_central_main', to: 'mod_eventlog', kind: 'import', label: 'import EventLog', color: '#c084fc' },
  { id: 'e27', from: 'mod_central_main', to: 'mod_recorder', kind: 'mqtt', label: 'stillsafe/central/state → 3단계면 녹화', color: '#38bdf8' },
  { id: 'e28', from: 'mod_central_main', to: 'mod_speaker', kind: 'mqtt', label: 'stillsafe/central/state → 음성', color: '#38bdf8' },
  { id: 'e29', from: 'mod_mjpeg', to: 'mod_recorder', kind: 'mjpeg', label: 'MJPEG :8001 → 블랙박스', color: '#2dd4bf' },
  { id: 'e30', from: 'mod_web_server', to: 'mod_web_main', kind: 'import', label: ':8080 으로 웹 내보내기', color: '#818cf8' },
  { id: 'e19', from: 'mod_central_main', to: 'mod_web_main', kind: 'ws', label: 'WS :9001 중앙 상태 · 기록 / 재가동 요청', color: '#a855f7' },
  { id: 'e21', from: 'mod_mjpeg', to: 'mod_web_main', kind: 'mjpeg', label: 'HTTP MJPEG :8000 / :8001', color: '#2dd4bf' },
  { id: 'e22', from: 'mod_central_esp32', to: 'mod_fake_esp32', kind: 'sim', label: 'socket://127.0.0.1:7000 (시험용)', color: '#94a3b8' },
  { id: 'e23', from: 'mod_fake_cam', to: 'mod_web_main', kind: 'sim', label: 'MJPEG :8000 가짜 카메라 (시험용)', color: '#94a3b8' },
  { id: 'e24', from: 'mod_test_pi', to: 'mod_esp32_ino', kind: 'serial', label: 'USB Serial 수동 검증', color: '#fbbf24' },
];
