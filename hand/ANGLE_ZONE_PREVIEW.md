# 각도 기반 위험구역 독립 미리보기

저장소 루트에서 `python3 -m hand.angle_zone_preview`로 실행한다. MQTT, 테이프·손 탐지,
PWM 모듈을 불러오지 않으며 모터 명령, 롤러 정지 명령, 상태 파일 쓰기를 하지 않는다.

## 확인한 기존 인터페이스

- `camera_tilt.py`: `TICK=0.03`, 상태 기록 약 0.1초 간격. 임시 파일 작성 후
  `os.replace`로 `hand/camera_motion.json` 교체.
- 형식: `{"state":"stationary","timestamp":<Unix seconds>,"angles":{"pan":30,"tilt":135}}`.
  상태는 `moving`, `stationary`, `unavailable`. 초기 moving에는 angles가 없을 수 있다.
- 입력 방향이 있으면 moving이며 마지막 이동 후 1초 대기가 포함된다. 중앙 복귀는
  내부 0.8초 안정화 및 호출 측 추가 대기를 거친다. 각도는 피드백 센서 실측이 아닌 지령값이다.
- `imx500_tape_integrated_320.py`: main 640×480 RGB888, 30 FPS, buffer_count=4,
  ScalerCrop `(0, 0, 4056, 3040)`. 미리보기도 이 영상 설정을 사용한다.
  추론 모델·IMX500 추론 ROI는 로딩하지 않는다. 기본 카메라 번호는 0이며 다른 장치는
  `--camera-num`으로 선택한다. Pi에서 실제 장치 번호와 화각 일치를 확인해야 한다.
- `hand_mqtt_runtime.py`: 판정 무효화와 MQTT 발행을 담당한다. 이 미리보기와 연결하지 않는다.

## 표시 의미

- 빨강 inner / 노랑 middle. middle은 inner 바깥 한쪽에 붙은 독립 경고 띠다.
- CALIBRATED + 점: 원본 보정점. INTERPOLATED + 십자: 보간점.
- 정지: 반투명 채움과 실선. 이동: 채움 없는 점선, EXPECTED ONLY.
- Geometry VALID는 기하 유효성이다. 정지 중 geometry candidate는 상태·기하 조건만
  만족한다. 실제 위치를 보장하지 않으며 Decision UNAVAILABLE이 항상 표시된다.
  `decision_zones`는 항상 None이다. 실제 판정에 채택하려면 별도 물리 정합 검증 정책이 필요하다.
  이동 중에는 stationary_candidate도 False이며 과거 정지 좌표를 판정용으로 유지하지 않는다.
- 파일 누락·파싱/스키마 오류·unavailable·1초 초과·미래 timestamp는 구역을 숨긴다.
  범위 초과·좌표 오류도 구역을 숨기고 이유를 표시한다. 파일 복구 시 자동 재표시한다.
- 파일은 매 프레임 다시 열어 신선도와 상태를 확인한다. 보간은 Pan/Tilt 값이 바뀔 때만
  수행한다. 타임스탬프·상태 변경만으로 재보간하지 않는다.
- 보간 좌표는 보존한다. 렌더링에서 폴리곤과 선분을 화면 경계에 교차 클리핑한다.
  화면 밖 꼭짓점을 각각 가장자리로 강제 이동시키지 않는다.
- `hand/angle_zone_preview.py` 상단의 `ZONE_Y_OFFSET = -60`으로 두 구역 전체를
  Y축으로 이동한다(원본 영상 픽셀 단위). 음수는 위쪽, 양수는 아래쪽, 0은 이동 없음이다.
  값을 수정한 뒤 미리보기를 재시작한다. 채움·윤곽선·꼭짓점 표시에 같은 이동량을
  렌더링에서 한 번 적용하며 원본 JSON, 보간 좌표, 구역 크기와 공유 경계는 유지한다.
- FPS는 캡처·그리기·JPEG 생성 루프 처리율이며 브라우저 수신 FPS와 다를 수 있다.

## Raspberry Pi 수동 실행 및 카메라 충돌 방지

아래는 사용자가 Pi에서 수행할 절차다. 이번 작업에서는 서비스 중지·배포를 실행하지 않았다.

