# Pi A — 손 감지 및 각도 기반 위험구역

Pi A는 IMX500 AI 카메라의 손 세그멘테이션 결과와 카메라 지령각에 대응하는 위험구역을 비교하고 원본·관제 영상을 제공한다. 기존 운영 경로에서는 Pi C에 MQTT로 상태를 전달하며 롤러 제어와 최종 대응은 중앙 장치 담당이다.

운영 대상은 `imx500_angle_integrated_320.py`다. 기존 systemd의 `--operational`을 유지한다. 물리 정렬 미확인 상태에서도 안정화·위험 확정을 통과한 위험/경고를 기존 Pi C MQTT로 전달한다. SAFE·위험 해제는 차단하며 신선한 유효 정지 프레임에서는 확정 신호를 유지한다. 이동·추론 만료 등 실제 무효화에는 offline으로 전환한다. 배포·상태 의미·운영 제한은 [ANGLE_OPERATION.md](docs/ANGLE_OPERATION.md)를 따른다.

## 시스템 구조

```text
camera_tilt.py → camera_motion.json ───────────────┐
                                                v
IMX500 → CameraWorker → 손 마스크 → AngleZoneTracker → AngleDecisionRuntime
             │                         ↑                     │
             │       보정 JSON + angle_zones.py               v
             ├─ RAW JPEG → :8000                   HandMQTT(test_mode=선택)
             └─ PreviewWorker → VIEW JPEG → :8001     시험: 로컬 / 운영: Pi C
```

촬영·추론 수신, 후처리·판정, 관제 생성, 포트별 JPEG pump를 분리하고 최신 결과만 사용한다. 동일 각도·영상 크기·보정 설정의 위험구역 마스크를 캐싱한다. 손별 작은 마스크를 합친 후 원본 크기로 한 번만 확대한다. 관제 색상 마스크는 필요한 시점에 생성한다. 8001 시청자가 없으면 관제 제출·렌더링을 생략하며 같은 프레임의 JPEG bytes는 재사용하고 시청자끼리 공유한다.

## 주요 파일

| 경로 | 역할 및 유지 이유 |
| --- | --- |
| `imx500_angle_integrated_320.py` | 최종 각도 시험 실행, 손 마스크 복원, 관제·JPEG·성능 측정 |
| `runtime/angle_zone_runtime.py` | 구역 마스크 캐싱, 교차 후보, 안정화·물리 정합·위험 확정 게이트 |
| `runtime/angle_zones.py` | JSON 검증, 비균등 격자 보간, 설치 보정 |
| `config/angle_zones_calibrated.json` | 기존 9개 보정점과 원본 좌표·확인 메타데이터 |
| `tools/angle_zone_preview.py` | 독립 미리보기와 런타임 공용 Motion·상태 읽기·클리핑. 런타임은 이 모듈을 명시적으로 import |
| `runtime/hand_mqtt_runtime.py` | 운영 MQTT 계약 및 네트워크 없는 시험 클라이언트 |
| `camera_tilt.py` | GPIO12/13 PWM 마운트, 키보드·웹 방향 제어, 상태 파일 발행 |
| `legacy/imx500_tape_integrated_320.py`, `legacy/tape_zones.py` | 기존 테이프 구현. 최상위 `imx500_tape_integrated_320.py`는 기존 모듈 명령을 연결하는 호환 실행 파일 |
| `requirements-pi.txt` | 기존 의존성 목록 보존 |
| `tools/` | 독립 미리보기, 좌표 수집, HTML 캘리브레이션, 벤치마크 |
| `tests/` | 기존 단위·통합·픽셀 회귀 테스트 |
| `20261207_095929/` | 사진 회귀 시험에 필요한 원본 JPEG 9장과 촬영 manifest. 현재 작업 공간에는 없음 |
| `archive/` | 이전 ONNX·IMX500·테이프 실험 21개 파일. 외부 사용이 불확실하여 보존 |
| `__init__.py` | 이전 hand.test_* 및 도구 모듈 명령 호환 검색 경로 |

저장소 루트의 별도 각도 모듈·JSON·`test_angle_zones.py`는 독립 구현·검증 자료다. 외부 사용을 단정할 수 없어 수정·삭제하지 않는다. 루트 독립 테스트도 별도로 실행한다.

## 경로와 호환 실행

저장소 루트에서 다음 기존 명령을 그대로 사용한다.

