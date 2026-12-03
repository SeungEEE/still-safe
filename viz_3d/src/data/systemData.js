// Still Safe 실제 코드베이스 기반 3D 디지털 트윈 단일 진실 공급원 (SSOT)
// 추출 대상: common/, central/, firmware/, web/, display/, fall/, hand/, tools/

export const PROTOCOL_COLORS = {
  GPIO_SAFE: '#03b26c',
  GPIO_WARN: '#fe9800',
  GPIO_DANGER: '#f04452',
  GPIO_BACKUP: '#e11d48',
  MQTT: '#3182f6',
  WS: '#7c3aed',
  SERIAL: '#d97706',
  MJPEG: '#0d9488',
  POWER_MOTOR: '#ea580c',
  HDMI_AUDIO: '#4f46e5',
  GND: '#6b7684',
  FAULT: '#f04452',
};

export const LEVEL_META = {
  0: { name: '안전', title: '지금은 안전해요', color: '#03b26c', ink: '#03b26c', badgeBg: '#e5f8ef', border: '#a7e8cb' },
  1: { name: '주의', title: '주의가 필요해요', color: '#ffc342', ink: '#c48c00', badgeBg: '#fff8e6', border: '#ffe099' },
  2: { name: '경고', title: '경고 상태예요', color: '#fe9800', ink: '#d97706', badgeBg: '#fff3e0', border: '#ffd08a' },
  3: { name: '위험', title: '위험해요 · 즉시 정지', color: '#f04452', ink: '#f04452', badgeBg: '#ffeeee', border: '#fbc2c7' },
};

