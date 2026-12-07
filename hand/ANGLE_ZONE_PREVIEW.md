# 각도 기반 위험구역 독립 미리보기

## 3단계 성능 최적화 (2026-12-07)

적용 대상은 `hand.imx500_angle_integrated_320`이다. 아래 이전 단계의 성능 수치보다
이 절을 우선한다. Pi 실측은 아직 없으며, 15 FPS 회복 여부는 미확인이다.

변경 및 원인:

- 좌표 보간은 소수 정점만 처리하지만 기존 캐시 미스는 640×480 배열을 여러 번
  생성·변환하고 3채널 배열에 Boolean scatter 두 번을 수행했다. PC에서도 이 경로의
  비용 차이가 확인됐다. Pi의 77ms 중 CPU 경합이 차지하는 비율은 추가 실측 대상이다.
- `fillPoly`·클리핑·반올림은 유지한다. 0/1 uint8 마스크를 bool view로 사용하고,
  포화 `cv2.subtract(middle, inner)`로 공유 경계를 제외한다. bool 변환 복사를 없앴다.
- 색상 영상은 `cv2.merge/multiply`로 관제 스레드에서 지연 생성한다. 같은 구역의
  스냅샷끼리만 캐시를 공유한다. 판정 스레드에서는 색상 영상을 만들지 않는다.
  기존 `addWeighted`와 `copyTo` 합성식은 유지한다.
- 8001 시청자가 없으면 관제 제출·생성을 생략한다. 원본만 시청해도 관제를 만들지 않는다.
  JPEG는 기존에도 포트별 pump가 모든 시청자에게 공유했지만, 30Hz pump가 동일 배열을
  반복 압축했다. 이제 배열 참조와 JPEG bytes를 함께 보관해 동일 프레임 압축을 재사용한다.
- 카메라 요청 해제 전 frame/output 복사, 손 복원 수식·Confidence 0.7,
  320×320 Merge 후 640×480 단일 Resize, 모델, 좌표 보정, MQTT·안전 게이트는 유지한다.

CPU 경합 확인:

CameraWorker의 프레임/출력 복사, 판정 스레드의 NumPy `coeff @ proto`,
PreviewWorker의 색상 합성·윤곽선, RAW/VIEW JPEG pump 두 개가 동시에 실행될 수 있다.
BLAS/OpenCV 내부 스레드가 더해질 수 있다. `[WORKERS]`의 Linux TID와 아래 명령으로
실제 CPU 사용·문맥 전환을 비교한다. 코드 분석만으로 Pi 경합의 크기를 확정하지 않는다.

```bash
python3 -m hand.imx500_angle_integrated_320 --thread-info
# threadpoolctl이 이미 설치된 환경에서는 실제 BLAS pools/num_threads까지 출력한다.
# 미설치 시 환경변수와 NumPy 빌드 정보를 출력하며 MAX_THREADS는 실제 활성 수가 아니다.
pgrep -af 'hand.imx500_angle_integrated_320'
# 위에서 확인한 PID 사용; pidstat은 설치된 환경에서만 사용한다.
ps -L -p <PID> -o pid,tid,pcpu,comm
pidstat -t -u -w -p <PID> 1
```

스레드 기본 설정은 변경하지 않는다. BLAS 환경변수는 NumPy import 전에 지정해야 한다.
Pi 저장소 루트의 동일한 Python 환경에서 아래 실행을 **하나씩** 비교한다. 각 실행마다
고정 → 이동 → 이동 후 정지를 각각 최소 30초 유지하고, 무시청/8000만/8001만/둘 다
시청을 같은 순서로 반복한다. 각 조건을 3회 이상 반복하고 온도·스로틀 상태도 기록한다.
롤러 비가동 시험 모드 및 기존 모터 제어 절차를 유지한다. systemd는 변경하지 않는다.

```bash
# A: 현재 기본값
python3 -u -m hand.imx500_angle_integrated_320 --test-mode --conf 0.7 2>&1 | tee /tmp/angle-A.log
# B: OpenCV만 1
python3 -u -m hand.imx500_angle_integrated_320 --test-mode --conf 0.7 --opencv-threads 1 2>&1 | tee /tmp/angle-B.log
# C: BLAS만 1 (프로세스 한정)
env OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 BLIS_NUM_THREADS=1 python3 -u -m hand.imx500_angle_integrated_320 --test-mode --conf 0.7 2>&1 | tee /tmp/angle-C.log
# D: 둘 다 1
env OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 BLIS_NUM_THREADS=1 python3 -u -m hand.imx500_angle_integrated_320 --test-mode --conf 0.7 --opencv-threads 1 2>&1 | tee /tmp/angle-D.log
vcgencmd measure_temp
vcgencmd get_throttled
```