```bash
python3 -m hand.camera_tilt
python3 -m hand.imx500_angle_integrated_320
python3 -m hand.imx500_tape_integrated_320
```

보정 JSON 기본값은 `hand/config/angle_zones_calibrated.json`이다. `camera_tilt`는 기존처럼 `hand/camera_motion.json`을 원자적으로 저장하며, 각도 실행기·독립 미리보기·테이프 실행기가 모두 같은 파일을 읽는다. 기본 경로는 작업 디렉터리와 무관하게 소스 위치에서 계산한다. 각도 실행기와 미리보기의 `--calibration`, `--motion-file`로 별도 파일을 지정할 수 있다.

실제 구현은 `hand/runtime/`, `hand/tools/`, `hand/legacy/`에서 import한다. 미리보기는 `python3 -m hand.tools.angle_zone_preview`를 권장하며 기존 `python3 -m hand.angle_zone_preview`도 유지한다. `common/mjpeg.py`와 `common/messages.py`는 저장소 루트의 공용 패키지로 유지한다.

## 모델 및 환경

- V5 YOLO11n-seg INT8, 입력 320×320, 손 클래스 0.
- 기존 모델: `/home/linux/models/imx500/v5_320/packaged/network.rpk`.
- 원본: 640×480 RGB888, 설정 30 FPS, `buffer_count=4`.
- 센서 crop·추론 ROI: `(0, 0, 4056, 3040)` 유지.
- Pi에는 기존 Picamera2·IMX500 지원 환경, NumPy, OpenCV, paho-mqtt가 필요하다. 마운트에는 `rpi_hardware_pwm`와 기존 PWM 설정·배선이 필요하다.
- PC 시험은 NumPy·OpenCV를 사용하며 Pi 하드웨어와 브로커는 대체한다. `threadpoolctl` 설치 시 실제 BLAS pool 정보도 확인할 수 있다.

`requirements-pi.txt`는 기존 목록이며 Picamera2·PWM 시스템 의존성 전체를 설치하는 스크립트가 아니다. 기존 Pi 환경과 대조하고, 제출 정리를 위해 패키지 재설치나 모델 재변환을 하지 않는다.

## 위험구역 생성

JSON은 원본 640×480 픽셀 좌표의 pan `(5, 30, 65)` × tilt `(120, 135, 150)` 9개 조합을 저장한다. 실제 각도 간격에 따른 쌍선형 보간을 적용하며 범위 밖 외삽은 거부한다. inner는 위험구역, middle은 바깥 한쪽의 독립 경고 띠다.

물리 꼭짓점 번호와 공유 경계를 일관되게 유지해야 한다. 로딩 시 유한 좌표·꼭짓점 순서·볼록성·공유 경계·확인 메타데이터를 검사하고 보간·보정 후에도 도형을 검증한다. 원본 좌표는 보존하고 렌더링에서 화면 경계와 교차 클리핑한다. 공유 경계 픽셀은 inner에 우선 귀속한다.

설치 보정은 `runtime/angle_zones.py`에 유지한다: `ZONE_Y_OFFSET=-35`, `INNER_BACK_EXTRA=100`, `INNER_LEFT_EXTRA=30`, `INNER_RIGHT_EXTRA=0`, `MIDDLE_FRONT_EXTRA=10`, `BOUNDARY_LEFT_OFFSET=-25`, `BOUNDARY_RIGHT_OFFSET=0`. 이번 정리에서 JSON 및 보정값을 변경하지 않았다.

## 위험 판정과 안전 제한

손 마스크와 교차 픽셀이 있으면 `inner → middle → visible → none` 순서로 후보를 정한다. visible은 손은 있지만 두 구역과 교차하지 않는 상태, none은 감지 손이 없는 상태다. 후보와 유효한 운영 판정은 구별한다.

각도 판정에는 다음 조건이 모두 필요하다.

- 모터 상태가 1초 이내이고 미래 timestamp가 아니며 각도·구역이 유효할 것. 추론은 2초 미만일 것.
- stationary의 같은 자세에서 최소 1초 및 새로운 추론 5프레임 안정화. 중복·역순 프레임은 확정을 진행하지 않는다.
- 안전 해제에는 `alignment_check(frame, motion, zones)`의 현재 영상 물리 정합 확인과 `AngleDecisionRuntime`의 `clearance_check(frame, motion, zones)`에 의한 독립 인터록·수동 리셋 승인 확인이 모두 정확히 True여야 한다. 누락·False·예외·숫자 1은 승인이 아니다. 운영 실행기는 승인 공급원을 연결하지 않으므로 정렬 검증만 성공해도 해제는 계속 차단한다. 미확인 상태에서는 확정 위험/경고 신호를 유지하며 none·visible이나 미확정 inner만으로 해제하지 않는다. 유지할 확정 신호가 없으면 데이터 차단 및 offline이다.
- 위험 신호 `signal.inner`는 유효한 위험 교차 2프레임 연속일 때 확정한다. `signal.middle`은 경고 교차를 반영한다.

