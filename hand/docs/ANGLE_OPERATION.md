# Pi A 운영 판정 및 배포

2026-12-08 갱신. 기존 systemd의 `--operational`, Pi C/MCU 및 MQTT 규격을 유지한다. 물리 정렬 미확인은 안전 해제 차단 조건이며 확정 위험 송신의 차단 조건이 아니다. 별도 시연 서비스·브로커·수동 카메라 실행은 추가하지 않는다.

## 판정 동작

모든 송신에는 유효한 각도·구역, 신선한 정지 Motion(1초 이내), 추론 나이 2초 미만, 동일 자세 최소 1초와 새로운 추론 5프레임이 필요하다. 이동·후처리 중 자세 변경·누락·잘못된 구역·추론 중단·중복/역순 프레임은 판정을 무효화한다. 이동 후 같은 지령각으로 돌아와도 다시 안정화한다. 내부 위험은 기존처럼 2프레임 연속 교차로 확정한다.

| 물리 정렬 증거 | 후보/확정 상태 | Pi A 동작 |
| --- | --- | --- |
| 없음 / False / 숫자 1 / 예외 | 내부 위험 2프레임 확정 | 기존 zone=inner, signal.inner=true 송신 |
| 동일 | 경고 띠 교차, 내부 위험 없음 | signal.middle=true 추가. 이전 inner가 있으면 유지 |
| 동일 | 내부 위험 첫 프레임(미확정) | 기존 확정 신호만 유지. 없으면 데이터 차단·offline. 새 경고로 낮추지 않음 |
| 동일 | none / visible (교차 없음) | 기존 확정 신호 유지. 없으면 데이터 차단·offline. SAFE·위험 해제 패킷 없음 |
| 현재 프레임에서 정확한 Python True | 유효한 후보 | 기존 판정·2프레임 확정 및 안전 해제 동작 유지 |
| 무효 Motion/추론/구역 또는 안정화 중 | 모든 후보 | 데이터 차단·offline |

초기·재접속은 offline이며 유효 데이터 송신 성공 후에만 online이다. 이후 무효화 시 offline을 즉시 발행한다. 단절은 기존 LWT와 Pi C 데이터 timeout으로 처리한다. 송신 스레드는 추론 나이와 최신 정지 Motion 일치를 재확인한다. 정렬 검증 실패 자체는 진행 중인 위험 교차의 연속 횟수를 지우지 않는다. 교차가 사라지거나 이동·시간·구역 게이트가 무효화되면 횟수를 초기화한다. 잘못된 검증기 모듈 설정은 기존처럼 시작 오류다.

확정 신호 유지는 새롭고 유효한 정지 추론마다만 갱신한다. zone은 유지 신호의 최고 단계(inner 우선), signal은 해제되지 않은 확정 신호, hands/교차 pixels는 현재 프레임 값이다. 따라서 inner 신호가 true인데 danger_pixels가 0일 수 있다. Pi C는 pixels나 zone으로 재가동을 판단하지 않으므로 규격 호환이다. 현재 교차가 사라져도 정렬 검증 전에는 위험 해제 근거가 되지 않는다. 이동·자세 변경·실제 추론 만료·잘못된 구역 등에는 유지 신호도 폐기하고 재안정화한다. MQTT 재접속에서는 송신 캐시를 폐기하고 새로운 프레임을 요구하지만, 같은 유효 자세의 미해제 위험은 새 프레임에서 다시 전달할 수 있다.

새 추론을 기다리는 1초 timeout 자체는 판정 만료가 아니다. 마지막 출력으로부터 2초 미만이고 현재 Motion이 유효한 동일 정지 자세일 때는 기다린다. 송신 스레드는 이 동안에도 원래 observed_at의 2초 만료와 Motion을 검사한다. 2초 이상 또는 Motion 오류/이동이면 즉시 무효화한다.

## 관제와 제어 의미

로그의 candidate는 각도 보간과 손 마스크 교차의 원시 후보이며 이동 중에도 계산될 수 있다. result와 signal만 송신 게이트를 통과한 결과다. PHYSICAL ALIGNMENT UNVERIFIED / HAZARD ONLY는 정렬 미확인 중 양성 위험 송신, CLEARANCE BLOCKED는 안전 해제 차단을 뜻한다. 물리 정렬 승인이나 설비 안전 인증을 의미하지 않는다.

8001 배너는 기존 CANDIDATE DANGER/WARNING/SAFE/UNAVAILABLE 표시를 유지한다. 정렬 미확인·손 없음은 기존 확정 신호가 있으면 DANGER/WARNING, 없으면 UNAVAILABLE이며 SAFE가 되지 않는다. 원시 후보와 현재 교차는 로그의 candidate/pixels에서 확인한다. 8000 원본, 8001 관제, 마스크 색상·좌표·카메라 설정·틸트는 유지한다.