변경 전 버전과의 전체 파이프라인 비교는 별도 checkout에서 변경 전 코드를 실행하여
같은 조건으로 측정한다. 동시에 카메라를 열지 않는다. 위 A~D는 변경 후의 스레드 비교다.
브라우저를 대신하는 시청 부하가 필요하면 PC에서 포트별로 별도 터미널에서 실행한다:

```bash
curl --max-time 30 -o /dev/null http://<Pi-A-IP>:8000/stream.mjpg
curl --max-time 30 -o /dev/null http://<Pi-A-IP>:8001/stream.mjpg
```

로그 해석:

- `[CACHE] cumulative`는 실행 누적, `window`는 직전 약 5초의 적중/미스/적중률이다.
  초기 구역 생성과 모터 재확인 후 구역 갱신을 모두 센다. 유효 각도가 없는 호출은 제외한다.
- `[MOTION] stationary/moving/changed/unavailable`는 구간 내 상태별 전체 후처리 평균/P95,
  `[HANDS]`는 상태·필터 통과 손 개수별 복원 평균/P95와 표본 수다. `changed`는
  복원 전후 모터 상태가 달라진 프레임이다. 정지 전/후는 시험 순서와 로그 시각으로 구별한다.
- `[PREVIEW] generatedFPS`는 실제 생성한 화면 수/구간 시간이다.
  `[JPEG:RAW/VIEW] encodeFPS`는 실제 압축 횟수/로그 경과 시간, `reused`는 재사용 횟수다.
  시청자가 없으면 pump가 source를 호출하지 않으므로 JPEG 로그도 없다.
- `[STAGE] decision mask (cache miss)`에는 색상 생성이 포함되지 않는다.
  지연 색상 생성은 preview 시간에 포함된다. `overlap only`는 교차 픽셀 계산만,
  `decision gate`는 안정화·정합 확인, `motion recheck`는 파일 재확인,
  `zone rebuild after recheck`는 상태 변경 때의 추가 구역 갱신이다.
  `위험 판정`에서도 모터 재확인과 구역 재생성 시간을 분리했다.
- 판정 FPS, 수신→판정제출 P95, 손 복원 P95, 구역 미스율, 실제 관제 생성/압축 FPS를
  함께 비교한다. `수신` 시각은 기존과 같이 CameraWorker가 출력 복사를 마친 시각이다.

하드웨어 없는 검증 및 재현 가능한 단계별 측정:

```bash
python3 -m unittest hand.test_angle_integrated hand.test_angle_zone_preview hand.test_angle_zones hand.test_angle_decisions hand.test_runtime hand.test_retained_zones test_angle_zones hand.test_angle_performance
python3 -m hand.benchmark_angle_runtime --iterations 300
env OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 python3 -m hand.benchmark_angle_runtime --iterations 300 --opencv-threads 1
```

Windows 11 / Python 3.12.10 / NumPy 2.5.4 / OpenCV 5.0.0, 기본 OpenCV 8스레드,
BLAS 환경변수 미설정. 워밍업 20회 + 측정 300회. 변경 전 마스크 생성 경로를 재현한
독립 참조 함수와 변경 후 코드를 비교했다. 합성 모델 출력을 사용한 마이크로벤치마크이며
IMX500 추론·실제 카메라 이동·동시 웹 부하·Pi FPS를 측정한 것이 아니다.

| 처리 | 평균 ms | P95 ms |
| --- | ---: | ---: |
| 기존 보간+마스크+색상 캐시 미스 참조 | 12.4750 | 21.9779 |
| 변경 후 보간+판정 마스크 | 0.2784 | 0.6128 |
| 변경 후 보간+판정 마스크+지연 색상 생성 | 1.2793 | 2.4115 |
| 동일 프레임 JPEG 반복 압축 참조 | 1.3241 | 2.0949 |
| 동일 프레임 JPEG 재사용 | 0.0003 | 0.0005 |

스레드 비교도 300회씩 수행했다. 기본/OpenCV만 1/BLAS만 1/둘 다 1에서 손 1개 복원
평균은 각각 0.7408/0.6130/0.4497/0.3958ms, 손 4개는
0.8116/1.0206/1.0929/0.6524ms였다. 실행 간 변동과 상반된 결과가 있으므로
스레드 수를 확정하지 않았다. 현재 PC에는 threadpoolctl이 없어 실제 BLAS 활성 수는
미확인이다(OpenBLAS 빌드 MAX_THREADS=24와 구별).