MQTT `zone`은 현재 프레임의 candidate 구역이며 `signal`은 확정·유지된 제어 상태다. 손이 사라진 뒤에도 해제 승인이 없으면 `zone=none`, `hands=0`, 두 교차 픽셀 수 0과 `signal.inner=true`가 함께 송신될 수 있다. Pi C는 기존처럼 signal로 판단하므로 재가동은 차단된다. 승인된 경로에서도 위험 교차가 1픽셀이라도 남으면 기존 확정 inner는 유지한다. 이동·만료에 의한 내부 상태 초기화는 offline/재안정화이며 정상 해제가 아니다.

이동·상태 오류·시간 만료·각도 변경·추론 중단·후처리 중 이동 변경에는 판정을 차단하거나 재안정화를 요구한다. 발행 직전에도 상태 유효성을 확인하며 미확정을 SAFE로 처리하지 않는다.

배포는 기존 `--operational` 서비스로 진행한다. 검증기 누락·False·예외는 안전 해제를 차단하지만 확정 위험은 차단하지 않는다. 기존 PC 검증용 로컬 기본 모드는 보존하며 새 시험 모드나 서비스는 추가하지 않는다. 시험 브로커 전용 옵션과 송신 클래스는 제거했다. 지령각은 실제 위치 피드백이 아니며 실구동은 독립 안전 인터록과 설치 승인 조건을 충족해야 한다.

## MQTT 통신 계약

운영 브로커: `192.168.10.10:1883`. `--operational` 실행기는 이 브로커에 직접 연결한다. 마운트는 별도 프로세스로 `MQTT_HOST` 환경 변수(기본 같은 주소)를 사용한다.

| 토픽 | 내용 | QoS / retain |
| --- | --- | --- |
| `stillsafe/hand` | v, seq, ts, zone, signal; 추가 hands, danger_pixels, warning_pixels | 0 / false |
| `stillsafe/status/hand` | online/offline; LWT offline | 1 / true |
| `stillsafe/mount/cmd` | 방향 x/y 또는 home 명령 | 수신 측 retain 명령 무시 |

```json
{"v":1,"seq":0,"ts":1780000000.0,"zone":"inner","signal":{"inner":true,"middle":false},"hands":1,"danger_pixels":120,"warning_pixels":0}
```

ts는 Unix 초, seq는 성공한 발행 요청마다 증가한다. 구역·신호 변경 또는 1초 heartbeat 때 전송한다. 2초 추론 만료·유효성 상실에는 offline 처리하며 재연결 후 새 추론을 요구한다. 기준 스키마는 `common/messages.py`이며 변경하지 않았다.

마운트는 `{"x":-1,"y":0}` 등으로 제어한다. x=-1 왼쪽/1 오른쪽, y=-1 위/1 아래, `{"home":true}` 중앙이다. 마지막 웹 명령 후 0.5초가 지나면 멈춘다. 키보드는 방향키·WASD, C 중앙, Q 종료다. 시작·종료 시 중앙 이동이 있으므로 이동 공간을 확보한다.

## Raspberry Pi 최종 시험 실행

저장소 루트와 기존 Pi Python 환경에서 실행한다. 코드 기본 Confidence 0.7과 systemd 설정은 유지하며 이번 시험에만 0.75를 지정한다.

먼저 롤러 비가동 환경에서 카메라 점유 프로세스·서비스·실행 인자를 기록한다.

```bash
pgrep -af 'imx500|picamera|rpicam|libcamera|camera_tilt'
systemctl list-units --type=service --all | grep -Ei 'stillsafe|camera|hand'
systemctl --user list-units --type=service --all | grep -Ei 'stillsafe|camera|hand'
sudo fuser -v /dev/video* /dev/media*
ss -ltnp | grep -E ':8000|:8001|:8002'
```

