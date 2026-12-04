# hand

Pi A 손끼임 파이: AI 카메라로 손 위치를 탐지해 Pi C로 보낸다.

## 저장 영상 추론 및 속도 측정

필요 파일:
- `best.onnx`: 손 세그멘테이션 ONNX 모델
- `hand_video.mp4`: 테스트 영상

현재 스크립트는 위 파일을 사용자 홈 디렉터리에서 읽는다.
모델과 영상은 별도로 준비한다.

### 브라우저로 추론 결과 확인

```bash
python hand_video_test.py
```

브라우저에서 `http://<라즈베리파이 IP>:8080` 접속.

구역은 inner / middle / visible / none으로 구분한다.
구역 좌표는 임시값이며 ZONES에서 수정한다.

### 속도 측정

`hand_video_test.py`와 `hand_benchmark.py`를 같은 폴더에 둔다.

```bash
python hand_benchmark.py --frames 100
```

워밍업 5회 제외. 모델 추론시간과 전체 처리시간을 측정한다.
전체 처리시간에는 영상 읽기, 전처리, 마스크 복원, 구역 판정이 포함된다.
웹 표시와 MQTT 전송은 제외한다.

### 현재 측정 결과

Raspberry Pi 4 CPU, 저장 영상 앞 100프레임 기준:
- 평균 ONNX 추론: 622.47ms
- 평균 전체 처리: 641.43ms
- 처리 속도: 1.56 FPS

## 카메라 마운트 (`camera_tilt.py`)

```bash
python3 -m hand.camera_tilt          # 레포 맨 위에서
```
- 터미널 키보드: ← → / a d 좌우, ↑ ↓ / w s 위아래 (꾹 누르면 계속), c 가운데, q 종료
- **웹 버튼도 같이 된다:** Pi C 웹의 관리자 주소(`:8080/?admin=1`)나 7인치 화면에 있는 손 감지 카메라 칸 방향 버튼, 처음 위치 버튼. MQTT `stillsafe/mount/cmd`를 받는다 (브로커 `MQTT_HOST`, 기본 `192.168.10.10`). 브로커에 연결이 안 돼도 키보드는 그대로 된다.
  - `{"x": -1|0|1, "y": -1|0|1}` 누르고 있는 방향 (x: -1 왼쪽, y: -1 위), `{"home": true}` 가운데
  - 웹 명령이 0.5초(`WEB_HOLD`) 넘게 안 오면 멈춘다. retain 명령은 버린다.
- 0.1초마다 `camera_motion.json`에 각도와 `moving`/`stationary`를 쓴다. 손 감지가 이걸 읽고 구역을 다시 잡으므로 **손 감지를 돌리는 동안 계속 켜 둔다.**
- 시험 (노트북, 서보 없이): `python -m hand.test_camera_tilt`