기존 107개 회귀 테스트와 추가 9개 테스트, 총 116개를 검증한다. 추가 검증은
325개 각도(9개 보정점 포함)의 판정 마스크·색상 마스크 픽셀 동등성, 이동/정지·손 개수별
전체 관제 영상 동등성, 지연 캐시 스냅샷 수명, JPEG 동시 호출 재사용/실패 재시도,
무시청자 관제 생략, 5초 로그 경로와 스레드 기본값 보존을 포함한다.
기존 7,381개 반 도 단위 보간·polygon 안전 검증도 유지한다.

## 2단계 현재 실행 정책 (아래 1단계 통합 시험 설명보다 우선)

`imx500_angle_integrated_320`은 기본 시험 모드만 지원한다. MQTT 상태를 포함한
모든 발행은 `TrialMQTTClient`의 로컬 메모리(최근 100건)에만 기록한다.
브로커 접속, 실제 MQTT 운영 메시지, 롤러 명령은 발생하지 않는다.
Pi C에서 이 시험을 online으로 보지 않는 것이 의도한 동작이다.

수정 파일: `angle_zone_runtime.py`, `hand_mqtt_runtime.py`,
`imx500_angle_integrated_320.py`, `test_angle_integrated.py`,
신규 `test_angle_decisions.py`, 이 문서. 모델, Confidence, 보정값,
마스크 복원·캐싱, 포트 8000/8001은 유지한다.

### 판정과 전환 차단

- 모든 손의 합집합 마스크로 `inner > middle > visible > none`을 결정한다.
  `zone`은 현재 프레임, `signal.inner`는 유효한 위험 2프레임 연속 확정이다.
  `signal.middle`은 현재 경고구역 겹침이며 여러 손이 있으면 두 signal이 모두 참일 수 있다.
- 이전 `archive/hand_video_mqtt.py`의 위험 2프레임 조건을 복원했다.
  현 테이프 통합 경로는 겹침 즉시 signal을 보냈으므로 이 차이를 명시하며,
  테이프 경로의 기본 동작은 유지한다.
- `AngleDecisionRuntime`은 동일 각도·보정 설정에서 정지 관측 5프레임과
  1초 경과를 모두 요구한다. 정지 관측보다 오래된 추론으로 안정화를 통과할 수 없다.
- 위 조건은 지령 안정화일 뿐이다. 매 판정에 `alignment_check(frame, motion, zones)`의
  독립적인 현재 물리 정합 증거가 필요하다. 기본 검증기는 없으며 CLI에서 우회할 수 없다.
  따라서 현재 Pi 실행은 Candidate를 보여주고 실제 판정은 차단한다.
  검증기를 주입하는 인터페이스는 장비 없는 합성 시험에서만 검증했다.
- 이동, 각도 오류·1초 만료, 구역 오류, 추론 오류·중단·2초 만료,
  중복/역순 프레임은 판정과 위험 연속 횟수를 폐기한다. 이동 중 예상 구역과
  Candidate는 표시하며, 후처리 중 각도가 바뀐 프레임의 Candidate는 비운다.
- 송신 직전과 heartbeat 때에도 각도 파일 유효성을 검사한다. 무효화 시
  대기 데이터를 폐기하고 online이었다면 즉시 offline 처리한다.
  재연결에는 이전 판정을 재사용하지 않고 새 추론을 요구한다.

### 통신 계약 및 Pi C 확인

데이터 `stillsafe/hand`: QoS 0, retain false, 변경 즉시/동일 상태 1초 heartbeat.
같은 zone에서 signal만 확정되어도 즉시 발행한다. seq는 발행 성공마다 증가하고
ts는 판정 갱신 시 Unix 시각을 쓴다. heartbeat가 측정 ts를 새로 만들지 않는다.
상태/LWT `stillsafe/status/hand`: online/offline 문자열, QoS 1, retain true.
기존 `common/messages.py` 스키마는 변경하지 않았다. 아래는 Mock 송신 예시다.

```json
{"v":1,"seq":1,"ts":1796600000.1,"zone":"inner","signal":{"inner":true,"middle":true},"hands":2,"danger_pixels":4,"warning_pixels":3}
```