저장소에는 Pi A 카메라의 확정된 unit 파일·이름이 없다. 실제 unit과 재시작 정책을 확인하고 운영자가 점검 시간에 해당 카메라 서비스만 수동 중지한다. 직접 실행 중이면 그 터미널에서 정상 종료한다. 카메라·8000/8001 점유 해제를 확인한다. 이번 작업에서는 서비스 중지·수정·배포를 수행하지 않았다.

```bash
env OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 BLIS_NUM_THREADS=1 \
  python3 -u -m hand.imx500_angle_integrated_320 \
  --test-mode --conf 0.75 --opencv-threads 1
```

BLAS 환경 변수는 NumPy import 전에 지정한다. 원본 8000, 관제 8001을 사용한다. 마운트 상태 발행이 필요하면 기존 발행자가 없는지 확인한 후 별도 터미널에서 실행한다. 수집 도구와 동시에 서보를 제어하지 않는다.

```bash
MQTT_HOST=192.168.10.10 python3 -m hand.camera_tilt
```

## 웹 관제

- 원본 `http://<Pi-A-IP>:8000/`, 직접 스트림 `/stream.mjpg`.
- 관제 `http://<Pi-A-IP>:8001/`, 직접 스트림 `/stream.mjpg`.
- 중앙 웹 `http://192.168.10.10:8080/`, 관리자 방향 버튼 `/?admin=1`. 중앙 웹이 설치·실행 중이어야 한다.

무시청 상태에서는 JPEG pump가 source를 호출하지 않는다. 8000만 접속해도 관제 생성은 생략한다. 시험 영상의 후보를 중앙의 운영 online 상태로 해석하지 않는다.

## 테스트와 성능 측정

저장소 루트에서 hand 테스트와 루트 독립 테스트를 실행한다.

```bash
python3 -m unittest discover -s hand/tests -t . -v
python3 -m unittest test_angle_zones -v
# 주요 회귀 테스트를 한 번에 실행
python3 -m unittest hand.tests.test_angle_integrated hand.tests.test_angle_zone_preview hand.tests.test_angle_zones hand.tests.test_angle_decisions hand.tests.test_runtime hand.tests.test_retained_zones test_angle_zones hand.tests.test_angle_performance hand.tests.test_angle_operational
python3 -m compileall -q hand
python3 -m hand.tools.benchmark_angle_runtime --iterations 300 --opencv-threads 1
```

기존 `python3 -m unittest hand.test_runtime` 등의 모듈 명령과 `python3 -m hand.benchmark_angle_runtime`도 유지한다. 이전 파일 직접 지정 경로는 `hand/tools/`, `hand/tests/`로 변경되었으므로 모듈 실행을 권장한다. HTML도 새 URL을 사용한다.

Windows에서 UTF-8 로그와 기본 CP949 디코딩이 충돌하면 PowerShell에서 `$env:PYTHONUTF8='1'`을 지정한 뒤 테스트한다. 부모·자식 Python의 로그 인코딩을 함께 맞추는 설정이다.

회귀 시험에는 325개 각도의 마스크·합성 영상 픽셀 동등성, 손 마스크·전체 관제 영상, 캐시 수명, JPEG 공유·재시도, 무시청 렌더링 생략, 안전 차단, MQTT 계약이 포함된다. 0.5도 간격 7,381개 각도의 기하 시험도 유지한다. 원본 사진 회귀 시험에는 `hand/20261207_095929/`의 JPEG 9장이 필요하다. 현재 작업 공간에는 이 자료가 없어 해당 시험 1개(사진별 9개 하위 검사)가 실패한다. 기존 촬영 자료를 확보한 환경에서 다시 실행해야 한다.

성능 로그는 `[CAMERA]`, `[STAGE]`, `[MOTION]`, `[HANDS]`, `[CACHE]`, `[PREVIEW]`, `[JPEG:RAW/VIEW]`, `[WORKERS]`에서 평균·P95·실제 생성/압축 FPS·캐시 적중률을 확인한다. 무시청/8000만/8001만/동시 접속과 고정·이동·정지를 비교한다. 설정 30 FPS와 실제 처리율은 다르며 PC 벤치마크로 Pi FPS를 보장하지 않는다.

```bash
env OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 BLIS_NUM_THREADS=1 \
  python3 -m hand.imx500_angle_integrated_320 --thread-info --opencv-threads 1
ps -L -p <PID> -o pid,tid,pcpu,comm
pidstat -t -u -w -p <PID> 1
vcgencmd measure_temp
vcgencmd get_throttled
```