// ============================================================================
// 5가지 시나리오 시뮬레이터 (central/rules.py + esp32_controller.ino 실로직 연동)
// ============================================================================
export const SCENARIOS = [
  {
    id: 'normal',
    shortLabel: '정상 가동',
    badge: 'LEVEL 0 · SAFE',
    title: '정상 가동 (2인 1조, 모터 회전)',
    level: 0,
    reason: 'safe',
    reasonKo: '이상 없이 작업 중이에요 (2인 1조 준수)',
    ruleExpr: 'all_ok=True, signal.inner=False, signal.fall=False, signal.middle=False, short_sec=0 < 3s → (0, "safe")',
    motor: true,
    latched: false,
    latchQuiet: false,
    buzzerMode: 'off', // off | once | blink | continuous
    ledMode: 'green',  // green | yellow_solid | yellow_blink | red_fast
    speakerAlert: null,
    mqttAlive: { hand: true, fall: true, central: true, esp32: true },
    gpioMismatch: false,
    watchdogAlive: true,
    gpio: {
      handWarnHigh: true,   // Pi A GPIO17 -> Pi C GPIO17 (3.3V 안전)
      handDangerHigh: true, // Pi A GPIO27 -> Pi C GPIO27 & ESP32 GPIO25 (3.3V 안전)
      fallDangerHigh: true, // Pi B GPIO17 -> Pi C GPIO22 & ESP32 GPIO26 (3.3V 안전)
    },
    handMsg: {
      v: 1, seq: 1420, ts: 1764134400.12,
      zone: 'visible',
      signal: { inner: false, middle: false },
      conf: 0.94, infer_ms: 42,
    },
    fallMsg: {
      v: 1, seq: 2815, ts: 1764134400.14,
      people: 2, lying: false, lying_sec: 0.0,
      signal: { fall: false },
      conf: 0.92, infer_ms: 93,
    },
    centralState: {
      v: 1, ts: 1764134400.15,
      level: 0, reason: 'safe',
      motor: true, latched: false,
      devices: { hand: true, fall: true, esp32: true },
    },
    esp32Serial: {
      tx: 'PING (0.2s) / LEVEL:0',
      rx: 'PONG / MOTOR:1 / LATCH:0',
      note: '정상 운전 중: L293D EN=PWM(255), IN1=HIGH, IN2=LOW 로 TT 롤러 모터 2개 정속 회전',
    },
    aiPipeline: {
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
    },
  },
  {
    id: 'caution',
    shortLabel: '1단계 주의',
    badge: 'LEVEL 1 · CAUTION',
    title: '1단계 주의: 2인 1조 인원 부족 (people < 2)',
    level: 1,
    reason: 'two_people',
    reasonKo: '2인 1조 인원이 부족해요 (people=1, 4.2초 지속 ≥ 3초)',
    ruleExpr: 'fall["people"] == 1 → short_sec=4.2 >= TWO_PERSON_SEC(3) → (1, "two_people")',
    motor: true,
    latched: false,
    latchQuiet: false,
    buzzerMode: 'once',
    ledMode: 'yellow_solid',
    speakerAlert: '주의: 2인 1조 작업 인원이 부족합니다',
    mqttAlive: { hand: true, fall: true, central: true, esp32: true },
    gpioMismatch: false,
    watchdogAlive: true,
    gpio: {
      handWarnHigh: true,
      handDangerHigh: true,
      fallDangerHigh: true,
    },
    handMsg: {
      v: 1, seq: 1451, ts: 1764134404.22,
      zone: 'none',
      signal: { inner: false, middle: false },
      conf: 0.91, infer_ms: 41,
    },
    fallMsg: {
      v: 1, seq: 2856, ts: 1764134404.25,
      people: 1, lying: false, lying_sec: 0.0,
      signal: { fall: false },
      conf: 0.91, infer_ms: 92,
    },
    centralState: {
      v: 1, ts: 1764134404.26,
      level: 1, reason: 'two_people',
      motor: true, latched: false,
      devices: { hand: true, fall: true, esp32: true },
    },
    esp32Serial: {
      tx: 'LEVEL:1 / PING (0.2s)',
      rx: 'PONG / MOTOR:1 / LATCH:0',
      note: 'LED_Y(GPIO17) 상시 점등, BUZZER(GPIO18) 0.5초 1회 경보음. 모터는 계속 가동되며 인원 복귀 시 HOLD_SEC(2초) 뒤 Level 0 복귀.',
    },
    aiPipeline: {
      people: 1,
      poseConf: 0.91,
      torsoDeg: 11.2,
      aspectRatio: 2.04,
      vy: 0.01,
      relHeight: 1.88,
      motion: 0.028,
      probs: [0.94, 0.04, 0.02],
      fsmState: 'NORMAL',
      lyingSec: 0.0,
      fallConfirmed: false,
      inferMs: 92.1,
    },
  },
  {
    id: 'warning',
    shortLabel: '2단계 경고',
    badge: 'LEVEL 2 · WARNING',
    title: '2단계 경고: 손 끼임 경고 구역 (Pi A 경고 GPIO LOW)',
    level: 2,
    reason: 'hand_middle',
    reasonKo: '손이 경고 구역(middle)에 들어왔어요',
    ruleExpr: 'hand["signal"]["middle"] == True & Pi A GPIO17 == LOW(0V) → (2, "hand_middle")',
    motor: true,
    latched: false,
    latchQuiet: false,
    buzzerMode: 'blink',
    ledMode: 'yellow_blink',
    speakerAlert: '경고: 작업자 손이 롤러 경고 구역에 접근했습니다',
    mqttAlive: { hand: true, fall: true, central: true, esp32: true },
    gpioMismatch: false,
    watchdogAlive: true,
    gpio: {
      handWarnHigh: false,  // Pi A GPIO17 LOW (0V 경고)
      handDangerHigh: true, // 아직 위험(inner) 구역 진입 전
      fallDangerHigh: true,
    },
    handMsg: {
      v: 1, seq: 1492, ts: 1764134408.50,
      zone: 'middle',
      signal: { inner: false, middle: true },
      conf: 0.96, infer_ms: 44,
    },
    fallMsg: {
      v: 1, seq: 2899, ts: 1764134408.51,
      people: 2, lying: false, lying_sec: 0.0,
      signal: { fall: false },
      conf: 0.93, infer_ms: 94,
    },
    centralState: {
      v: 1, ts: 1764134408.52,
      level: 2, reason: 'hand_middle',
      motor: true, latched: false,
      devices: { hand: true, fall: true, esp32: true },
    },
    esp32Serial: {
      tx: 'LEVEL:2 / PING (0.2s)',
      rx: 'PONG / MOTOR:1 / LATCH:0',
      note: 'LED_Y(GPIO17) 500ms 점멸 + BUZZER(GPIO18) 0.5초 간격 반복 경보. inner 구역 진입 시 Pi A GPIO27 LOW로 즉시 3단계 차단.',
    },
    aiPipeline: {
      people: 2,
      poseConf: 0.93,
      torsoDeg: 14.5,
      aspectRatio: 1.98,
      vy: 0.03,
      relHeight: 1.85,
      motion: 0.042,
      probs: [0.95, 0.04, 0.01],
      fsmState: 'NORMAL',
      lyingSec: 0.0,
      fallConfirmed: false,
      inferMs: 94.0,
    },
  },
  {
    id: 'danger_fall',
    shortLabel: '3단계 위험',
    badge: 'LEVEL 3 · EMERGENCY',
    title: '3단계 위험: 쓰러짐 확정 (Pi B GPIO17 LOW → 백업 직통선 차단)',
    level: 3,
    reason: 'fall',
    reasonKo: '쓰러진 사람이 있어요 (누움 5.4초 ≥ 5.0초 확정)',
    ruleExpr: 'fall["signal"]["fall"] == True & Pi B GPIO17 == LOW(0V) → ESP32 GPIO26 BACKUP_FALL 즉시 정지+잠금',
    motor: false,
    latched: true,
    latchQuiet: false,
    buzzerMode: 'continuous',
    ledMode: 'red_fast',
    speakerAlert: '위험! 작업자 쓰러짐이 확정되어 기계를 비상 정지했습니다',
    mqttAlive: { hand: true, fall: true, central: true, esp32: true },
    gpioMismatch: false,
    watchdogAlive: true,
    gpio: {
      handWarnHigh: true,
      handDangerHigh: true,
      fallDangerHigh: false, // Pi B GPIO17 -> 0V LOW (비상 차단!)
    },
    handMsg: {
      v: 1, seq: 1550, ts: 1764134416.80,
      zone: 'none',
      signal: { inner: false, middle: false },
      conf: 0.92, infer_ms: 41,
    },
    fallMsg: {
      v: 1, seq: 2982, ts: 1764134416.81,
      people: 2, lying: true, lying_sec: 5.4,
      signal: { fall: true },
      conf: 0.95, infer_ms: 94,
    },
    centralState: {
      v: 1, ts: 1764134416.82,
      level: 3, reason: 'fall',
      motor: false, latched: true,
      devices: { hand: true, fall: true, esp32: true },
    },
    esp32Serial: {
      tx: 'LEVEL:3 / PING (0.2s)',
      rx: 'BACKUP:FALL:1 / MOTOR:0 / LATCH:1 / ERR:backup_fall',
      note: '이중 안전 동시 작동: Pi B GPIO17 LOW가 ESP32 GPIO26(BACKUP_FALL)을 직접 트리거 → L293D 양쪽 HIGH 300ms 브레이크 → 정지 잠금(LATCH:1) + 빨강 LED 100ms 급점멸 + 연속 부저!',
    },
    aiPipeline: {
      people: 2,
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
    id: 'comm_fault',
    shortLabel: '통신 이상',
    badge: 'LEVEL 3 · FAIL-SAFE',
    title: '통신 이상: Wi-Fi/MQTT 타임아웃 또는 gpio_mismatch 감지',
    level: 3,
    reason: 'device_error',
    reasonKo: '장치 연결 이상 (MQTT 3초 타임아웃 / LWT offline / gpio_mismatch)',
    ruleExpr: 'all_ok=False (timeout > 3s or offline) / gpio_mismatch → (3, "device_error") + ESP32 워치독 0.5s 차단',
    motor: false,
    latched: true,
    latchQuiet: false,
    buzzerMode: 'continuous',
    ledMode: 'red_fast',
    speakerAlert: '장치 통신 이상 또는 GPIO 신호 불일치가 감지되어 기계를 정지했습니다',
    mqttAlive: { hand: false, fall: false, central: true, esp32: false },
    gpioMismatch: true,
    watchdogAlive: false,
    gpio: {
      handWarnHigh: true,
      handDangerHigh: false, // 단선/풀다운 LOW 또는 불일치(gpio_mismatch)
      fallDangerHigh: false, // 백업 직통선 FAIL-SAFE LOW
    },
    handMsg: {
      v: 1, seq: 1550, ts: 1764134416.80,
      zone: 'none',
      signal: { inner: false, middle: false },
      status_lwt: 'offline (TIMEOUT > 3.0s)',
    },
    fallMsg: {
      v: 1, seq: 2982, ts: 1764134416.81,
      people: 2, lying: false, lying_sec: 0.0,
      signal: { fall: false },
      status_lwt: 'offline / gpio_mismatch (GPIO17=LOW ≠ MQTT=False)',
    },
    centralState: {
      v: 1, ts: 1764134421.10,
      level: 3, reason: 'device_error',
      motor: false, latched: true,
      devices: { hand: false, fall: false, esp32: false },
    },
    esp32Serial: {
      tx: 'PING 끊김 (> 500ms) / LEVEL:3 (재연결 대기 2s)',
      rx: 'ERR:heartbeat_lost / BACKUP:FALL:1 / MOTOR:0 / LATCH:1',
      note: 'Wi-Fi·MQTT가 완전히 끊기고 Pi C PING마저 0.5초 이상 끊겨도, ESP32 워치독(WATCHDOG_MS=500)과 백업선 내부 풀다운(INPUT_PULLDOWN)이 독자적으로 모터를 정지·잠금합니다!',
    },
    aiPipeline: {
      people: 2,
      poseConf: 0.89,
      torsoDeg: 19.2,
      aspectRatio: 1.75,
      vy: 0.0,
      relHeight: 1.72,
      motion: 0.02,
      probs: [0.88, 0.08, 0.04],
      fsmState: 'NORMAL',
      lyingSec: 0.0,
      fallConfirmed: false,
      inferMs: 93.5,
      commBroken: true,
    },
  },
];

// ============================================================================
// View 1: 3D 하드웨어 보드 & 장치 노드 상세 메타데이터
// ============================================================================
export const HARDWARE_NODES = {
  pi_a: {
    id: 'pi_a',
    category: 'board',
    name: 'Pi A · 손 끼임 AI 노드',
    subtitle: 'Raspberry Pi 4 + AI Camera',
    badge: 'EDGE AI NODE A',
    color: '#3182f6',
    files: ['hand/README.md', 'common/messages.py', 'common/mjpeg.py'],
    classesAndFuncs: [
      'common.messages.check(data, SCHEMA["stillsafe/hand"])',
      'common.mjpeg.start_mjpeg_server(get_frame, port=8000, fps=10)',
      'MQTT Publish: stillsafe/hand & LWT stillsafe/status/hand',
    ],
    pinout: [
      { pin: 'GPIO 27 (Pin 13)', role: '위험 구역(inner) 백업 직통선', spec: 'HIGH 3.3V 안전 / LOW 0V 위험 → Pi C GPIO27 & ESP32 GPIO25' },
      { pin: 'GPIO 17 (Pin 11)', role: '경고 구역(middle) 신호선', spec: 'HIGH 3.3V 안전 / LOW 0V 경고 → Pi C GPIO17' },
      { pin: 'GND (Pin 6/9)', role: '공통 접지 (Common GND)', spec: 'Pi C · ESP32 공통 GND 레일 결합' },
      { pin: 'CSI / USB Cam', role: '작업대 상단 손 카메라', spec: '640×480 @ 10 FPS MJPEG (:8000/stream.mjpg)' },
    ],
    ioSpec: '입력: AI 카메라 영상 → 출력: MQTT JSON(stillsafe/hand), MJPEG(:8000), GPIO27(위험)/GPIO17(경고)',
    summary:
      '작업대 롤러 인근 작업자의 손 위치를 실시간으로 추적해 4개 구역(inner / middle / visible / none)으로 분류합니다. MQTT로 Pi C에 상세 구역과 확정 신호(signal.inner, signal.middle)를 보내며, 위험 구역(inner) 확정 시 GPIO27을 즉시 LOW(0V)로 내려 Pi C와 ESP32(GPIO25)에 하드웨어 직통 차단 신호를 전달합니다.',
    codeSample: `# common/messages.py — stillsafe/hand 스키마
{
  "v": 1, "seq": 1492, "ts": 1764134408.50,
  "zone": "middle",          # ["inner", "middle", "visible", "none"]
  "signal": {
    "inner": false,          # true 시 Pi A GPIO27 -> LOW(0V) -> ESP32 GPIO25
    "middle": true           # true 시 Pi A GPIO17 -> LOW(0V) -> Level 2 경고
  },
  "infer_ms": 44
}`,
  },

  pi_b: {
    id: 'pi_b',
    category: 'board',
    name: 'Pi B · 쓰러짐 + 2인 1조 AI 노드',
    subtitle: 'Raspberry Pi 4 (YOLOv11n-pose INT8 + ARFDNetLite)',
    badge: 'EDGE AI NODE B',
    color: '#03b26c',
    files: [
      'fall/deploy/main.py',
      'fall/configs/config.py',
      'fall/core/preprocess.py',
      'fall/core/multi_tracker.py',
      'fall/core/state_tracker.py',
      'fall/deploy/mqtt_client.py',
      'fall/deploy/camera.py',
      'fall/train_pipeline/model.py',
    ],
    classesAndFuncs: [
      'FallDetectionSystem._camera_worker / _inference_worker',
      'FallGpioOutput(pin=17).set_safe(not res["fall_confirmed"])',
      'MultiPersonFallManager.update() & FallStateTracker.update()',
      'FallMqttClient.publish_frame() (QoS 0, LWT online/offline)',
      'start_mjpeg_server(port=8000 raw, port=8001 HUD)',
    ],
    pinout: [
      { pin: 'GPIO 17 (Pin 11)', role: '쓰러짐 확정 백업 직통선', spec: 'HIGH 3.3V 안전 / LOW 0V(5초 확정·부팅·크래시) → Pi C GPIO22 & ESP32 GPIO26' },
      { pin: 'CSI Picamera2', role: '작업장 광각 카메라', spec: '640×480 RGB888, 10 FPS (E2E 실측 93.84 ms / 10.66 FPS)' },
      { pin: 'LAN / Wi-Fi', role: 'MQTT + Dual MJPEG', spec: 'MQTT 1883(stillsafe/fall) · MJPEG :8000(원본), :8001(HUD)' },
      { pin: 'GND (Pin 6/9)', role: '공통 접지 (Common GND)', spec: 'Pi C · ESP32 공통 GND 레일 결합' },
    ],
    ioSpec: '입력: Picamera2 640×480 → 2-Stage ONNX 추론(320×320 Pose + 1×38×20 ARFDNetLite) → 출력: GPIO17, MQTT, MJPEG ×2',
    summary:
      '4-스레드(카메라·추론·MQTT·MJPEG) 구조로 10 FPS 실시간 추론을 수행합니다. 작업 구역(WORK_ZONE_ROI) 내 인원 수(people)를 카운트해 2인 1조 준수 여부를 감시하고, 각 작업자별 20프레임(2초) 38D 피처 시퀀스를 ARFDNetLite와 3-State 상태머신으로 판정합니다. 누운 자세가 5.0초(FALL_CONFIRM_SEC) 지속되면 GPIO17을 즉시 LOW(0V)로 내려 ESP32(GPIO26)가 모터를 직접 차단하게 합니다.',
    codeSample: `# fall/deploy/main.py — 핵심 동기화 로직
res = self.multi_manager.update(boxes, scores, kpts_all, frame.shape[:2], frame_ts)
self.gpio.set_safe(not res["fall_confirmed"])  # 안전=HIGH(3.3V), 5초 확정=LOW(0V)
self.mqtt.publish_frame(
    people=res["people"], lying=res["lying"],
    lying_sec=res["lying_sec"], fall_confirmed=res["fall_confirmed"],
    conf=res["conf"], infer_ms=infer_ms, frame_ts=frame_ts,
)`,
  },

  pi_c: {
    id: 'pi_c',
    category: 'board',
    name: 'Pi C · 중앙 판단 & 관제 노드',
    subtitle: 'Raspberry Pi 4 · Mosquitto Broker + central/main.py',
    badge: 'CENTRAL CONTROLLER',
    color: '#7c3aed',
    files: [
      'central/main.py',
      'central/rules.py',
      'central/esp32.py',
      'common/messages.py',
      'deploy/stillsafe-central.service',
      'deploy/stillsafe-web.service',
    ],
    classesAndFuncs: [
      'decide_level(hand, fall, all_ok, short_sec) [central/rules.py]',
      'Esp32(port="/dev/ttyUSB0", BAUD=115200) [central/esp32.py]',
      'on_connect / on_message / SCHEMA check [central/main.py]',
      'Mosquitto Broker (TCP 1883 / WebSocket 9001)',
    ],
    pinout: [
      { pin: 'GPIO 17 (IN)', role: 'Pi A 경고 구역 입력', spec: 'Pi A GPIO17 연결 (MQTT signal.middle 교차검증)' },
      { pin: 'GPIO 27 (IN)', role: 'Pi A 위험 구역 입력', spec: 'Pi A GPIO27 분기 연결 (gpio_mismatch 감시)' },
      { pin: 'GPIO 22 (IN)', role: 'Pi B 쓰러짐 입력', spec: 'Pi B GPIO17 분기 연결 (gpio_mismatch 감시)' },
      { pin: 'USB (/dev/ttyUSB0)', role: 'ESP32 시리얼 제어', spec: '115200 bps · PING 0.2s / LEVEL:0~3 / MOTOR·LATCH 수신' },
      { pin: 'HDMI / DSI + USB', role: '관제 모니터 & 스피커', spec: 'web/(8080) & display/index.html 키오스크 + 음성 경보' },
    ],
    ioSpec: '구독: stillsafe/hand, stillsafe/fall, stillsafe/status/# → 발행: stillsafe/central/state(retain) & USB Serial LEVEL:0~3',
    summary:
      'Mosquitto 브로커(TCP 1883 + WebSocket 9001)와 중앙 판단 루프(0.1초 주기)를 실행합니다. 모든 수신 JSON을 common/messages.py SCHEMA로 엄격 검증하고, 3초 타임아웃(TIMEOUT_SEC=3) 또는 LWT offline 수신 시 즉시 3단계 device_error를 발령합니다. 주의(1)·경고(2) 해제 시에는 2초 유지(HOLD_SEC=2)로 깜빡임을 방지하며, 0.2초마다 ESP32에 PING 하트비트를 전송합니다.',
    codeSample: `# central/rules.py — 우선순위 위험 단계 판정
def decide_level(hand, fall, all_ok, short_sec):
    if not all_ok:                return 3, "device_error"  # 3s timeout / offline / mismatch
    if hand["signal"]["inner"]:   return 3, "hand_inner"    # 손 위험 구역
    if fall["signal"]["fall"]:    return 3, "fall"          # 5초 쓰러짐 확정
    if hand["signal"]["middle"]:  return 2, "hand_middle"   # 손 경고 구역
    if short_sec >= 3:            return 1, "two_people"    # 2인 1조 부족 3초+
    return 0, "safe"`,
  },

  esp32: {
    id: 'esp32',
    category: 'board',
    name: 'ESP32 · 최종 안전 인터록 MCU',
    subtitle: 'ESP-WROOM-32 · esp32_controller.ino',
    badge: 'HARDWARE FAIL-SAFE MCU',
    color: '#fe9800',
    files: [
      'firmware/esp32_controller/esp32_controller.ino',
      'firmware/esp32_controller/test_pi.py',
      'firmware/esp32_controller/README.md',
      'tools/fake_esp32.py',
    ],
    classesAndFuncs: [
      'loop(): readSerial → checkWatchdog → readBackup → readSwitches → updateBrake → updateOutputs → report',
      'stopAndLatch(reason) / unlock() / startMotor()',
      'motorStart() / motorStop() (300ms Active Brake)',
      'readBackup() (GPIO25 BACKUP_HAND, GPIO26 BACKUP_FALL)',
    ],
    pinout: [
      { pin: 'GPIO 23 / 22 / 21', role: 'L293D EN(PWM) / IN1 / IN2', spec: '1kHz 8-bit PWM(255), 정지 시 양쪽 HIGH 300ms 브레이크' },
      { pin: 'GPIO 4 / 17 / 16', role: 'LED 초록 / 노랑 / 빨강', spec: '0:초록, 1:노랑, 2:노랑 500ms점멸, 3/잠금:빨강 100ms급점멸' },
      { pin: 'GPIO 18', role: '능동 부저 (BUZZER)', spec: 'HIGH=소리 (모터 동작 중 또는 동작 중 잠김일 때만 울림)' },
      { pin: 'GPIO 32 / 33', role: '시작 스위치 A / B (B안)', spec: 'INPUT_PULLUP → GND, 0.5초 내 동시 올림 시 SWITCH:START' },
      { pin: 'GPIO 25 / 26', role: '백업 직통선 HAND / FALL', spec: 'INPUT_PULLDOWN (단선·LOW=즉시 정지+잠금, Pi C 없이 동작)' },
    ],
    ioSpec: 'USB Serial 115200 bps (Pi C) + 2ch 하드웨어 백업 입력(GPIO25/26) → L293D 모터·LED×3·부저 제어',
    summary:
      'Still Safe 안전 아키텍처의 최후 하드웨어 보루입니다. 전원 인가 시 항상 정지 잠금(latched=true)으로 시작하며, Pi C의 PING이 500ms 이상 끊기거나(heartbeat_lost) 백업 직통선 GPIO25/26이 LOW로 떨어지면 Pi C 명령 없이도 스스로 L293D에 300ms 브레이크를 걸고 잠금(LATCH:1)에 진입합니다. 백업선·단계3·워치독이 모두 해소되기 전까지 UNLOCK을 거부합니다.',
    codeSample: `// firmware/esp32_controller/esp32_controller.ino
void checkWatchdog() {
  if (!latched && millis() - lastPing > 500) stopAndLatch("heartbeat_lost");
}
void readBackup() {
  backupHand = digitalRead(25) == LOW; // <- Pi A GPIO27 (INPUT_PULLDOWN)
  backupFall = digitalRead(26) == LOW; // <- Pi B GPIO17 (INPUT_PULLDOWN)
  if (backupHand)      stopAndLatch("backup_hand");
  else if (backupFall) stopAndLatch("backup_fall");
}`,
  },

  motors: {
    id: 'motors',
    category: 'actuator',
    name: 'L293D 드라이버 & TT 롤러 모터 ×2',
    subtitle: 'H-Bridge PWM Drive + 300ms Active Brake',
    badge: 'ACTUATOR STAGE',
    color: '#ea580c',
    files: ['firmware/esp32_controller/esp32_controller.ino'],
    classesAndFuncs: [
      'motorStart(): IN1=HIGH, IN2=LOW, ledcWrite(23, 255)',
      'motorStop(): IN1=HIGH, IN2=HIGH, ledcWrite(23, 255) [300ms Brake]',
      'updateBrake(): 300ms 경과 후 EN=0, IN1=LOW, IN2=LOW 전원 차단',
    ],
    pinout: [
      { pin: 'L293D EN (Pin 1)', role: 'ESP32 GPIO 23', spec: '1kHz 8-bit PWM (SPEED=255)' },
      { pin: 'L293D IN1 (Pin 2)', role: 'ESP32 GPIO 22', spec: '정회전 HIGH / 브레이크 HIGH' },
      { pin: 'L293D IN2 (Pin 7)', role: 'ESP32 GPIO 21', spec: '정회전 LOW / 브레이크 HIGH' },
      { pin: 'OUT1 / OUT2', role: 'TT 모터 ×2 병렬 구동', spec: '비상 정지 시 단락 제동(Active Braking)으로 관성 최소화' },
    ],
    ioSpec: '입력: ESP32 3-Wire PWM/Dir 제어 → 출력: 산업용 롤러 모형 TT 기어 모터 2기 동기 회전 및 급제동',
    summary:
      '작업대 롤러를 모사하는 TT 기어 모터 2기와 L293D H-Bridge 드라이버입니다. 단순 관성 정지가 아니라 motorStop() 호출 시 IN1·IN2를 모두 HIGH로 300ms(BRAKE_MS) 유지해 전기적 단락 브레이크를 건 뒤 코일 전원을 완전히 차단합니다.',
    codeSample: `void motorStop() {
  digitalWrite(MOTOR_IN1, HIGH); // GPIO 22
  digitalWrite(MOTOR_IN2, HIGH); // GPIO 21 (양쪽 HIGH = 전기 브레이크)
  ledcWrite(MOTOR_EN, 255);      // GPIO 23
  braking = true; brakeStart = millis(); // 300ms 뒤 완전 차단
}`,
  },

  safety_io: {
    id: 'safety_io',
    category: 'actuator',
    name: '현장 경보 패널 (LED ×3 · 부저 · 토글 스위치 · 공통 GND)',
    subtitle: 'GPIO 4/17/16 LED · GPIO 18 Buzzer · GPIO 32/33 Switches',
    badge: 'LOCAL SAFETY I/O',
    color: '#f04452',
    files: ['firmware/esp32_controller/esp32_controller.ino', 'firmware/esp32_controller/README.md'],
    classesAndFuncs: [
      'updateOutputs(): 단계별 LED 패턴 + 모터 동작 조건부 부저 제어',
      'readSwitches(): 30ms 디바운스 + 500ms 동시 조작(TOGETHER_MS) 검증',
    ],
    pinout: [
      { pin: 'GPIO 4 / 17 / 16', role: '초록 / 노랑 / 빨강 LED', spec: '안전=초록 / 주의=노랑 / 경고=노랑점멸 / 위험·잠금=빨강급점멸' },
      { pin: 'GPIO 18', role: '능동 부저 (Active Buzzer)', spec: '모터가 돌 때(또는 돌다 잠겼을 때)만 발음 — 대기 중 오경보 방지' },
      { pin: 'GPIO 32 / 33', role: '2인 시작 토글 스위치 A/B', spec: '둘 다 내렸다 0.5초 내 함께 올려야 시작, 하나라도 내리면 즉시 정지' },
      { pin: 'GND Bus Rail', role: '공통 접지 버스바', spec: 'Pi A · Pi B · Pi C · ESP32 · L293D 기준 전위(0V) 통일' },
    ],
    ioSpec: 'ESP32 로컬 입출력: 시각 경보(LED×3), 청각 경보(부저), 물리적 양수/2인 조작 인터록(SW_A/SW_B)',
    summary:
      '기계 바로 옆에 설치된 로컬 경보 및 조작 패널입니다. 통신 약속 5장에 따라 LED는 항상 단계를 표시하되, 부저는 기계가 실제로 회전 중이거나 회전 중 위험으로 잠긴 경우(!latchQuiet)에만 울립니다. 시작 스위치 A·B(B안)는 2인이 0.5초 안에 함께 올려야 기동되며, 도중 하나라도 내려가면 즉시 정지(ERR:switch_released)합니다.',
    codeSample: `// esp32_controller.ino — 단계별 출력 패턴
if (latched || level == 3) { r = (now / 100) % 2 == 0; bz = !latchQuiet; }
else if (level == 2)       { y = (now / 500) % 2 == 0; bz = y; }
else if (level == 1)       { y = true; bz = now - levelSince < 500; }
else                       { g = true; }
if (!latched && !motorOn) bz = false;`,
  },

  monitor: {
    id: 'monitor',
    category: 'hmi',
    name: 'HDMI 관제 모니터 (web/ & display/)',
    subtitle: '7인치 키오스크 & 실시간 관제 웹 대시보드',
    badge: 'CONTROL HMI',
    color: '#4f46e5',
    files: [
      'web/src/config.ts',
      'web/src/main.ts',
      'web/src/state.ts',
      'display/index.html',
      'deploy/stillsafe-web.service',
    ],
    classesAndFuncs: [
      'mqtt.connect("ws://<Pi C>:9001") [web/src/main.ts]',
      'parseState / parseHand / parseFall [web/src/state.ts]',
      'checkStale() (STALE_MS = 3000ms 중앙 응답 없음 오버레이)',
      'setupCam() (Pi A :8000 / Pi B :8001 MJPEG 자동 재연결)',
    ],
    pinout: [
      { pin: 'WS :9001', role: 'Mosquitto WebSocket', spec: 'stillsafe/central/state (retain), stillsafe/hand, stillsafe/fall' },
      { pin: 'HTTP :8000/:8001', role: 'Pi A / Pi B MJPEG 직접 수신', spec: '<img> 스트림, 3초 오류 시 자동 재시도(CAM_RETRY_MS)' },
      { pin: 'HDMI / DSI-1', role: 'Pi C 7인치 화면 출력', spec: '800×480 한 화면 모드(?view=screen) 자동 전환' },
    ],
    ioSpec: '보기 전용(Read-Only) 관제 UI — 브라우저가 종료되어도 central/main.py와 ESP32 안전 제어는 독립 동작',
    summary:
      'Pi C의 Mosquitto WebSocket(9001)에 접속해 중앙 판정 상태(stillsafe/central/state)와 현장 센서값(인원·손 구역·누운 시간·추론 ms)을 실시간 표시합니다. 중앙 메시지는 retain 발행되므로, 중앙 프로세스가 죽었을 때 옛 "안전" 화면에 속지 않도록 3초(STALE_MS) 타임아웃 시 전체 화면을 "중앙 응답 없음"으로 덮습니다.',
    codeSample: `// web/src/config.ts & main.ts
export const MQTT_URL = \`ws://\${pageHost}:9001\`;
client.subscribe(["stillsafe/central/state", "stillsafe/hand", "stillsafe/fall"]);
// STALE_MS = 3000ms 초과 시 retain 잔상 차단 오버레이 표시`,
  },

  speaker: {
    id: 'speaker',
    category: 'hmi',
    name: 'USB 관제 스피커 (Pi C 음성 안내)',
    subtitle: 'Pi C USB Audio · 단계별 한국어 경보 안내',
    badge: 'AUDIO ALERT',
    color: '#7c3aed',
    files: ['central/main.py'],
    classesAndFuncs: ['단계 전이 이벤트 (level 1/2/3) 연동 음성 경보 출력'],
    pinout: [
      { pin: 'USB-A (Pi C)', role: 'USB 오디오 출력', spec: 'ESP32 부저(단순 비프)를 보완하는 원인별 한국어 음성 안내' },
    ],
    ioSpec: '입력: Pi C 중앙 판정 단계/원인(reason) → 출력: 현장 작업자용 음성 경보',
    summary:
      'ESP32의 물리적 능동 부저(GPIO18)가 즉각적인 경고음을 담당한다면, Pi C의 USB 스피커는 왜 경보가 울렸는지("2인 1조 부족", "손 경고 구역", "쓰러짐 비상 정지", "장치 통신 이상")를 작업자에게 음성으로 안내합니다.',
    codeSample: `# central/rules.py 원인(reason)별 안내 매핑
# two_people  -> "2인 1조 인원이 부족합니다"
# hand_middle -> "손이 경고 구역에 접근했습니다"
# hand_inner  -> "손 위험 구역! 기계를 정지합니다"
# fall        -> "쓰러짐 감지! 즉시 비상 정지합니다"
# device_error-> "장치 연결 이상으로 기계를 정지합니다"`,
  },

  gnd_rail: {
    id: 'gnd_rail',
    category: 'power',
    name: '공통 접지 버스바 (Common GND Rail)',
    subtitle: 'Pi A · Pi B · Pi C · ESP32 · L293D 기준 전위 통일',
    badge: 'COMMON REFERENCE 0V',
    color: '#6b7684',
    files: ['firmware/esp32_controller/esp32_controller.ino', 'firmware/esp32_controller/README.md'],
    classesAndFuncs: ['3.3V TTL GPIO 기준 전위(0V) 및 INPUT_PULLDOWN / INPUT_PULLUP 귀환 경로'],
    pinout: [
      { pin: 'Pi A / B / C GND', role: '3.3V 로직 기준 0V', spec: 'GPIO 백업 직통선 전압 비교를 위해 필수 결합' },
      { pin: 'ESP32 GND', role: 'MCU & 스위치/LED 귀환', spec: 'SW_A/SW_B 풀업 접지 및 BACKUP 풀다운 기준' },
      { pin: 'L293D GND', role: '모터 드라이버 공통 접지', spec: 'PWM/IN1/IN2 로직과 모터 전원 접지 결합' },
    ],
    ioSpec: '전체 4개 보드와 액추에이터 간 전기적 기준 전위(0V) 공유 레일',
    summary:
      'Pi A·Pi B의 3.3V GPIO 백업 직통선을 Pi C와 ESP32가 정확히 HIGH(3.3V) / LOW(0V)로 판독하려면 모든 보드의 GND가 하나의 공통 레일로 묶여 있어야 합니다. 접지가 분리되면 플로팅(Floating) 전위로 인해 오감지나 백업 차단 실패가 발생할 수 있습니다.',
    codeSample: `// 모든 3.3V GPIO 백업선은 Common GND 기준
// Pi A GPIO27 (3.3V/0V) -----> ESP32 GPIO25 (INPUT_PULLDOWN)
// Pi B GPIO17 (3.3V/0V) -----> ESP32 GPIO26 (INPUT_PULLDOWN)
// Pi A/B/C GND === ESP32 GND === L293D GND === SW_A/B GND`,
  },
};

// ============================================================================
// View 1: 실제 통신선 & 배선 (클릭 시 우측 인스펙터에서 프로토콜·코드·이중안전 해설 표시)
// ============================================================================
export const COMM_WIRES = [
  {
    id: 'wire_pia_backup',
    label: 'Pi A GPIO27 → ESP32 GPIO25 & Pi C GPIO27 (손 위험 백업)',
    shortLabel: 'GPIO27→25 (손 위험 백업)',
    protocol: 'GPIO 3.3V Fail-Safe Direct',
    category: 'gpio',
    fromNode: 'Pi A (hand/)',
    fromPin: 'GPIO 27 (Pin 13)',
    toNode: 'ESP32 (esp32_controller.ino) & Pi C',
    toPin: 'ESP32 GPIO 25 (BACKUP_HAND) / Pi C GPIO 27',
    points: [
      [-6.2, 0.52, -3.4],
      [-5.0, 0.72, -1.8],
      [-0.8, 0.75, -0.4],
      [2.6, 0.56, 2.55],
    ],
    branchPoints: [
      [-0.8, 0.75, -0.4],
      [-0.4, 0.65, -2.5],
      [0.3, 0.52, -3.35],
    ],
    codeLang: 'cpp',
    codeBlock: `// [ESP32] firmware/esp32_controller/esp32_controller.ino
const int BACKUP_HAND = 25; // <- Pi A GPIO27 (내부 풀다운, LOW = 위험)
pinMode(BACKUP_HAND, INPUT_PULLDOWN);

void readBackup() {
  backupHand = digitalRead(BACKUP_HAND) == LOW;
  if (backupHand) {
    Serial.println("BACKUP:HAND:1");
    stopAndLatch("backup_hand"); // 300ms 전기 브레이크 + 정지 잠금
  }
}
// 전압 규약: HIGH = 3.3V (안전) | LOW = 0V 또는 단선/전원꺼짐 (위험!)`,
    dualSafetyNote:
      'Wi-Fi 공유기 다운, Mosquitto 브로커 장애, 또는 Pi C가 멈추더라도 Pi A가 손 위험 구역(inner)을 확정하면 GPIO27을 0V(LOW)로 내려 ESP32 GPIO25를 하드웨어 직통으로 차단합니다. ESP32는 INPUT_PULLDOWN을 사용하므로 배선이 물리적으로 뽑히거나 Pi A 전원이 꺼져도 자동으로 LOW(위험)로 인식하는 Fail-Safe 설계입니다.',
    getDynamicState: (sc) => ({
      active: true,
      danger: !sc.gpio.handDangerHigh,
      fault: sc.gpioMismatch,
      color: !sc.gpio.handDangerHigh ? PROTOCOL_COLORS.GPIO_DANGER : PROTOCOL_COLORS.GPIO_SAFE,
      statusText: !sc.gpio.handDangerHigh ? 'LOW (0V · 위험/차단!)' : 'HIGH (3.3V · 안전)',
      packetSpeed: !sc.gpio.handDangerHigh ? 2.4 : 0.75,
    }),
  },
  {
    id: 'wire_pia_warn',
    label: 'Pi A GPIO17 → Pi C GPIO17 (손 경고 구역 GPIO)',
    shortLabel: 'GPIO17→17 (손 경고)',
    protocol: 'GPIO 3.3V Logic',
    category: 'gpio',
    fromNode: 'Pi A (hand/)',
    fromPin: 'GPIO 17 (Pin 11)',
    toNode: 'Pi C (central/)',
    toPin: 'GPIO 17 (Pin 11)',
    points: [
      [-5.9, 0.52, -3.6],
      [-3.5, 0.88, -4.1],
      [-1.0, 0.88, -4.1],
      [0.0, 0.52, -3.55],
    ],
    codeLang: 'python',
    codeBlock: `# Pi A 경고 구역(middle) -> Pi C GPIO17 (Active-Low Fail-Safe)
# HIGH (3.3V) : 손 경고 구역 밖 (안전)
# LOW  (0V)   : 손 경고 구역 진입 (Level 2 hand_middle)
# Pi C central/rules.py:
if hand["signal"]["middle"]:
    return 2, "hand_middle"`,
    dualSafetyNote:
      '손이 위험 구역(inner) 바로 바깥의 경고 구역(middle)에 진입하면 Pi A가 MQTT(signal.middle=true)와 함께 GPIO17을 LOW로 전환해 Pi C에 2단계 경고를 알립니다. MQTT와 GPIO 값이 어긋나면 gpio_mismatch 이상으로 판정할 수 있습니다.',
    getDynamicState: (sc) => ({
      active: true,
      danger: !sc.gpio.handWarnHigh,
      fault: false,
      color: !sc.gpio.handWarnHigh ? PROTOCOL_COLORS.GPIO_WARN : PROTOCOL_COLORS.GPIO_SAFE,
      statusText: !sc.gpio.handWarnHigh ? 'LOW (0V · 2단계 경고)' : 'HIGH (3.3V · 안전)',
      packetSpeed: !sc.gpio.handWarnHigh ? 1.8 : 0.65,
    }),
  },
  {
    id: 'wire_pib_backup',
    label: 'Pi B GPIO17 → ESP32 GPIO26 & Pi C GPIO22 (쓰러짐 백업 직통선)',
    shortLabel: 'GPIO17→26 (쓰러짐 백업)',
    protocol: 'GPIO 3.3V Fail-Safe Direct',
    category: 'gpio',
    fromNode: 'Pi B (fall/deploy/main.py)',
    fromPin: 'GPIO 17 (GPIO_FALL_PIN)',
    toNode: 'ESP32 (esp32_controller.ino) & Pi C',
    toPin: 'ESP32 GPIO 26 (BACKUP_FALL) / Pi C GPIO 22',
    points: [
      [-6.2, 0.52, 2.7],
      [-3.2, 0.68, 2.75],
      [0.2, 0.72, 2.75],
      [2.6, 0.56, 2.85],
    ],
    branchPoints: [
      [-1.0, 0.70, 2.75],
      [-0.4, 0.68, 0.0],
      [0.45, 0.52, -2.9],
    ],
    codeLang: 'python',
    codeBlock: `# [Pi B] fall/configs/config.py & fall/deploy/main.py
GPIO_FALL_PIN = 17  # Pi B GPIO17 -> Pi C GPIO22 & ESP32 GPIO26
self.gpio.set_safe(not res["fall_confirmed"])  # 안전=HIGH(3.3V), 5초 확정=LOW(0V)

# [ESP32] firmware/esp32_controller/esp32_controller.ino
const int BACKUP_FALL = 26; // INPUT_PULLDOWN, LOW = 위험
backupFall = digitalRead(BACKUP_FALL) == LOW;
if (backupFall) stopAndLatch("backup_fall");`,
    dualSafetyNote:
      'Pi B는 부팅 직후 GPIO17을 LOW(위험)로 유지하다가 첫 추론 프레임이 정상 처리된 순간에만 HIGH(3.3V)로 올립니다. 작업자가 5.0초 이상 쓰러져 있거나, 추론 스레드 예외 발생 시 즉시 LOW(0V)로 떨어져 Wi-Fi/Pi C를 거치지 않고도 ESP32 GPIO26이 모터를 강제 브레이크·잠금합니다.',
    getDynamicState: (sc) => ({
      active: true,
      danger: !sc.gpio.fallDangerHigh,
      fault: sc.gpioMismatch,
      color: !sc.gpio.fallDangerHigh ? PROTOCOL_COLORS.GPIO_DANGER : PROTOCOL_COLORS.GPIO_SAFE,
      statusText: !sc.gpio.fallDangerHigh ? 'LOW (0V · 쓰러짐/단선 차단!)' : 'HIGH (3.3V · 안전)',
      packetSpeed: !sc.gpio.fallDangerHigh ? 2.6 : 0.75,
    }),
  },
  {
    id: 'wire_pia_mqtt',
    label: 'Pi A → Pi C Mosquitto (MQTT stillsafe/hand)',
    shortLabel: 'MQTT stillsafe/hand',
    protocol: 'MQTT TCP :1883 (QoS 0 + LWT)',
    category: 'mqtt',
    fromNode: 'Pi A (hand/)',
    fromPin: 'Wi-Fi / LAN Client',
    toNode: 'Pi C (central/main.py)',
    toPin: 'Mosquitto Broker :1883',
    points: [
      [-5.6, 0.72, -3.9],
      [-3.0, 2.25, -4.4],
      [-0.6, 2.25, -4.2],
      [0.4, 0.72, -3.7],
    ],
    codeLang: 'json',
    codeBlock: `// Topic: stillsafe/hand (QoS 0) | LWT: stillsafe/status/hand ("online"/"offline")
// 검증: common/messages.py -> SCHEMA["stillsafe/hand"]
{
  "v": 1,
  "seq": 1492,
  "ts": 1764134408.50,
  "zone": "middle",
  "signal": { "inner": false, "middle": true },
  "infer_ms": 44
}`,
    dualSafetyNote:
      'MQTT는 손 구역(inner/middle/visible/none), 추론 지연(infer_ms) 등 풍부한 메타데이터를 전달합니다. 3초(TIMEOUT_SEC=3) 이상 미수신되거나 LWT offline이 수신되면 central/main.py가 즉시 3단계 device_error를 발령하며, 네트워크 단절 중에도 GPIO27 백업선이 ESP32를 직접 보호합니다.',
    getDynamicState: (sc) => ({
      active: sc.mqttAlive.hand,
      danger: sc.handMsg.signal.inner,
      fault: !sc.mqttAlive.hand,
      color: !sc.mqttAlive.hand
        ? PROTOCOL_COLORS.FAULT
        : sc.handMsg.signal.middle
          ? PROTOCOL_COLORS.GPIO_WARN
          : PROTOCOL_COLORS.MQTT,
      statusText: !sc.mqttAlive.hand
        ? 'TIMEOUT (>3s) / LWT offline'
        : `OK · zone=${sc.handMsg.zone} (middle=${sc.handMsg.signal.middle})`,
      packetSpeed: !sc.mqttAlive.hand ? 0 : 1.35,
    }),
  },
  {
    id: 'wire_pib_mqtt',
    label: 'Pi B → Pi C Mosquitto (MQTT stillsafe/fall)',
    shortLabel: 'MQTT stillsafe/fall',
    protocol: 'MQTT TCP :1883 (10 FPS + LWT)',
    category: 'mqtt',
    fromNode: 'Pi B (fall/deploy/mqtt_client.py)',
    fromPin: 'FallMqttClient (192.168.10.10:1883)',
    toNode: 'Pi C (central/main.py)',
    toPin: 'Mosquitto Broker :1883',
    points: [
      [-5.6, 0.72, 2.2],
      [-3.6, 2.35, 0.4],
      [-1.4, 2.35, -1.6],
      [0.3, 0.72, -2.9],
    ],
    codeLang: 'json',
    codeBlock: `// Topic: stillsafe/fall (10 FPS, QoS 0)
// LWT:   stillsafe/status/fall ("online"/"offline", QoS 1, retain=True)
{
  "v": 1,
  "seq": 2982,
  "ts": 1764134416.81,
  "people": 2,
  "lying": true,
  "lying_sec": 5.4,
  "signal": { "fall": true },
  "conf": 0.95,
  "infer_ms": 94
}`,
    dualSafetyNote:
      'Pi B는 2인 1조 인원 수(people), 누운 시간(lying_sec), 쓰러짐 확정(signal.fall)을 10 FPS로 발행합니다. 비정상 종료 시 Mosquitto 브로커가 Last Will("offline")을 즉시 Pi C에 전달해 3초를 기다리지 않고도 device_error를 발동합니다.',
    getDynamicState: (sc) => ({
      active: sc.mqttAlive.fall,
      danger: sc.fallMsg.signal.fall,
      fault: !sc.mqttAlive.fall,
      color: !sc.mqttAlive.fall
        ? PROTOCOL_COLORS.FAULT
        : sc.fallMsg.signal.fall
          ? PROTOCOL_COLORS.GPIO_DANGER
          : sc.fallMsg.people < 2
            ? PROTOCOL_COLORS.GPIO_WARN
            : PROTOCOL_COLORS.MQTT,
      statusText: !sc.mqttAlive.fall
        ? 'TIMEOUT (>3s) / gpio_mismatch!'
        : `10 FPS · people=${sc.fallMsg.people}, lying=${sc.fallMsg.lying_sec}s`,
      packetSpeed: !sc.mqttAlive.fall ? 0 : 1.5,
    }),
  },
  {
    id: 'wire_pic_esp32_serial',
    label: 'Pi C ↔ ESP32 (USB Serial 115200 bps)',
    shortLabel: 'USB Serial 115200 (PING/LEVEL)',
    protocol: 'USB Serial UART (115200 bps)',
    category: 'serial',
    fromNode: 'Pi C (central/esp32.py)',
    fromPin: '/dev/ttyUSB0 (or socket://127.0.0.1:7000)',
    toNode: 'ESP32 (esp32_controller.ino)',
    toPin: 'Micro-USB UART0 (115200)',
    points: [
      [1.2, 0.56, -2.5],
      [2.0, 0.85, -0.4],
      [2.6, 0.85, 1.0],
      [2.9, 0.56, 2.25],
    ],
    codeLang: 'text',
    codeBlock: `# [central/esp32.py <-> firmware/esp32_controller/esp32_controller.ino]
# Pi C -> ESP32 (한 줄 명령, \\n 종료):
PING        # 0.2초마다 전송 (0.5초 미수신 시 ESP32 워치독 정지+잠금)
LEVEL:0~3   # 단계 변경 시 전송 (LEVEL:3 -> stopAndLatch("danger"))
UNLOCK      # 백업선 안전 + LEVEL!=3 + 워치독 정상일 때만 잠금 해제
START       # 잠금 해제 + 스위치 A·B 올림 시 모터 기동

# ESP32 -> Pi C (별도 읽기 스레드):
PONG | MOTOR:0/1 | LATCH:0/1 | SWITCH:START | BACKUP:HAND:0/1 | BACKUP:FALL:0/1 | ERR:<이유>`,
    dualSafetyNote:
      'Pi C는 0.2초(PING_SEC)마다 PING을 보내고 ESP32는 0.5초(WATCHDOG_MS) 워치독을 감시합니다. USB 케이블이 빠지거나 Pi C 프로세스가 뻗으면 ESP32가 0.5초 안에 ERR:heartbeat_lost와 함께 스스로 모터를 정지·잠금하며, Pi C는 2초마다(REOPEN_SEC) 포트를 재오픈합니다.',
    getDynamicState: (sc) => ({
      active: sc.watchdogAlive,
      danger: sc.level === 3,
      fault: !sc.watchdogAlive,
      color: !sc.watchdogAlive
        ? PROTOCOL_COLORS.FAULT
        : sc.level === 3
          ? PROTOCOL_COLORS.GPIO_DANGER
          : PROTOCOL_COLORS.SERIAL,
      statusText: !sc.watchdogAlive
        ? 'PING 끊김 (>500ms) → ERR:heartbeat_lost'
        : `${sc.esp32Serial.tx} ↔ ${sc.esp32Serial.rx}`,
      packetSpeed: !sc.watchdogAlive ? 0 : 1.7,
    }),
  },
  {
    id: 'wire_pic_monitor_ws',
    label: 'Pi C Mosquitto → 관제 모니터 (WebSocket :9001 & HDMI)',
    shortLabel: 'WS :9001 (central/state)',
    protocol: 'MQTT over WebSocket (:9001) + HDMI',
    category: 'ws',
    fromNode: 'Pi C (central/main.py + Mosquitto)',
    fromPin: 'WS :9001 / HDMI DSI-1',
    toNode: '관제 모니터 (web/src/main.ts & display/index.html)',
    toPin: 'mqtt.js WebSocket Client',
    points: [
      [1.7, 0.7, -3.5],
      [3.6, 1.35, -3.7],
      [5.5, 1.5, -3.5],
    ],
    codeLang: 'json',
    codeBlock: `// Topic: stillsafe/central/state (retain=True, 변경 즉시 또는 1초마다)
// 구독: web/src/main.ts (ws://<Pi C>:9001) & display/index.html
{
  "v": 1,
  "ts": 1764134408.52,
  "level": 2,
  "reason": "hand_middle",
  "motor": true,
  "latched": false,
  "devices": { "hand": true, "fall": true, "esp32": true }
}`,
    dualSafetyNote:
      '관제 웹·디스플레이는 완전 보기 전용으로 분리되어 브라우저가 멈추거나 꺼져도 안전 제어에 영향을 주지 않습니다. 또한 retain 메시지의 착시를 막기 위해 3초(STALE_MS) 이상 새 패킷이 없으면 "중앙 응답 없음"으로 화면을 덮습니다.',
    getDynamicState: (sc) => ({
      active: true,
      danger: sc.level === 3,
      fault: false,
      color: sc.level === 3 ? PROTOCOL_COLORS.GPIO_DANGER : PROTOCOL_COLORS.WS,
      statusText: `retain 1s · level=${sc.level} (${sc.reason})`,
      packetSpeed: 1.3,
    }),
  },
  {
    id: 'wire_mjpeg_streams',
    label: 'Pi A (:8000) & Pi B (:8000/:8001) → 관제 웹 (MJPEG 직접 스트림)',
    shortLabel: 'MJPEG :8000 / :8001',
    protocol: 'HTTP MJPEG (640×480, 10 FPS)',
    category: 'mjpeg',
    fromNode: 'Pi A & Pi B (common/mjpeg.py)',
    fromPin: 'HTTP :8000 (Raw) / :8001 (HUD)',
    toNode: '관제 웹 브라우저 (web/src/main.ts)',
    toPin: '<img src="http://<Pi>:8000/stream.mjpg">',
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
    codeLang: 'python',
    codeBlock: `# common/mjpeg.py — Pi A·Pi B 공용 온디맨드 MJPEG 서버
PORT = 8000; FPS = 10; SIZE = (640, 480); QUALITY = 70
# Content-Type: multipart/x-mixed-replace; boundary=FRAME
# viewers > 0 일 때만 cv2.imencode(".jpg") 수행 -> 미시청 시 추론 부하 0%

# fall/deploy/main.py (Pi B):
start_mjpeg_server(lambda: self.latest_frame, port=8000) # 원본 영상
start_mjpeg_server(lambda: self.view_frame,   port=8001) # 스켈레톤+배너 HUD`,
    dualSafetyNote:
      '영상 스트리밍은 관제 화면 표시 전용이며 안전 판정에 사용하지 않습니다. 시청자가 없으면 JPEG 인코딩을 생략하고, 영상 예외가 발생해도 try/except로 삼켜 AI 추론 스레드가 절대 중단되지 않습니다.',
    getDynamicState: (sc) => ({
      active: sc.mqttAlive.fall,
      danger: false,
      fault: !sc.mqttAlive.fall,
      color: !sc.mqttAlive.fall ? PROTOCOL_COLORS.FAULT : PROTOCOL_COLORS.MJPEG,
      statusText: !sc.mqttAlive.fall ? 'Wi-Fi 단절 · 3초 간격 재연결 시도' : '640×480 @ 10 FPS (QUALITY=70)',
      packetSpeed: !sc.mqttAlive.fall ? 0 : 1.1,
    }),
  },
  {
    id: 'wire_esp32_l293d',
    label: 'ESP32 GPIO 23/22/21 → L293D 드라이버 → TT 모터 ×2',
    shortLabel: 'PWM 23 / IN1 22 / IN2 21',
    protocol: 'PWM (1 kHz 8-bit) + H-Bridge Logic',
    category: 'actuator',
    fromNode: 'ESP32 (esp32_controller.ino)',
    fromPin: 'GPIO 23 (EN), GPIO 22 (IN1), GPIO 21 (IN2)',
    toNode: 'L293D Motor Driver → TT Motors ×2',
    toPin: 'EN / IN1 / IN2 → OUT1 / OUT2',
    points: [
      [3.9, 0.48, 2.7],
      [5.1, 0.56, 2.7],
      [6.2, 0.48, 2.7],
    ],
    codeLang: 'cpp',
    codeBlock: `// firmware/esp32_controller/esp32_controller.ino
const int MOTOR_EN = 23, MOTOR_IN1 = 22, MOTOR_IN2 = 21;
// 기동: IN1=HIGH, IN2=LOW, ledcWrite(23, 255)
// 비상 정지: IN1=HIGH, IN2=HIGH, ledcWrite(23, 255) -> 300ms Active Brake 후 OFF`,
    dualSafetyNote:
      '모터 구동 권한은 오직 ESP32만 가집니다. Pi C 명령(LEVEL:3), 워치독 타임아웃(0.5초), 백업 직통선 LOW(GPIO25/26), 스위치 해제 중 어느 하나라도 발생하면 ESP32가 즉각 전기적 브레이크로 모터를 정지합니다.',
    getDynamicState: (sc) => ({
      active: sc.motor,
      danger: sc.latched,
      fault: false,
      color: sc.motor ? PROTOCOL_COLORS.POWER_MOTOR : PROTOCOL_COLORS.GPIO_DANGER,
      statusText: sc.motor ? 'PWM=255 정회전 구동 중' : '300ms 브레이크 완료 · 정지 잠금(LATCH:1)',
      packetSpeed: sc.motor ? 2.0 : 0,
    }),
  },
  {
    id: 'wire_esp32_io',
    label: 'ESP32 GPIO 4/17/16/18/32/33 ↔ 현장 LED·부저·스위치 패널',
    shortLabel: 'LED(4/17/16) · BZ(18) · SW(32/33)',
    protocol: 'GPIO Digital Output + INPUT_PULLUP',
    category: 'actuator',
    fromNode: 'ESP32 (esp32_controller.ino)',
    fromPin: 'GPIO 4, 17, 16, 18, 32, 33',
    toNode: 'LED ×3 · 능동 부저 · 토글 스위치 A/B',
    toPin: 'LED_G/Y/R, BUZZER, SW_A/B',
    points: [
      [3.4, 0.45, 3.3],
      [3.4, 0.52, 4.5],
      [3.4, 0.45, 5.4],
    ],
    codeLang: 'cpp',
    codeBlock: `const int LED_G = 4, LED_Y = 17, LED_R = 16, BUZZER = 18;
const int SW_A = 32, SW_B = 33; // INPUT_PULLUP (LOW = 올림)
// DEBOUNCE_MS = 30, TOGETHER_MS = 500 (2인 동시 조작 확인)`,
    dualSafetyNote:
      '물리적 2인 동시 시작 스위치(SW_A, SW_B)와 로컬 LED/부저가 MCU에 직접 연결되어 네트워크 없이도 현장 작업자에게 즉각적인 시각·청각 피드백과 수동 정지 수단을 제공합니다.',
    getDynamicState: (sc) => ({
      active: true,
      danger: sc.level === 3,
      fault: false,
      color: LEVEL_META[sc.level].color,
      statusText: `LED=${sc.ledMode} · BUZZER=${sc.buzzerMode}`,
      packetSpeed: sc.level >= 2 ? 1.8 : 0.7,
    }),
  },
  {
    id: 'wire_pic_speaker',
    label: 'Pi C → USB 스피커 (음성 경보)',
    shortLabel: 'USB Audio (음성 경보)',
    protocol: 'USB Audio Output',
    category: 'hmi',
    fromNode: 'Pi C (central/main.py)',
    fromPin: 'USB-A Audio',
    toNode: 'USB 관제 스피커',
    toPin: 'Audio Driver',
    points: [
      [1.3, 0.48, -4.1],
      [2.6, 0.65, -4.9],
      [3.8, 0.55, -5.1],
    ],
    codeLang: 'text',
    codeBlock: `# Pi C 단계별 한국어 음성 경보 연동
Level 0 (safe)         -> 무음
Level 1 (two_people)   -> "주의: 2인 1조 인원이 부족합니다"
Level 2 (hand_middle)  -> "경고: 손이 경고 구역에 접근했습니다"
Level 3 (fall/inner/err)-> "위험! 비상 정지되었습니다"`,
    dualSafetyNote:
      'ESP32 능동 부저가 0.1초 내 즉각 비프음을 울리는 동안, Pi C USB 스피커는 구체적 사고 원인을 한국어 음성으로 안내해 현장 작업자의 대응 속도를 높입니다.',
    getDynamicState: (sc) => ({
      active: sc.level >= 1,
      danger: sc.level === 3,
      fault: false,
      color: sc.level >= 1 ? LEVEL_META[sc.level].color : PROTOCOL_COLORS.HDMI_AUDIO,
      statusText: sc.speakerAlert || '대기 중 (무음)',
      packetSpeed: sc.level >= 1 ? 1.5 : 0,
    }),
  },
];

// ============================================================================
// View 2: Pi B 내부 AI 파이프라인 X-Ray (fall/ 실코드 9단계)
// ============================================================================
export const AI_PIPELINE_STAGES = [
  {
    id: 'ai_cam',
    step: '01',
    name: 'Camera Capture',
    koName: 'Picamera2 입력',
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
    koName: '전처리 · 정규화',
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
    koName: 'Stage 1: 17관절 포즈',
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
    koName: '다중 추적 & 2인 1조',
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
    koName: '38차원 기하·속도 피처',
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
    koName: '2초 슬라이딩 윈도우',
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
    koName: 'Stage 2: 시계열 분류',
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
    koName: '3-State FSM & 5초 확정',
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
    name: 'GPIO17 / MQTT / MJPEG',
    koName: '3중 출력 동기화',
    file: 'fall/deploy/main.py & mqtt_client.py',
    func: 'FallGpioOutput + FallMqttClient + start_mjpeg_server',
    tensorIn: 'res (people, lying_sec, fall_confirmed)',
    tensorOut: 'GPIO17 · MQTT :1883 · MJPEG :8000/:8001',
    latencyMs: 'Total ~93.84 ms',
    color: '#ec4899',
    position: [-7.6, 1.1, 2.2],
    summary:
      '추론 결과를 3갈래로 즉시 동기 송출합니다: ① GPIO17 하드웨어 인터록(안전 HIGH / 5초 확정 LOW → Pi C GPIO22 & ESP32 GPIO26), ② MQTT stillsafe/fall(10 FPS) + LWT stillsafe/status/fall, ③ MJPEG :8000(원본) & :8001(스켈레톤 HUD).',
    codeSample: `# fall/deploy/main.py — 최종 3중 출력
self.gpio.set_safe(not res["fall_confirmed"])     # 1) 하드웨어 직통선
self.mqtt.publish_frame(...)                      # 2) MQTT stillsafe/fall
self.view_frame = draw_control_hud(...)           # 3) MJPEG :8001 HUD`,
  },
];

// ============================================================================
// View 3: 전체 코드베이스 모듈 의존성 3D 네트워크 (실제 파일 & 의존성)
// ============================================================================
export const CODEBASE_CLUSTERS = [
  { id: 'common', label: 'common/ (공용 규약)', color: '#2dd4bf', center: [0, 3.2, 0], size: [4.6, 0.18, 2.2] },
  { id: 'hand', label: 'hand/ (Pi A)', color: '#38bdf8', center: [-6.5, 1.6, -3.5], size: [2.8, 0.18, 2.0] },
  { id: 'fall', label: 'fall/ (Pi B 낙상 AI)', color: '#34d399', center: [-5.8, 0.0, 2.4], size: [6.4, 0.18, 5.2] },
  { id: 'central', label: 'central/ (Pi C 중앙 관제)', color: '#a855f7', center: [0.8, 0.0, -2.5], size: [4.8, 0.18, 3.4] },
  { id: 'firmware', label: 'firmware/ (ESP32 MCU)', color: '#f59e0b', center: [6.2, 0.0, 2.6], size: [4.0, 0.18, 2.8] },
  { id: 'web', label: 'web/ & display/ (관제 UI)', color: '#818cf8', center: [6.4, 1.8, -3.2], size: [4.6, 0.18, 3.4] },
  { id: 'tools', label: 'tools/ (로컬 시뮬레이터)', color: '#94a3b8', center: [1.0, -2.4, 3.0], size: [4.2, 0.18, 2.2] },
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
    id: 'mod_hand', cluster: 'hand', label: 'hand/ (Pi A 노드)', short: 'hand/README.md',
    pos: [-6.5, 2.1, -3.5], color: '#38bdf8',
    exports: ['MQTT stillsafe/hand', 'LWT stillsafe/status/hand', 'GPIO27(위험) / GPIO17(경고)', 'MJPEG :8000'],
    summary: '작업대 상단 AI 카메라로 손의 4단계 구역(inner/middle/visible/none)을 탐지해 Pi C와 ESP32로 송출하는 Pi A 모듈.',
  },
  // fall/
  {
    id: 'mod_fall_config', cluster: 'fall', label: 'fall/configs/config.py', short: 'config.py',
    pos: [-5.8, 0.55, 0.7], color: '#34d399',
    exports: ['IMG_SIZE=320', 'WINDOW_SIZE=20', 'NUM_FEATURES=38', 'GPIO_FALL_PIN=17', 'FALL_CONFIRM_SEC=5.0'],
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
    exports: ['FallDetectionSystem', 'FallGpioOutput(17)', 'Dual MJPEG :8000/:8001'],
    summary: 'Pi B 메인 엔트리포인트. 4개 스레드(카메라·추론·MQTT·MJPEG)와 GPIO17 Fail-Safe 출력을 총괄.',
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
    id: 'mod_central_main', cluster: 'central', label: 'central/main.py', short: 'central/main.py',
    pos: [0.8, 0.55, -2.4], color: '#a855f7',
    exports: ['0.1s Main Loop', 'TIMEOUT_SEC=3', 'HOLD_SEC=2', 'PING_SEC=0.2', 'stillsafe/central/state'],
    summary: 'Pi C 중앙 관제 메인 루프. MQTT 수신·검증·타임아웃 감지·단계 유지·ESP32 시리얼 제어·관제 상태 retain 발행.',
  },
  {
    id: 'mod_central_rules', cluster: 'central', label: 'central/rules.py', short: 'central/rules.py',
    pos: [-0.8, 0.55, -3.4], color: '#c084fc',
    exports: ['decide_level(hand, fall, all_ok, short_sec)', 'TWO_PERSON_SEC=3', '18 Unit Test Cases'],
    summary: '우선순위 기반 위험 단계(0~3) 순수 판정 함수. device_error > hand_inner > fall > hand_middle > two_people > safe.',
  },
  {
    id: 'mod_central_esp32', cluster: 'central', label: 'central/esp32.py', short: 'central/esp32.py',
    pos: [2.2, 0.55, -1.6], color: '#c084fc',
    exports: ['Esp32(port, BAUD=115200)', 'send()', '_read_loop()', 'motor / latched / last_pong'],
    summary: 'pyserial 기반 ESP32 비동기 양방향 시리얼 래퍼. 포트 단절 시 예외를 삼키고 2초마다 자동 재연결.',
  },
  // firmware/
  {
    id: 'mod_esp32_ino', cluster: 'firmware', label: 'firmware/esp32_controller/esp32_controller.ino', short: 'esp32_controller.ino',
    pos: [6.0, 0.55, 2.2], color: '#f59e0b',
    exports: ['WATCHDOG_MS=500', 'BACKUP_HAND=25', 'BACKUP_FALL=26', 'L293D PWM/Brake', 'LED/Buzzer/Switch'],
    summary: 'ESP32 Arduino C++ 펌웨어. 워치독·백업 직통선·브레이크·정지 잠금(LATCH)·2인 스위치 인터록을 실시간 실행.',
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
    exports: ['mqtt.connect(WS :9001)', 'renderState/Hand/Fall', 'checkStale(3s)', 'setupCam(MJPEG)'],
    summary: 'TypeScript+Vite 반응형 관제 웹 대시보드. MQTT WebSocket 상태 + Pi A/B MJPEG 실시간 영상 + 전체화면 확대.',
  },
  {
    id: 'mod_web_config', cluster: 'web', label: 'web/src/config.ts & state.ts', short: 'config.ts / state.ts',
    pos: [7.5, 2.35, -2.3], color: '#6366f1',
    exports: ['MQTT_URL', 'CAMS', 'parseState/Hand/Fall', 'LEVEL_NAME / REASON_TEXT'],
    summary: 'URL 파라미터/?env 기반 브로커·카메라 주소 결정 및 수신 JSON 타입 가드 파서.',
  },
  {
    id: 'mod_display', cluster: 'web', label: 'display/index.html', short: 'display/index.html',
    pos: [6.5, 2.35, -4.1], color: '#818cf8',
    exports: ['단일 파일 키오스크', 'mqtt.min.js 오프라인 내장', 'WS :9001 구독'],
    summary: 'Pi C 7인치 DSI 화면용 무의존성 단일 HTML 키오스크 화면. 인터넷 없이도 로컬 mqtt.min.js로 동작.',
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
  { id: 'e17', from: 'mod_hand', to: 'mod_esp32_ino', kind: 'gpio', label: 'GPIO27 → GPIO25 (BACKUP_HAND)', color: '#fb7185' },
  { id: 'e18', from: 'mod_fall_main', to: 'mod_esp32_ino', kind: 'gpio', label: 'GPIO17 → GPIO26 (BACKUP_FALL)', color: '#fb7185' },
  { id: 'e19', from: 'mod_central_main', to: 'mod_web_main', kind: 'ws', label: 'WS :9001 stillsafe/central/state', color: '#a855f7' },
  { id: 'e20', from: 'mod_central_main', to: 'mod_display', kind: 'ws', label: 'WS :9001 stillsafe/central/state', color: '#a855f7' },
  { id: 'e21', from: 'mod_mjpeg', to: 'mod_web_main', kind: 'mjpeg', label: 'HTTP MJPEG :8000 / :8001', color: '#2dd4bf' },
  { id: 'e22', from: 'mod_central_esp32', to: 'mod_fake_esp32', kind: 'sim', label: 'socket://127.0.0.1:7000 (시험용)', color: '#94a3b8' },
  { id: 'e23', from: 'mod_fake_cam', to: 'mod_web_main', kind: 'sim', label: 'MJPEG :8000 가짜 카메라 (시험용)', color: '#94a3b8' },
  { id: 'e24', from: 'mod_test_pi', to: 'mod_esp32_ino', kind: 'serial', label: 'USB Serial 수동 검증', color: '#fbbf24' },
];