Pi C는 기존대로 inner 신호를 3단계 hand_inner, middle만 true면 2단계 hand_middle로 해석한다. offline은 3단계 device_error다. 이 상태들에서는 재가동을 차단하며 Pi A가 해제·재가동 명령을 발행하지 않는다. online은 유효 위험 데이터를 송신 중이라는 뜻도 포함하므로 정렬 완료로 읽으면 안 된다.

### 1584649 반복 전환 원인과 호환성 한계

기존 경로는 `AngleDecisionRuntime.evaluate()`가 정렬 미확인 none/visible·미확정 inner에서 None을 반환 → 실행기가 `HandMQTT.invalidate()` 호출 → 연결이 유지돼도 retained offline 발행 → 다음 확정 위험 publish 성공 직후 online 발행이다. 또 `CameraWorker.next_result()`의 1초 대기 timeout을 실행기가 즉시 추론 중단으로 취급하여 2초 만료 정책보다 일찍 offline과 안정화 초기화를 유발했다. 합성 프레임과 Mock MQTT로 재현한 소프트웨어 경로이며, 현장 네트워크 단절·client ID 중복 여부는 Pi A/브로커 로그 없이 단정하지 않는다.

`HandMQTT.connected`는 MQTT 연결, `latest`/validity_check/관측 나이는 데이터 유효성, `online`은 Pi C가 사용할 데이터의 가용 상태다. 기존 계약에서는 status에 생존과 판정 가용성이 함께 표현된다. `central/core.py:on_message()`는 offline을 별도 집합에 보관하며 데이터가 와도 제거하지 않는다. online 수신이 있어야 해제된다. `_check_devices()`는 offline이 아니면서 정상 스키마 데이터 수신이 3초 이내일 때만 장치를 정상으로 본다. online만으로 데이터 timeout이 갱신되지는 않는다. `central/rules.py`는 장치 이상을 inner/fall보다 우선한 3단계 device_error로 처리하고 재가동을 거부한다. 따라서 연결만 보고 online을 유지하면 이전 SAFE가 최대 3초간 유효할 수 있어 그렇게 변경하지 않았다.

완전한 연결/생존/판정 유효성 분리에는 Pi C 계약 확장이 필요하므로 이번 범위에서는 하지 않는다. 초기 무위험·정렬 미확인, 이동, 추론 만료, 잘못된 Motion/구역은 계속 offline/device_error다. 최초 확정 위험 이후의 교차 소멸·검출 흔들림은 신선한 유효 프레임에서 확정 신호를 유지하므로 online/offline 반복을 만들지 않는다. inner 이후 middle만 관측해도 inner는 유지하고 middle 신호를 추가한다. 위험 등급 감소·SAFE·정상 재가동에는 검증된 정렬 판정이 필요하다.

## 기존 MQTT 계약

- 브로커 192.168.10.10:1883, client ID stillsafe-hand-ycw2644 유지.
- 데이터 stillsafe/hand: v/seq/ts/zone/signal/hands/danger_pixels/warning_pixels, QoS 0, retain false.
- 상태 stillsafe/status/hand: online/offline, QoS 1, retain true. LWT offline.
- heartbeat 1초, 추론 유효기간 2초 미만. 재접속 시 과거 데이터 폐기.
- Pi C·MCU, 모델, 보정 JSON, 보간/보정값, PWM, 웹 스트리밍 구현은 수정하지 않았다.

기존 격리 시연 전용 --test-broker, --confirm-physical-isolation, CommandAngleTestRuntime, BenchHandMQTT는 제거했다. 기존 PC 검증용 로컬 기본 모드는 보존하지만 배포에는 사용하지 않는다. 기존 서비스의 --operational을 그대로 쓴다.

## 배포: 기존 systemd 유지

기존 서비스가 각도 실행기를 --operational --conf 0.75 --opencv-threads 1로 실행하는 현재 설치를 전제로 한다. 설치된 Python 경로·WorkingDirectory·환경 변수·인수는 변경하지 않는다. 유지보수와 실기 검증 중에는 롤러 구동 에너지를 물리적으로 격리한다.

개발 PC PowerShell에서 패치를 전달한다. SSH 사용자는 실제 값으로 교체한다. 커밋·push는 하지 않는다.

```powershell
git diff --binary --output="$env:TEMP/pi-a-operational.patch" -- hand/imx500_angle_integrated_320.py hand/runtime/angle_zone_runtime.py hand/runtime/hand_mqtt_runtime.py hand/tests/test_angle_decisions.py hand/tests/test_angle_integrated.py hand/tests/test_angle_operational.py hand/README.md hand/docs/ANGLE_OPERATION.md
scp "$env:TEMP/pi-a-operational.patch" <Pi-A-SSH사용자>@192.168.10.11:/tmp/pi-a-operational.patch
```