1. 롤러·모터 비가동 시험 환경을 준비한다. 현재 각도 발행자가 없다면 미리보기는
   unavailable을 표시한다. 이 기능을 위해 `camera_tilt`를 자동 실행하지 않는다.
   기존 `camera_tilt`는 시작 시 중앙 이동, 종료 시 중앙 복귀를 수행한다.
2. 실제 카메라 점유 프로세스와 실행 방식을 조회한다. 저장소에는 Pi 카메라 서비스의
   확정된 unit 이름이 없으므로 임의 이름으로 stop/kill하지 않는다.

   ```bash
   cd /home/linux/stillsafe-team
   pgrep -af 'imx500|picamera|rpicam|libcamera|camera_tilt'
   systemctl list-units --type=service --all | grep -Ei 'stillsafe|camera|hand'
   systemctl --user list-units --type=service --all | grep -Ei 'stillsafe|camera|hand'
   sudo fuser -v /dev/video* /dev/media*
   ss -ltnp 'sport = :8002'
   ```

3. 점유 프로세스의 정확한 서비스와 재시작 정책을 확인한다. 운영자와 점검 시간을 정한 뒤,
   해당 카메라 서비스만 수동 중지한다. 직접 실행 중이라면 그 터미널에서 정상 종료한다.
   웹 관제·중앙·MQTT 서비스는 미리보기 때문에 중지할 필요가 없다. 탐지 중단이 기존 관제에
   미치는 영향을 운영자가 확인한다. 점유가 해제되었는지 재조회한다.
4. 새 파일들을 사용자가 준비한 뒤 기존 Pi Python 환경(OpenCV, NumPy, Picamera2 포함)으로 실행한다.

   ```bash
   cd /home/linux/stillsafe-team
   python3 -m hand.angle_zone_preview --host 0.0.0.0 --port 8002
   ```

   PC 브라우저: `http://<Pi-IP>:8002/`, 직접 스트림: `http://<Pi-IP>:8002/stream.mjpg`.
   기존 8000·8001 웹 시스템은 수정하지 않는다. 포트가 비어 있어도 카메라 동시 점유는 불가능하다.
   SSH 포워딩 사용 시 Pi에서 `--host 127.0.0.1`로 실행하고 PC에서:

   ```bash
   ssh -N -L 8002:127.0.0.1:8002 linux@<Pi-IP>
   ```

   PC 브라우저에서 `http://127.0.0.1:8002/` 접속.
5. Ctrl+C 또는 SIGTERM으로 정상 종료한다. 카메라 stop/close와 HTTP 종료를 수행한다.
   점유 해제를 확인하고, 앞서 중지했던 정확한 카메라 서비스만 원래 방식으로 수동 복구한다.
   SIGKILL·전원 차단은 정상 해제를 보장하지 않는다.

## 하드웨어 없는 시험

```bash
python3 -m unittest hand.test_angle_zone_preview hand.test_angle_zones -v
python3 -m py_compile hand/angle_zone_preview.py hand/test_angle_zone_preview.py
python3 -m hand.angle_zone_preview --image hand/20261207_095929/p030_t135.jpg --pan 30 --tilt 135
python3 -m hand.angle_zone_preview --image hand/20261207_095929/p030_t135.jpg --pan 40 --tilt 140
```

전체 단위 테스트는 `hand/20261207_095929/`의 원본 JPEG 9장을 검증 자료로 사용한다.
이 사진들과 촬영 당시의 `angle_zones.json`은 실시간 미리보기 실행에는 필요하지 않다.
기존 픽셀 검사는 테스트에서 오프셋을 0으로 고정하고, 별도 테스트에서 0·음수·양수 이동,
공유 경계·크기·경고 띠 두께 보존, 화면 밖 클리핑을 확인한다.

중간 각도에서 기준 보정 사진을 쓰는 시험은 보간·표시 소프트웨어 확인용이다.
40/140에서 촬영된 실제 영상의 정합을 검증하지 않는다. `--image`만 지정하면 카메라 없이
실제 `--motion-file`을 읽으므로 임시 상태 파일로 이동·정지·오류·범위 초과도 시험할 수 있다.
원본 `camera_motion.json`을 덮어쓰지 말고 별도 임시 경로를 사용한다.

실제 Pi 센서 화각·색상·카메라 개방·프레임 지연·물리 정합·서비스 해제/복구는
Windows 시험으로 검증할 수 없다. mock 카메라 정리 시험은 자원 해제 호출 경로만 확인한다.