`central/core.py`는 offline 즉시 또는 정상 수신 간격 3초 초과 시
`device_error`로 판단하고, `central/rules.py`는 이를 3단계 정지로 처리한다.
기존 중앙 테스트 30개와 규칙 테스트 65개로 확인했다. 단, Pi C는 ts의
실제 나이와 seq의 순서를 검사하지 않고 수신 시각으로만 freshness를 판단한다.
실제 브로커·장치에서 지연/재접속과 물리 정합 검증을 완료하지 않았으므로
운영 전환은 차단한다. Pi C/B/ESP32 코드는 수정하지 않았다.

### Pi 시험 명령과 검증

저장소 루트에서 실행한다. 첫 명령은 카메라 없이 Mock MQTT만 사용한다.

```bash
python3 -m unittest hand.test_angle_decisions hand.test_angle_integrated hand.test_angle_zone_preview hand.test_angle_zones hand.test_runtime hand.test_retained_zones test_angle_zones
python3 -m central.test_core
python3 -m central.rules
python3 -u -m hand.imx500_angle_integrated_320 --test-mode --conf 0.7
```

기존 96개 테스트 중 보정값 기대치가 이전 값인 테스트 1개의 기대치만
현재 보정 `(-35,100,30,0,10,-25,0)`에 맞췄다. 실제 보정값은 수정하지 않았다.
검증 결과: 기존 96개 + 신규 11개 = 107개 통과, 중앙 30개와 규칙 65개 통과.
하단의 1단계 수치·설명은 당시 기록이다. systemd, 서비스, Commit/Push 변경은 없다.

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
- 파일은 매번 stat으로 변경 여부를 확인하고, 변경된 파일만 열어 JSON을 해석한다.
  캐시를 사용해도 매 호출마다 timestamp 신선도를 검사한다. 보간은 Pan/Tilt 또는
  보정 설정이 바뀔 때 수행하며, 오류 후 복구 시에도 다시 검증한다.
- 보간 좌표는 보존한다. 렌더링에서 폴리곤과 선분을 화면 경계에 교차 클리핑한다.
  화면 밖 꼭짓점을 각각 가장자리로 강제 이동시키지 않는다.
- 모든 설치 보정은 `hand/angle_zones.py`의 설정과 `adjust_zone_polygons()`에서 관리한다.
  미리보기와 판정은 `corrected_zones()`로 원본 및 보정 후 도형을 검증한다.
  JSON과 원본 보간 좌표는 변경하지 않으며, 원본 좌표에 한 번만 보정한다.
  설정을 수정한 뒤 프로세스를 재시작한다. 단위는 원본 영상 픽셀이다.

  ```python
  ZONE_Y_OFFSET = -30
  INNER_BACK_EXTRA = 100
  INNER_LEFT_EXTRA = 30
  INNER_RIGHT_EXTRA = 0
  MIDDLE_FRONT_EXTRA = 25
  BOUNDARY_LEFT_OFFSET = -25
  BOUNDARY_RIGHT_OFFSET = 0
  ```

  뒤쪽/앞쪽 확장은 기존 공유 변의 법선 방향, 좌우 확장은 화면 X 방향이다.
  경계 보정은 기존 확장 후 공유 끝점의 Y에 적용한다. 왼쪽은
  `inner[2] == middle[3]`를 25px 위로, 오른쪽은 `inner[1] == middle[0]`를 유지한다.
  오른쪽 확장은 기존 별도 보정이 없어 0으로 명시했다.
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

## 각도 기반 통합 시험 및 성능 확인 (2026-12-07)

카메라를 사용하는 프로세스는 한 번에 하나만 실행한다. 저장소 루트의 Pi 환경에서:

```bash
python3 -m unittest hand.test_angle_integrated hand.test_angle_zone_preview hand.test_angle_zones hand.test_runtime hand.test_retained_zones test_angle_zones
python3 -u -m hand.imx500_angle_integrated_320 --test-mode --conf 0.7 2>&1 | tee /tmp/angle-zone-perf.log
```

기본 Confidence는 `CONF = 0.7` 한 곳에서 관리하며 `--conf`로 변경한다.
0.7은 실기 미탐 검증을 위한 후보값이며, 실제 미탐 확인 후 운영값을 확정한다.
손 마스크는 320×320에서 개별 복원·박스 crop·합집합을 만든 뒤 최종 마스크만
640×480으로 한 번 확대한다. 손이 없으면 복원과 확대를 생략하며 탐지 개수를 제한하지 않는다.

