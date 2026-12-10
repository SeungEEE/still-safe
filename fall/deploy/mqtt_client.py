"""
deploy/mqtt_client.py
---------------------
[역할]
Raspberry Pi 4(Pi B / Pi D)에서 매 프레임 낙상 감지 상태 JSON을 중앙 관제(`stillsafe/fall`) 또는
메인 보드(`stillsafe/fall_sub`) 브로커로 비동기 발행하고, LWT(`online`/`offline`) 생존 상태와
`common.messages.check()` 스키마 검증을 관리하는 MQTT 클라이언트 모듈입니다.
"""

import json
import pathlib
import sys
import time
import paho.mqtt.client as mqtt

# 상위 레포지토리 루트의 공용 스키마 모듈(`common/messages.py`) 탐색 및 sys.path 등록
for parent in pathlib.Path(__file__).resolve().parents:
    if (parent / "common" / "messages.py").exists():
        if str(parent) not in sys.path:
            sys.path.insert(0, str(parent))
        break

from common.messages import SCHEMA, check


class FallMqttClient:
    """
    낙상 모듈 전용 비동기 MQTT 발행 클라이언트 (`LWT` 생존 관리 + 자동 재연결 + 스키마 검증).

    - 입력 (생성자): `host`, `port`, `topic` (데이터 토픽), `status_topic` (LWT 생존 토픽)
    - 처리 역할: 백그라운드 네트워크 루프(`loop_start()`)를 구동하며 매 프레임 `publish_frame()`로 JSON 송신
    """

    def __init__(self, host: str, port: int, topic: str, status_topic: str = "stillsafe/status/fall"):
        """
        MQTT 클라이언트를 초기화하고 LWT(`offline`) 등록, 콜백 연결 및 브로커 접속을 시작합니다.

        - 입력 (Input):
          * host         : str — MQTT 브로커 IP/호스트명
          * port         : int — 브로커 포트 (기본 1883)
          * topic        : str — 프레임 상태 JSON 발행 토픽 (`stillsafe/fall` 등)
          * status_topic : str — 온라인/오프라인 LWT 토픽 (`stillsafe/status/fall` 등)
        - 처리 역할: 부팅 시 브로커가 아직 미준비 상태여도 `connect_async()`로 폴백해 추론 루프 차단을 방지
        - 출력 (Output): None
        """
        self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
        self.topic = topic
        self.status_topic = status_topic
        self.host = host
        self.port = port
        self.seq = 0
        self._schema_checked_ok = False
        self._last_schema_err = None

        # 비정상 단절 시 브로커가 자동 발행할 유언(LWT) 등록
        self.client.will_set(self.status_topic, payload="offline", qos=1, retain=True)

        # 최초 연결 및 네트워크 단절 후 자동 재연결될 때마다 online 발행
        self.client.on_connect = self._on_connect
        self.client.on_disconnect = self._on_disconnect

        try:
            self.client.connect(host, port, keepalive=5)
            self.client.loop_start()
        except Exception as e:
            print(f"[MQTT] 초기 연결 대기 (백그라운드 재연결 시작): {e}")
            self.client.connect_async(host, port, keepalive=5)
            self.client.loop_start()

    def _on_connect(self, client, userdata, flags, reason_code, properties):
        """
        브로커 최초 연결 또는 네트워크 단절 후 자동 재연결 성공 시 `status_topic`에 `"online"`(retained)을 발행합니다.

        - 입력 (Input): paho-mqtt v2 `on_connect` 콜백 인자
        - 출력 (Output): None
        """
        if reason_code == 0:
            client.publish(self.status_topic, payload="online", qos=1, retain=True)
            print(f"[MQTT] 브로커 연결/재연결 및 online 발행 완료: {self.host}:{self.port}")
        else:
            print(f"[MQTT 경고] 브로커 연결 거부 (code={reason_code})")

    def _on_disconnect(self, client, userdata, disconnect_flags, reason_code, properties):
        """
        브로커 연결 끊김 이벤트를 콘솔에 경고 출력합니다(paho 내부 자동 재연결 대기).

        - 입력 (Input): paho-mqtt v2 `on_disconnect` 콜백 인자
        - 출력 (Output): None
        """
        print(f"[MQTT 경고] 브로커 연결 끊김 (code={reason_code}) - 자동 재연결 대기 중")

    def publish_frame(self, people, lying, lying_sec, fall_confirmed, conf, infer_ms, frame_ts=None):
        """
        단일 프레임 추론 결과를 StillSafe JSON 규격(`v=1`)으로 조립·스키마 검증 후 브로커에 발행합니다.

        - 입력 (Input):
          * people         : int   — 작업 구역 내 확정 인원수
          * lying          : bool  — `FALLEN` 상태 여부
          * lying_sec      : float — 바닥 누움 누적 시간(초, `lying=False` 시 0.0으로 정규화)
          * fall_confirmed : bool  — 5초 확정 응급 신호(`signal.fall`)
          * conf           : float — 최위험 작업자 포즈 신뢰도(`lying=False` 시 0.0으로 정규화)
          * infer_ms       : float — 프레임 추론 소요 시간(ms)
          * frame_ts       : float | None — 프레임 캡처 타임스탬프(미지정 시 `time.time()`)
        - 처리 역할: `SCHEMA[topic]` 존재 시 `common.messages.check()` 통과한 페이로드만 `QoS=0` 발행 후 `seq` 증가
        - 출력 (Output): None
        """
        ts_val = frame_ts if frame_ts is not None else time.time()
        lying_bool = bool(lying)
        lying_sec_val = round(float(lying_sec), 3) if lying_bool else 0.0
        conf_val = round(float(conf), 3) if lying_bool else 0.0

        msg = {
            "v": 1,
            "seq": int(self.seq),
            "ts": round(float(ts_val), 3),
            "people": int(people),
            "lying": lying_bool,
            "lying_sec": lying_sec_val,
            "signal": {
                "fall": bool(fall_confirmed),
            },
            "conf": conf_val,
            "infer_ms": int(round(float(infer_ms))),
        }

        schema = SCHEMA.get(self.topic)
        if schema is not None:
            why = check(msg, schema)
            if why:
                if why != self._last_schema_err:
                    print(f"[MQTT 형식 오류] {why} -> {msg}")
                    self._last_schema_err = why
                return
            elif not self._schema_checked_ok:
                print(f"[MQTT] 스키마 검사(common.messages.check) 통과 확인 ({self.topic})")
                self._schema_checked_ok = True
                self._last_schema_err = None

        try:
            self.client.publish(self.topic, json.dumps(msg, ensure_ascii=False), qos=0, retain=False)
        except Exception as e:
            print(f"[MQTT 경고] 발행 실패 (seq={self.seq}): {e}")
        self.seq += 1

    def close(self):
        """
        정상 종료 시 `status_topic`에 `"offline"`을 명시 발행하고 백그라운드 MQTT 루프 및 소켓을 정리합니다.

        - 입력 (Input): 없음 -> 출력 (Output): None
        """
        try:
            self.client.publish(self.status_topic, payload="offline", qos=1, retain=True)
        except Exception:
            pass
        self.client.loop_stop()
        self.client.disconnect()