Pi A SSH에서 기존 설정과 적용 가능 여부를 확인한다.

```sh
systemctl cat stillsafe-hand stillsafe-tilt
systemctl show stillsafe-hand -p ExecStart -p WorkingDirectory -p DropInPaths
systemctl is-enabled stillsafe-hand stillsafe-tilt
pi_a_repo=$(systemctl show stillsafe-hand -p WorkingDirectory --value)
cd "$pi_a_repo"
git status --short
git apply --check /tmp/pi-a-operational.patch
```

검사 실패 시 적용하지 않는다. Pi A의 별도 수정은 먼저 확인하여 보존한다. 검사 성공 후 아래를 실행하고 출력된 백업 경로를 보관한다.

```sh
pi_a_backup=$(mktemp /tmp/pi-a-hand-before.XXXXXX.tar)
tar -cf "$pi_a_backup" hand/imx500_angle_integrated_320.py hand/runtime/angle_zone_runtime.py hand/runtime/hand_mqtt_runtime.py hand/tests/test_angle_decisions.py hand/tests/test_angle_integrated.py hand/tests/test_angle_operational.py hand/README.md hand/docs/ANGLE_OPERATION.md
printf 'Backup: %s\n' "$pi_a_backup"
sudo systemctl stop stillsafe-hand
git apply /tmp/pi-a-operational.patch
python3 -m unittest hand.tests.test_angle_integrated hand.tests.test_angle_zone_preview hand.tests.test_angle_zones hand.tests.test_angle_decisions hand.tests.test_runtime hand.tests.test_retained_zones test_angle_zones hand.tests.test_angle_performance hand.tests.test_angle_operational
```

적용·테스트 성공 후:

```sh
sudo systemctl restart stillsafe-hand
systemctl is-active stillsafe-hand stillsafe-tilt
systemctl show stillsafe-hand -p ExecStart
sudo journalctl -u stillsafe-hand -n 100 --no-pager
```

유닛 변경이 없으므로 daemon-reload와 새 drop-in은 필요 없다. 두 서비스는 이미 enabled이므로 전원 인가 후 기존 방식으로 자동 실행된다. 틸트가 상태 파일을 갱신하기 전에는 판정을 차단한다. 기존 MQTT 자동 재접속을 사용한다. 8000/8001과 기존 Pi C 관제 화면으로 확인한다. 운영 ExecStart에 제거한 시험 옵션이 없어야 한다.

실기 확인: 위험 모형을 inner에 넣어 안정화·2프레임 확정 후 hand_inner를 확인하고, 치우면 zone=none 및 현재 관측값 0으로 바뀌되 새 유효 정지 프레임이 계속 오면 online/signal.inner=true와 Pi C의 hand_inner를 유지하는지 확인한다. 처음 middle만 확정하면 hand_middle이며 재가동은 계속 차단되어야 한다. 이동 중 무효화·정지 후 재안정화, 추론 2초 만료, 프로세스 종료, 네트워크 단절/재접속도 확인한다. 구동 에너지 격리를 유지한 채 수행한다.

복구 시 hand를 중지하고 기록한 소스 백업을 복원한 뒤 기존 서비스를 시작한다. 이전 버전은 검증기 없이는 모든 판정을 차단한다.

```sh
sudo systemctl stop stillsafe-hand
# <기록한-백업.tar>를 실제 경로로 교체
tar -xf <기록한-백업.tar> -C "$pi_a_repo"
sudo systemctl restart stillsafe-hand
```

## 실구동 승인 조건 및 제한

정렬 검증기는 여전히 제공되지 않는다. 현재 위험 송신은 보간 후보에 근거한 정지/경고 요청이며 미탐·오정렬·실제 정지 성능을 보증하지 않는다. 정렬 미확인 중 안전 해제를 차단하므로 이 상태로 정상 재가동을 시연할 수는 없다.