별도 터미널에서 기존 `python3 -m hand.camera_tilt`로 키보드/MQTT 지령을 조작한다.
시작 시 중앙 이동과 종료 시 중앙 복귀가 수행된다. 원본 영상은 8000, 관제 영상은 8001이다.
이 통합 시험도 물리 정합 미검증 상태이며 MQTT 판정은 항상 offline이다. Pi C 연결,
systemd 등록, 서비스 재시작은 이 작업 범위에 포함하지 않는다.

기존에는 매 추론 프레임마다 좌표 보간·검증·보정·클리핑·마스크 생성을 수행했다.
현재는 `(지령 각도, 영상 shape, 보정 설정)`이 같으면 좌표·판정 마스크·관제 색상
마스크를 재사용한다. Candidate는 매 프레임 지우고 현재 손 마스크로 계산한다.
만료/입력 오류/영상 크기 오류/잘못된 손 마스크/추론 중단은 캐시를 무효화한다.
이동→정지 상태만 바뀌면 같은 각도의 마스크를 재사용한다.

이동 중에는 예상 구역과 로컬 Candidate를 확인할 수 있다. 손 마스크 복원 전후 모터
상태를 재확인해 달라졌다면 최신 예상 구역을 표시하고 해당 프레임의 Candidate는 비운다.
이는 실측 서보 각도가 아니며, 예상 구역을 안전 확정이나 MQTT 판정으로 사용하지 않는다.
기존 모터 제어기의 안정화 상태 발행 정책은 유지하며 판정 측에 추가 대기를 넣지 않았다.

관제 합성은 캐시된 색상 영상에 addWeighted를 한 번 수행하고 cv2.copyTo로 구역만
복사한다. 이전의 매 프레임 np.full_like 두 번과 Boolean gather/scatter를 제거했다.
판정/관제 스레드 및 최신 패킷 방식은 유지하고, 다음 관제 생성 시각은 생성 시작 시각을
기준으로 정한다. 카메라 요청 해제 후에도 영상이 유효하도록 하는 수신 복사는 유지했다.

기존 CAMERA/PERF/HAND/JPEG/STAGE 로그에 CACHE 적중률, 보간·보정·검증 및
마스크·색상 마스크 생성(캐시 미스), 모터 읽기, 순수 교차 판정, 관제 생성 P95를 추가했다.
기존 `위험 판정` 시간에는 모터 재검사 등이 포함되며 `overlap only`가 순수 교차 판정이다.
단계별 평균/P95와 캐시 적중률을 함께 확인한다. JPEG 시간은 뷰어 접속 시에만 측정된다.
카메라 수신/AI 출력 포함/판정 FPS는 서로 다른 지표다.

Windows PC의 640×480 고정 각도 마이크로벤치마크(워밍업 20회, 측정 300회):

| 처리 | 평균 ms | P95 ms |
| --- | ---: | ---: |
| 현재 보정으로 매번 마스크·색상 영상 재생성 | 7.6231 | 11.2485 |
| 동일 각도 캐시 재사용 | 0.0005 | 0.0006 |
| 기존 관제 합성 방식 | 13.0442 | 15.7786 |
| 캐시 색상 영상으로 관제 합성 | 0.2471 | 0.5495 |

이 수치는 PC의 해당 단계 비용이며 Pi의 실제 FPS나 전체 파이프라인 전후 측정치가 아니다.
고정 각도 재생성 비교는 기존 배포 버전이 아닌 현재 보정과 색상 영상을 강제로 매번 재생성한
경우다. 관제 합성은 동일 영상/마스크로 비교했으며 전체 출력 픽셀이 일치했다.
Pi에서는 고정 각도, 연속 이동, 이동 후 정지를 각각 충분히 유지하며 5초 로그를 비교하고,
뷰어 미접속/원본만/관제만/두 화면 접속 조건도 나누어 15 FPS 회복 여부를 확인해야 한다.

관련 테스트 92개 통과. 보정 전후 0.5도 간격 7,381개 각도 조합, 9개 기준점,
중간 보간점, 공유 경계 Y=-25, 캐시 재사용/갱신/무효화, 이동/정지, 미리보기와 판정
좌표·마스크 일치, MQTT 판정 송신 차단, 테이프 로직 회귀를 확인했다.
기존 테이프 테스트의 오래된 기대값 2개(threshold 0.5, buffer_count 2)는 변경하지 않은
실행 코드의 기존 값(threshold 0.7, buffer_count 4)에 맞췄다.
촬영 자료 `hand/20261207_095929/`는 기존 로컬 미추적 자료이며 삭제하지 않았다.
