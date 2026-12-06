# hand

Pi A 손끼임 파이: AI 카메라로 손 위치를 탐지해 Pi C로 보낸다.

## 통합 실행 및 장비 없는 회귀 검사

레포 루트에서 `python3 -m hand.imx500_tape_integrated_320`으로 실행한다.
원본 영상은 8000번, 관제 영상은 8001번 포트로 제공한다. 촬영·관제 생성·두
MJPEG 서버의 설정은 각각 30 FPS이며, 실제 처리 속도는 장비에서 확인해야 한다.
`make_jpeg_source`는 MJPEG pump가 시청자가 있을 때만 호출한다. 640×480,
JPEG 품질 70으로 만든 bytes를 서버가 재인코딩 없이 시청자들에게 공유하고,
RAW/VIEW별 압축 시간 평균·P95를 5초 간격으로 기록한다.

PC에서 OpenCV·NumPy를 준비한 뒤 `python -m unittest hand.test_runtime -v`로
검사한다. 카메라·GPIO·MQTT 연결과 스레드 시작을 대체하여 실제 `main()`의
초기화, 두 JPEG 콜백 생성, 결과 루프 진입 및 정리 경로를 검증한다.
JPEG 인코딩·시청자 조건·공유·FPS와 구역 확정 조건도 검사한다.
실제 루프백 HTTP 검사는 자식 프로세스에 격리한다. HTTP shutdown 뒤에도
JPEG pump daemon이 남는 기존 문제는 별도 미해결 항목이며 이 검사에서 수정하지 않는다.

구역 확정에는 두 경로가 있다.

- **같은 각도에서 이동 → 정지:** 직전 이동 프레임의 구역이 유효하고 영상 크기가
  같으며 프레임 간격이 2초를 넘지 않으면 해당 구역을 즉시 고정한다. 추가 검출이나
  5회 확인은 하지 않는다. 각도는 모터 제어 측 지령값의 정확한 일치로 판단한다.
- **정지 상태에서 새 확정:** 최초 시작, 각도 변경, 이동 중 검출 실패, 영상 크기 변경,
  소스 단절 등으로 위 구역을 이어받을 수 없으면 5Hz 이하로 연속 5회 확인한다.
  5개 표본의 좌표별 범위가 `max(5px, 영상 너비의 2%)` 이하여야 하며 중앙값으로
  구역을 만든다. 검출 실패는 0회로, 허용 폭 초과는 현재 표본을 1회로 다시 센다.
  첫 유효 검출부터 최소 약 0.8초가 걸리며 입력이 느리면 더 길어진다.

이동 중에는 매 입력 프레임에서 만든 유효 구역으로 판정한다. 정지 후 새 확정
중에는 판정을 사용할 수 없으며, 고정된 뒤에는 테이프가 가려져도 경계를 유지한다.
모터 상태 만료·소스 단절·각도나 영상 크기 변경 시에는 다시 무효화한다.

장비에서는 두 스트림의 색상·오버레이, 시청자 0/1/여러 명일 때 CPU 사용량과
실측 FPS, RAW/VIEW 압축 로그, 모터 이동·정지 전환과 5회 확인, 테이프 가림 및
카메라/모터 상태 단절 후 재확정을 확인해야 한다.

## 정지 후 구역 재확정 생략 비교 실험

기본값은 위의 현재 동작이다. `--retain-locked-zones`를 명시하면 최초 정지 상태에서
5Hz 이하로 연속 5회 확인한 뒤 `locked=True`를 유지한다. 이후 이동 중에는 기본
모드와 같은 검출·좌표 갱신·마스크 생성 경로를 매 입력 프레임 실행한다. 별도 각도
변환은 없으며 현재 영상의 테이프 검출 결과로 `lines`, `reference_lines`, `danger`,
`warning`을 갱신한다. 이동 중 검출이 실패하면 마지막 유효 결과를 유지한다.
정지하면 마지막 유효 좌표·마스크를 보존하고 추가 검출과 5회 확인을 생략한다.
정지 지령 각도가 마지막 이동 지령과 달라도 재확정하지 않는다. 다시 이동하면
매 프레임 갱신을 재개하며 정상 입력의 반복 이동·정지에서는 `reset`을 호출하지 않는다.
최초 LOCKED 전 이동 시에는 검출·판정을 사용하지 않고 정지 후 5회 확인부터 시작한다.
`CONFIRM_COUNT`와 기본 모드의 재확정 경로는 변경하지 않는다.

실제 롤러와 모터가 작동하지 않는 상태에서만 비교한다. 검출 실패 시 마지막 유효
결과 유지로 구역 표시가 어긋날 수 있다. 이 플래그 자체는 하드웨어나 MQTT 출력을 차단하지 않는다.
장비 없는 검증은 아래 명령만 사용한다. 가짜 영상과 모터 상태, 대체 검출기를 사용하며
카메라·GPIO·MQTT에 연결하지 않는다.

```bash
python -m unittest hand.test_retained_zones -v
```

통합 실행에서 실험을 선택하는 명령은 다음과 같다. 이 명령은 실제 카메라·MQTT를
사용하므로 롤러·모터 비가동 시험 환경을 별도로 확보한 경우에만 사용한다.
이번 변경 작업에서는 Pi 배포나 서비스 재시작을 수행하지 않는다.

```bash
python3 -m hand.imx500_tape_integrated_320 --retain-locked-zones
```

기본 방식 복구는 실행 인자에서 `--retain-locked-zones`를 빼고 프로세스를 새로 시작한다.
직접 생성 시에는 `TapeZoneTracker(retain_locked_zones=True)`로 선택하고,
기본 생성 또는 `False`로 복구한다. 프로세스 재시작 시 이전 좌표는 저장·복원하지 않는다.

로그 `[ZONE EXPERIMENT]`는 `INITIAL LOCKED`, `MOVING`, `STOPPED`를 기록한다.
`STOPPED`는 JSON의 `stationary` 상태다. 전환 로그의 `retained`,
`redetection_skipped`, `tracking_enabled`, `coordinates_preserved`, `LOCKED`와
`red`/`warning` 좌표로 유지 여부를 비교한다. 최초 확정 이후 MOVING은
`tracking_enabled=True`, `redetection_skipped=False`이며 STOPPED는 그 반대다.
좌표 로그는 전환 프레임 검출 전의 최신 유효 결과다. 이동 중 매 프레임 로그를 반복하지 않는다.

영상 크기 변경, 2초 초과 프레임 단절, 모터 상태 만료/무효, 명시적 `invalidate()`는
실험 모드에서도 기존처럼 구역을 무효화한다. 이 경우 정지 상태에서 다시 5회 확인한다.
통합 루프의 2초 초과 추론 출력 단절도 `tracker.invalidate()`를 호출한다.
따라서 이 실험은 정상 입력이 이어지는 동안 정지 후 재검출·재확정만 생략한다.

상태 전달은 `camera_tilt.main()`/`center_and_report()`/`Mount.center()`의
`publish_motion()` → `camera_motion.json` → `read_motion()` →
`TapeZoneTracker.update()` 순서다. `reset()`은 잠금·표본·판정 마스크·`lines`를 지우고,
`clear_reference=True`일 때 안내 좌표 `reference_lines`도 지운다.
정지 확정은 `_confirm_stationary_lines()`가 5개 표본의 중앙값을 저장하고 마스크를 만든다.
모터 제어, 손 검출·`classify()` 판정 및 MQTT 메시지 구조는 변경하지 않는다.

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