실구동에는 Pi/영상/MQTT/ESP32 소프트웨어와 독립된 안전 회로가 필요하다. 위험성 평가에 따라 고정/인터록 가드, 비상정지, 안전 릴레이 또는 안전 제어기와 구동 차단부, 정지 상태 확인 및 수동 리셋을 설계·검증해야 한다. 통신·전원·프로세스 장애로 안전 기능이 상실되지 않아야 하며 전원 복구·통신 복구·리셋만으로 자동 기동하면 안 된다. 비상정지는 유지보수용 에너지 격리를 대신하지 않는다. 일반 원칙 참고: [HSE machinery safety](https://www.hse.gov.uk/work-equipment-machinery/introduction.htm), [HSE L22](https://www.hse.gov.uk/pubns/priced/l22.pdf). 현장 기준과 요구 안전 성능은 설치 책임자의 위험성 평가로 정한다.

안전 해제 전 작업대의 독립 기준점으로 현재 프레임의 정렬을 검증하는 --alignment-check MODULE:FUNCTION을 구현·승인해야 한다. 상수 True나 지령각 일치만으로 승인하지 않는다. 9점·중간각·왕복·백래시·카메라 이동·가림·조명 변화에서 최종 보정 경계의 여유와 오차를 측정한다. 감지부터 실제 롤러 정지까지 최악 지연·정지거리, 재가동 차단과 독립 인터록을 실측하고 설치 책임자가 승인한다.

현재 해제 경로 제한: `camera_motion.json`의 angles는 `Mount.angle`에서 기록한 PWM 명령값이며 stationary도 명령 종료 후 경과 시간으로 만든 상태다. 실제 자세 피드백은 없다. 보정 JSON의 confirmed 값도 현재 프레임의 정렬 증거가 아니다. 현재 원본 영상에서 보정 당시와 대응되는 작업대 고정 기준점들을 관측하고, 최종 구역 경계 오차가 설치 시 정한 여유 이내인지 검증하는 방식은 기존 alignment_check 연결점을 활용할 수 있다. 그러나 기준점의 식별·대응 데이터, 허용 오차, 가림/실패 판정과 실측 검증 결과는 제공되지 않았다. 현재 자료만으로 그런 검증기를 구현하거나 True로 대체하지 않는다.

정렬 성공과 별도로 `AngleDecisionRuntime(..., clearance_check=...)`가 독립 인터록 및 수동 리셋 승인을 확인해야 한다. 이 함수는 같은 frame/motion/zones를 받으며, 설치 시 검증한 출처에서 현재 유효한 승인만 정확히 True로 반환해야 한다. 출처·극성·유효기간·고장 시 차단 조건이 정의되어야 하고, 승인 상실이나 자세 변경 후 과거 승인을 재사용해서는 안 된다. 현 운영 실행기는 이 공급원을 연결하지 않는다. 승인 입력의 물리적 출처가 확정되기 전에는 CLI·브로커·서비스 옵션을 추가하지 않고 기본 차단을 유지한다. 독립 회로는 Pi/MQTT/MCU와 별도로 구동 허가를 차단해야 하며, 리셋·통신 복구만으로 기동해서는 안 된다. 이후에도 Pi C의 장치 정상·단계 0·ESP32 응답 및 LEVEL:0 송신 조건과 별도의 재가동 요청은 그대로 적용된다.

승인 경로의 합성 검증에서는 정렬과 인터록 승인이 모두 True일 때만 현재 신호로 해제한다. 기존 확정 inner는 위험 교차가 남아 있으면 2프레임 확정 전에도 유지한다. 단순 미검출이나 대기 시간만으로는 승인을 만들지 않는다. 현재 운영 구성에서는 승인 공급원이 없으므로 실제 해제는 계속 차단된다.

PC 회귀는 합성 영상·Mock MQTT 및 실제 Pi C 로직으로 수행한다. IMX500 실기·실제 브로커·GPIO·릴레이·전원·systemd 재부팅·판정 FPS 14.98 유지는 PC에서 확인할 수 없다. 모델/추론/좌표/캐시/JPEG 경로는 유지했으며 실제 Pi에서 PERF 로그로 재측정해야 한다. received_at은 호스트 출력 수신 시각이며 센서 노출/추론 시각을 증명하지 않는다.

## 이번 변경 검증

Windows PC에서 손 감지 회귀 140개 통과, 실제 Pi C 코드의 시나리오 31/31 및 규칙 72/72 통과, git diff --check 통과. 정렬 미확인 위험 유지·교차 소멸 후 online 유지·경고에서 위험 승격·검증된 해제·이전 SAFE 무효화·START/UNLOCK 차단·짧은 추론 대기와 실제 만료 구분·대기 중 이동 무효화·이동 후 같은 자세 재안정화·기존 토픽과 스키마를 확인했다. 325개 자세 픽셀 동등성과 7,381개 각도 보간 검사도 포함한다. 실제 네트워크 연결 및 systemd 동작을 실행한 결과는 아니다.

```sh
python3 -m central.test_core
python3 -m central.rules
python3 -m hand.tools.benchmark_angle_runtime --iterations 30 --opencv-threads 1
```

이전 PC 벤치마크는 캐시 hit 평균 0.0006ms, 구역/판정 마스크 cache miss 평균 0.2761ms이며 이번 상태 수정에서는 다시 측정하지 않았다. Pi 실기 FPS와 동등한 측정은 아니다. 이번 작업에서 실제 Pi 서비스 적용·전원/네트워크 실기 시험·커밋·push는 수행하지 않았다.
