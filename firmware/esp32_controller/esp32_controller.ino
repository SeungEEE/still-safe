// ===================================================
//  Still Safe ESP32 펌웨어 (정리본)
//  Pi C 와 USB 시리얼(115200)로 "한 줄에 명령 하나"를 주고받는다.
//
//  Pi C -> ESP32 : PING, LEVEL:0~3, UNLOCK, START
//  ESP32 -> Pi C : PONG, MOTOR:0/1, LATCH:0/1, ERR:<이유>
//
//  ESP32 가 스스로 멈추는 경우 (Pi C 명령 없이도)
//    - PING 이 0.5초 넘게 안 옴          -> 정지 + 잠금
//    - 전원을 켰을 때                     -> 잠금 상태로 시작
// ===================================================

// ---- 핀 (실제 배선 기준) ----
const int MOTOR_EN    = 23;   // L293D EN (PWM) - 모터 속도
const int MOTOR_IN1   = 22;   // L293D IN1 - 모터 방향
const int MOTOR_IN2   = 21;   // L293D IN2 - 모터 브레이크
const int LED_G       = 4;    // RGB LED 초록
const int LED_B       = 17;   // RGB LED 파랑
const int LED_R       = 16;   // RGB LED 빨강
const int BUZZER      = 18;   // 부저 (능동 부저: HIGH = 소리)

// ---- 설정 ----
const int START_SPEED = 255;              // 출발 속도 100% pwm - 0 ~ 255
const int SPEED = 255;                    // pwm 60%
const unsigned long START_TIME = 300;     // pwm 100% - 0.3s
const unsigned long WATCHDOG_MS = 500;    // PING 0.5s 없으면 정지
const unsigned long REPORT_MS   = 500;    // motor,latch 0.5 s 상태보고
const unsigned long BRAKE_MS    = 300;    // 브레이크 0.3s
const unsigned int  MAX_LINE    = 32;     // 한 줄 최대 32자
const bool COMMON_ANODE = false;          // 긴 다리를 3.3V에 꽂았는가? (RGB LED 공통극)
const int YELLOW_G = 55;

// ---- 상태 ----
int level = 0;                    // Pi C 가 보낸 단계
unsigned long levelSince = 0;     // 단계가 바뀐 시각 
bool latched = true;              // 정지 잠금 (전원 켜면 잠금)
bool latchQuiet = true;           // 부저 없이 조용히 잠긴 상태 (전원 켤 때, 모터가 서 있을 때 잠김)
bool motorOn = false;             // 모터가 돌고 있는 상태
unsigned long motorStartedAt = 0;    //모터 시작 시각
bool braking = false;                // 브레이크 중 
unsigned long brakeStart = 0;        // 브레이크 시작 시각
unsigned long lastPing = 0;          // 마지막 PING 받은 시각
unsigned long lastReport = 0;        // 마지막 MOTOR,LATCH 보고 시각

// 줄 읽기
String buf = "";
bool skipping = false;            // 너무 긴 줄은 줄 끝까지 버림


// ---------- 모터 ----------
void motorStart() {
  braking = false;
  digitalWrite(MOTOR_IN1, HIGH);  //방향 = 정방향
  digitalWrite(MOTOR_IN2, LOW);
  if (!motorOn) {                 //안돌고있다면
    motorStartedAt = millis();  
    motorOn = true;
    ledcWrite(MOTOR_EN, START_SPEED);
    Serial.println("MOTOR:1");
  }
}

// 기동 0.3초가 지나면 PWM을 60%로 유지
void updateMotorSpeed() {
  if (motorOn && millis() - motorStartedAt >= START_TIME) {
    ledcWrite(MOTOR_EN, SPEED);
  }
}

void motorStop() {            //IN1, IN2 둘 다 HIGH ->L293D 브레이크
  // 양쪽 HIGH = 브레이크. delay 없이 BRAKE_MS 뒤 loop 에서 전원을 끈다
  digitalWrite(MOTOR_IN1, HIGH);
  digitalWrite(MOTOR_IN2, HIGH);
  ledcWrite(MOTOR_EN, 255);
  braking = true;
  brakeStart = millis();      //브레이크 시작 시각 기록
  if (motorOn) {       //돌고있었으면 motor = false, MOTOR:0
    motorOn = false;
    Serial.println("MOTOR:0");
  }
}

void updateBrake() {  //브레이크 중이고 0.3초 지나면 모터 전원 끔
  if (braking && millis() - brakeStart >= BRAKE_MS) {
    ledcWrite(MOTOR_EN, 0);
    digitalWrite(MOTOR_IN1, LOW);
    digitalWrite(MOTOR_IN2, LOW);
    braking = false;
  }
}

// 정지 + 잠금. 이미 잠겨 있고 모터도 서 있으면 아무것도 안 한다 (ERR 반복 방지)
void stopAndLatch(const char* reason) {
  if (latched && !motorOn) return; //잠겨있고 모터 정지 된 상태
  bool wasRunning = motorOn;
  motorStop(); 
  if (!latched) {   //안잠겨있으면 잠금
    latched = true;
    // 모터가 서 있을 때 잠긴 것은 부저 없이 잠그기만 한다
    latchQuiet = !wasRunning;
    Serial.println("LATCH:1");
  }
  Serial.print("ERR:");
  Serial.println(reason);
}


// ---------- 명령 처리 ----------
void setLevel(int n) {
  if (n != level) {
    level = n;
    levelSince = millis();
  }
  if (level == 3) stopAndLatch("danger");
}