PC에서는 센서 화각·색상, IMX500 추론, GPIO/PWM, 실제 정합·지연·미탐, 실제 MQTT·중앙 대응, systemd 점유 해제·복구를 검증할 수 없다. Pi에서 별도 확인한다.

## 캘리브레이션과 독립 미리보기

1. 원본 640×480의 화각·ROI가 기존 설정과 같은지 확인한다. 롤러 비가동 상태에서 마운트의 다른 제어 프로세스를 종료한 뒤 수집한다. 이 도구는 실제 서보를 움직인다.

   ```bash
   python3 -m hand.tools.capture_angle_grid
   ```

   원본 `:8000/stream.mjpg`에서 수집하며 `hand/calibration/<시각>/`에 JPEG 9장과 angle_zones.json을 저장한다. 이동 후에도 저장 위치는 같다. 마지막에 중앙 복귀 후 모터 상태를 unavailable로 기록한다.

2. 저장소 루트에서 정적 서버를 열고 `http://<서버-IP>:8010/hand/tools/angle_calibration.html`에 접속한다.

   ```bash
   python3 -m http.server 8010
   ```

   JSON 경로는 HTML 기준 `../calibration/<시각>/angle_zones.json`이다. 기본 과거 자료는 `../20261207_095929/angle_zones.json`으로 fallback한다. 물리 꼭짓점 번호 1~4와 공유 경계를 일관되게 지정하고 전체 18개 구역을 확인한다. 완성 JSON은 다운로드되며 원본을 자동 덮어쓰지 않는다. 새 결과 적용은 별도 검증 후 수행한다. 이번 정리는 기존 JSON을 유지한다.

3. 독립 미리보기는 MQTT·PWM·손 탐지 없이 도형을 표시한다. 실제 카메라 사용 시 위 점유 해제 절차가 필요하다.

   ```bash
   python3 -m hand.angle_zone_preview --host 0.0.0.0 --port 8002
   # PC에서도 가능한 원본 사진 표시
   python3 -m hand.angle_zone_preview --image hand/20261207_095929/p030_t135.jpg --pan 30 --tilt 135
   ```

   접속: `http://<Pi-A-IP>:8002/`. 보정점은 점, 보간점은 십자이며 이동 중에는 예상 구역만 표시한다. Decision UNAVAILABLE은 정상이다. 같은 사진에 `--pan 40 --tilt 140`을 적용하는 것은 표시 시험이며 해당 실제 각도의 정합 검증이 아니다. 임시 상태는 별도 `--motion-file`을 지정하고 운영 상태 파일을 덮어쓰지 않는다.

`ANGLE_ZONE_PREVIEW.md`는 이 문서로 연결하는 기존 링크 안내만 유지한다. 중복 개발 기록과 이전 성능 수치는 통합·제거했다.

## 테이프 시스템 복구와 전환 이후 정리

시험 종료 시 Ctrl+C/SIGTERM으로 카메라·HTTP를 정상 종료하고 점유 해제를 확인한다. 별도로 띄운 마운트도 정상 종료한다. 점검 전에 기록한 정확한 system/user unit을 원래 방식으로 수동 시작하고 로그·영상·모터 상태·MQTT online/offline·중앙 반응을 확인한다. 임의 unit 이름을 사용하거나 서비스 파일을 바꾸지 않는다.

직접 실행 방식이었다면 기존 환경·인자로 복구한다. 기본 경로는 다음과 같다.

```bash
python3 -m hand.imx500_tape_integrated_320
```

기존에 `--retain-locked-zones`를 사용했다면 기록한 인자를 그대로 복원한다. 이 옵션은 정지 후 테이프 재확정을 생략하는 기존 실험 모드이며 각도 시험 설정에 추가하지 않는다. 기본 동작은 해당 인자 없이 새 프로세스로 복구한다.

systemd 전환 및 복구 검증 이후 `legacy/imx500_tape_integrated_320.py`, `legacy/tape_zones.py`, archive 내 테이프 실험을 재검토한다. `camera_tilt.py`, `runtime/hand_mqtt_runtime.py`, 저장소 루트의 `common/mjpeg.py`, `common/messages.py`는 각도 시스템의 공통 의존성이므로 일괄 정리하지 않는다. 테이프 관련 테스트는 복구 검증 자료로 보존한다.