void unlock() {
  if (!latched) { //이미 풀려있는 경우
    Serial.println("LATCH:0");
    return;
  }
  if (level == 3) {     // Pi C 는 LEVEL:0 을 먼저 보내야 함
    Serial.println("ERR:still_danger");
    return;
  }
  if (millis() - lastPing > WATCHDOG_MS) { //0.5초 넘게 ping 없음
    Serial.println("ERR:heartbeat_lost");
    return;
  }
  latched = false;  //통과
  Serial.println("LATCH:0");
}

void startMotor() {
  if (latched) {
    Serial.println("ERR:start_blocked"); //잠겨있으면
    return;
  }
  motorStart();  //안잠겨있으면
}

void handleLine(String line) {
  line.trim();
  if (line.length() == 0) return;

  if (line == "PING") {
    lastPing = millis(); //지금 시각 기록
    Serial.println("PONG"); // PING -> PONG
  } else if (line.startsWith("LEVEL:")) {
    String v = line.substring(6);
    if (v.length() == 1 && v[0] >= '0' && v[0] <= '3') {
      setLevel(v[0] - '0');
    } else {
      Serial.println("ERR:bad_level");
    }
  } else if (line == "UNLOCK") {
    unlock();
  } else if (line == "START") {
    startMotor();
  } else {
    Serial.println("ERR:unknown_command");
  }
}

// 글자를 바구니(buf)에 모았다가 줄 끝(\n)이 오면 한 줄로 처리한다.
// readStringUntil 은 줄 끝을 최대 1초 기다리며 loop 를 멈추므로 쓰지 않는다.
void readSerial() {
  while (Serial.available()) {
    char c = Serial.read();
    if (c == '\n') {
      if (!skipping) handleLine(buf);
      buf = "";
      skipping = false;
    } else if (c != '\r' && !skipping) {
      buf += c;
      if (buf.length() > MAX_LINE) {   // 줄 끝 없이 쓰레기만 계속 오는 경우
        Serial.println("ERR:line_too_long");
        buf = "";
        skipping = true;
      }
    }
  }
}


// ---------- 워치독 ----------
void checkWatchdog() {
  if (!latched && millis() - lastPing > WATCHDOG_MS) {
    stopAndLatch("heartbeat_lost");
  }
}


// ---------- 부저, LED ----------
void writeColor(int rv, int gv, int bv) {
  if (COMMON_ANODE) { rv = !rv; gv = !gv; bv = !bv; }
  digitalWrite(LED_R, rv);
  digitalWrite(LED_G, gv);
  digitalWrite(LED_B, bv);
}

bool softPwm(int percent){
  return (micros() % 1000) <(unsigned long)(percent*10);
}

void updateOutputs() {
  unsigned long now = millis();
  bool g = false, y = false, r = false, b = false, bz = false;

  // 모터가 돌고 있을 때만 경보한다. 모터가 꺼져 있으면 경보 없이 재가동만 막는다.
  if (latched) {
    bool commLost = now - lastPing > WATCHDOG_MS;
    bool stillDanger = (level == 3);

    if (stillDanger) {
      r = (now / 100) % 2 == 0;          // 빨강 빠르게 깜빡임 (위험 남아 있음)
      bz = !latchQuiet;                  // 돌다가 잠겼을 때만 울림
    } else if (commLost) {
      b = (now / 500) % 2 == 0;          // 파랑 깜빡임 (통신 끊김)
    } else {
      b = true;                          // 파랑 켜짐 (안전, 재가동 대기)
    }
  } else if (level == 3) {               // 안전용 예비 (보통은 바로 잠금으로 넘어감)
    r = (now / 100) % 2 == 0;
    bz = true;
  } else if (level == 2) {
    y = (now / 500) % 2 == 0;            // 노랑 깜빡임
    bz = y;                              // 0.5초 간격 반복
  } else if (level == 1) {
    y = true;                            // 노랑 켜짐
    bz = now - levelSince < 500;         // 0.5초 1회
  } else {
    g = true;                            // 초록 켜짐
  }

  if (!latched && !motorOn) bz = false;  // 모터가 서 있으면 단계 1·2 경보음 없음

  if (r)      writeColor(true,  false, false);   // 빨강
  else if (y) writeColor(true,  softPwm(YELLOW_G),  false);   // 노랑 = 빨강 + 초록
  else if (g) writeColor(false, true,  false);   // 초록
  else if (b) writeColor(false, false, true);    // 파랑
  else        writeColor(false, false, false);   // 꺼짐
  digitalWrite(BUZZER, bz);
}


// ---------- 주기 보고 ----------
void report() {
  if (millis() - lastReport >= REPORT_MS) {
    lastReport = millis();
    Serial.println(motorOn ? "MOTOR:1" : "MOTOR:0");
    Serial.println(latched ? "LATCH:1" : "LATCH:0");
  }
}


void setup() {
  Serial.begin(115200);

  pinMode(MOTOR_IN1, OUTPUT);
  pinMode(MOTOR_IN2, OUTPUT);
  ledcAttach(MOTOR_EN, 1000, 8);
  ledcWrite(MOTOR_EN, 0);
  digitalWrite(MOTOR_IN1, LOW);
  digitalWrite(MOTOR_IN2, LOW);

  pinMode(LED_R, OUTPUT);
  pinMode(LED_G, OUTPUT);
  pinMode(LED_B, OUTPUT);
  writeColor(false, false, false);
  pinMode(BUZZER, OUTPUT);
}

void loop() {
  readSerial();       // 1) Pi C 명령
  checkWatchdog();    // 2) PING 끊김
  updateBrake();      // 3) 브레이크 끝내기
  updateMotorSpeed(); // 4) 기동 이후 PWM 60% 적용
  updateOutputs();    // 5) 부저, LED
  report();           // 6) MOTOR, LATCH 주기 보고
}
