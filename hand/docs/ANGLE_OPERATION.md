# Pi A 최종 운영 정리

## 최종 리팩토링 검증

현재 코드의 운영 안전 정책은 아래 전원 차단 MQTT 연동 시험과 이동 안전 정지 기록을 따른다. 문서 하단의 이전 적용 기록에는 과거 offline 정책과 당시 테스트 수치가 포함되어 있다. 현재 판정 불가 시에는 MQTT가 연결되어 있는 동안 강제 inner 신호와 하트비트를 유지하고, 정상 종료·실제 단절에는 기존 offline/LWT 경로를 사용한다.

현재 코드에서 각도 실행기와 미리보기는 `runtime/camera_motion.py`의 파일 세대 캐시와 `runtime/angle_zones.py`의 클리핑을 공유한다. 운영 실행기 명령, MQTT 필드와 전송 정책, 지령각 보정과 판정 조건은 기존과 같다.

Windows PC 기준 전체 회귀는 132개에서 135개가 되었으며, 기존 실패 12건과 원본 JPEG 누락 오류 9건은 두 실행에서 동일하다. 보간 좌표, 구역 마스크, 대표 관제 픽셀, 모의 MQTT 송신·상태 전환을 변경 전후로 대조했다. Pi A에서 systemd 자동 시작, 영상·각도 정합, PWM, FPS·P95, 실제 브로커·Pi C/MCU가 연결된 안전 정지 및 재가동은 별도 현장 검증이 필요하다.

## 롤러 전원 차단 MQTT 연동 시험

이 절이 아래 이전 기록의 시험 모드 설명에 우선한다. **롤러 구동 전원을 물리적으로 차단한 상태에서만** 실제 중앙 MQTT로 교차 판정을 보낸다. Pi A에서 5b05096을 시험했을 때 후처리·추론 대기·송신 시점의 지령각을 관측 당시 값과 비교하는 로직이 정상 이동을 무효화했다. 새 프레임이 교차 판정을 갱신하고 이후 지령 변경이 이를 다시 무효화할 때, 최근 `zone=none`을 보존한 채 `inner=true`가 반복될 수 있었다.

전원 차단 시험에서 수신 스레드는 추론 출력이 있는 카메라 요청의 `received_at`을 단조 시계로 기록하고, 수신 직후 읽은 Motion을 영상·출력과 함께 최신 한 건으로 넘긴다. 판정 스레드는 그 Motion으로 교차와 표시를 계산한다. 후처리·추론 대기·MQTT 검사에서 읽는 최신 Motion은 상태 및 지령 범위의 유효성 확인에 쓴다. MQTT 검사는 판정에 사용한 보정 설정과 관측 만료도 확인한다. Motion 파일은 약 100ms 주기로 갱신되는 지령값을 담으므로, 이 방식의 영상과 각도 대응은 수신 시점의 근사다. 촬영 순간의 실측 각도와 서보 응답 지연은 현장에서 검증해야 한다.

### 기준 커밋의 모든 운영 강제 위험 경로

| 진입 경로 | 이동 중 동작과 강제 정지 결과 |
| --- | --- |
| `main`: 최초 Motion 검사 | stationary가 아니거나 reason이 있으면 decision 초기화. 정상 moving은 최신 교차 telemetry를 위해 sender 무효화를 미루지만, 그 밖의 오류는 즉시 invalidate한다. |
| `AngleDecisionRuntime.evaluate` | moving이면 결과 None. 정지해도 구역·후보·추론 나이·중복/역순·자세/보정 변경·안정화 검사를 통과해야 한다. 정지 후 같은 자세 1초 + 새 추론 5프레임이 필요하다. |
| `main`: moving telemetry 분기 | `result=None`이고 유효한 moving 후보가 있으면 실제 zone/픽셀은 보내되 **signal.inner=True를 직접 지정**한다. none/visible도 위험 신호가 된다. |
| `main`: 후처리 중 Motion 변경 | 최신 각도로 구역을 다시 계산하지만 운영 판정은 무효다. 최신 상태가 유효한 moving이면 위 직접 강제 신호, 나머지는 sender.invalidate로 간다. |
| `main`: packet=None | 2초 미만 대기라도 이동·Motion 오류·자세 변경이면 무효화한다. 2초 이상이면 구역도 무효화한다. 대기로 관측 시각을 갱신하지 않는다. |
| `read_motion` / `AngleZoneTracker` 오류 | Motion 누락·형식 오류·미래/1초 초과 timestamp·unavailable, 영상 크기/마스크 오류, 각도 범위 밖·보간/보정 실패·영상 밖 구역·빈 경고 띠는 유효 관측이 될 수 없다. main의 무효화 또는 예외 종료로 연결된다. |
| `HandMQTT._run`: validity_check | 정상 stationary 관측도 송신 시 Motion이 달라지거나 stationary가 아니면 무효다. 콜백 예외도 같다. 최근 관측 필드는 보존하고 inner=True로 덮는다. Motion 복귀만으로 복원되지 않는다. |
| `HandMQTT.invalidate` → `_run` | 관측이 2초 미만이면 zone/손 수/교차 픽셀/middle은 보존하고 inner=True. 계산 실패·안정화 미충족도 이 경로로 정지한다. 새 update만 유효성을 복원한다. |
| `HandMQTT._run`: fresh=False | 시작·재접속·추론 만료·미래 시각에는 zone=inner, inner=True, 손 수/교차 픽셀=0 대체 패킷. 1초 heartbeat와 ONLINE은 유지한다. |
| 예외·종료·통신 단절 | finally에서 invalidate→close, 정상 종료 offline. 마지막 위험 패킷 도착은 보장되지 않으므로 단절은 기존 LWT/중앙 수신 timeout으로 정지한다. 재접속 시 이전 SAFE를 버린다. |

중앙은 zone보다 `signal.inner`로 `hand_inner` 위험을 결정한다. 따라서 이동 중 영상/zone은 none/visible인데 중앙은 위험인 현상은 위 정책에 따른 결과다. `camera_tilt.py`는 키/웹 이동·중앙 복귀·시작 시 moving을 Motion 파일에 기록하며 hand 위험 MQTT를 직접 발행하지 않는다. angles는 촬영 순간 실측 자세가 아닌 서보 지령값이다.

호환 `imx500_tape_integrated_320.py`는 legacy로 연결된다. legacy는 이동 자체를 inner로 직접 고정하지 않지만, 이동 중 경계/구역 미확정으로 classify=None이면 sender.invalidate로 정지한다. 추론 공백·종료와 공용 MQTT 시작/만료/재접속 경로도 적용된다. `archive/imx500_zone_overlay_320.py`, `imx500_zone_stream_320.py`도 공용 sender를 사용한다. 보관된 별도 송신기의 픽셀 기반 inner와 2프레임 신호는 실제 교차 판정이다. 이번 시험은 각도 실행기만 사용한다.

### 현장 실행과 검증

1. 롤러 **구동 전원을 물리적으로 차단하고 차단 상태를 유지**한다. 중앙이 START/UNLOCK을 보내도 롤러가 구동될 수 없음을 확인한다. 같은 카메라/MQTT client ID를 쓰는 기존 실행기·자동 실행 서비스와 중복 실행하지 않는다. 서비스의 실행 인자는 변경하지 않는다.
2. 기존 Pi C·브로커·표시를 사용하고 Pi B/MCU 정상 상태도 확인한다. 저장소 루트의 별도 터미널에서 실행한다.

```bash
python3 -m hand.camera_tilt
python3 -m hand.imx500_angle_integrated_320 --isolated-mqtt-trial --confirm-roller-power-isolated --conf 0.75 --opencv-threads 1
```

시험 옵션은 `--operational`, `--test-mode`와 병용할 수 없다. 차단 확인 인자를 빠뜨리거나 확인 인자만 지정하면 하드웨어 초기화 전에 실패한다. 확인 인자는 작업자의 현장 확인 표시이며, 물리 차단을 검출하는 하드웨어 인터록이 아니다. 기본 실행/`--test-mode`는 계속 네트워크 없는 로컬 시험이다. 부팅 서비스에 시험 인자를 저장하지 않는다.

3. `[ISOLATED MQTT TRIAL]` 및 `[HAND] isolated_mqtt_trial=True, local_trial=False, mqtt_connected=True`를 확인한다. 실제 패킷과 ONLINE도 별도 구독기로 대조한다. 콘솔 signal은 계산 결과이며 송신 직전 guard가 취소할 수 있으므로 **실제 수신 패킷이 최종 대조 대상**이다.

```bash
mosquitto_sub -h 192.168.10.10 -v -t stillsafe/hand -t stillsafe/status/hand
```

| 유효한 시험 입력 (이동·정지 공통) | zone / signal | 중앙 확인 (다른 위험 원인 없음) |
| --- | --- | --- |
| 손 없음 | none / inner=false, middle=false | hand_inner 원인 해제 |
| 손이 두 구역 밖 | visible / inner=false, middle=false | hand_inner 원인 없음 |
| 경고 띠만 교차 | middle / inner=false, middle=true | hand_middle |
| 위험구역 첫 새 추론 | inner / inner=false | 확정 전; 영상 DANGER와 구별 |
| 두 번째 연속 위험 교차 | inner / inner=true | hand_inner, 단계 3 정지 |
| 손 제거 후 재진입 | none/false → inner/false → inner/true | 새 2프레임 확정 |
| Motion/구역 오류·추론 만료 | inner=true 강제, ONLINE/heartbeat 유지 | 기존 안전 정지 |
| 실제 MQTT 단절 | LWT offline 또는 중앙 timeout | device_error 정지 |

4. 원본 :8000, 관제 :8001, 수신 seq/ts/zone/signal/픽셀 수, 콘솔 received_at/age_ms/angles/motion_changed 및 중앙 원인·MCU 송신 결과를 함께 기록한다. 정지/이동·방향 반전·중간 각도·경계·가림·여러 손을 대조한다. 중앙은 기존 유지 규칙과 다른 센서 위험 때문에 즉시 단계 0이 되지 않을 수 있다. 첫 inner 프레임도 영상에는 DANGER이므로 2프레임 확정은 signal로 확인한다.
5. 손 없음·구역 밖에서 이동, 방향 반전, 정지 전환을 반복한다. `motion_changed=True`일 때도 같은 프레임의 교차 신호가 실제 MQTT 패킷에 반영되는지 확인한다. 수신 프레임의 각도와 최신 지령각은 로그에서 대조한다. 경고 띠 신호와 연속된 두 위험 교차 프레임의 정지도 같은 조건에서 확인한다.
6. 전원을 차단한 채로 추론 2초 이상 중단, Motion 발행 중단/파일 오류/범위 밖 각도, 구역 계산 실패, 브로커 단절·재접속을 시험한다. 장애를 none으로 오인하지 않는지, 계산 장애에서는 ONLINE/정지 heartbeat가 유지되는지 확인한다. 정상 종료 offline과 비정상 종료 LWT도 구분한다. 재접속 직후에는 SAFE를 재사용하지 않아야 한다.
7. 종료 후 시험 프로세스를 끝내고 기존 운영 명령으로 복귀해 이동 중 none/visible에도 inner=true가 유지됨을 전원 차단 상태에서 재확인한다. 실제 각도/영상 동기화, 경계 오차·누락률·전체 정지 지연, 중앙/MCU 잠금·리셋·재가동 조건 검증 전에는 물리 구동을 허용하지 않는다.

시험은 기존 evaluate_trial의 교차 판정·inner 2프레임 확정과 공용 MQTT를 조합한다. 모델, Confidence 기본값 0.75, 마스크 복원, 보간/설치 보정, 필드, 데이터 QoS 0/non-retain, status QoS 1/retain, LWT, 1초 heartbeat, 2초 만료를 유지한다. false 신호가 실제 중앙에 전달되므로 **중앙이 재가동 요청을 허용할 수 있다**. CLI 인자는 이를 차단하는 장치가 아니므로 물리 차단이 필수다.

운영 `--operational`의 이동 강제 정지·정지 후 1초+5프레임·송신 직전 stationary 검사는 유지한다. 이번 시험 결과만으로 운영 안전 조건을 해제하지 않는다.

### 롤러 전원 차단 시험의 무효화 로그

| 콘솔 항목 | 해석 |
| --- | --- |
| `[HAND] invalidated=inference_wait` | `motion_invalid`는 Motion 파일·상태·범위 오류다. `inference_wait_timeout`은 마지막 프레임 수신 후 2초 이상 경과했다는 뜻이다. `no_valid_observation`은 대기에 들어가기 전부터 유효한 관측이 없었다는 뜻이다. |
| `[HAND] motion_changed=True` | 프레임에 사용한 `motion`·`angles`와 `live_motion`·`live_angles`가 달라졌다. `received_at`은 요청 수신 단조 시각, `motion_timestamp`는 Motion 파일의 벽시계 시각, `motion_sample_ms`는 요청 수신부터 Motion 읽기 완료까지의 경과 시간이다. |
| `[HAND] invalidated=postprocess` | `motion_invalid`의 `frame_motion`은 수신 시 Motion 오류, `actual`은 후처리 재확인에서 발견한 오류다. `zone_or_mask_invalid`, 만료·미래 시각, 중복·역순 추론도 이 로그에 나온다. |
| `[MQTT] decision_valid=False` | `validity_check`의 Motion 오류, 보정값 변경, 콜백 예외나 관측 만료를 확인한다. 송신이 생략된 검사 실패도 `received_at`으로 `[HAND]`의 프레임과 대조할 수 있다. |
| `[MQTT] 전송 요청 seq=…` | `observed_inner`는 관측 신호, `sent_signal`은 송신에 사용한 신호다. `decision_valid=False`에서 두 값이 다르면 송신기가 정지를 강제한 것이다. 관측이 없는 대체 패킷은 `observed_inner=None`으로 표시된다. 브로커에서 받은 메시지는 `seq`로 대조한다. |

같은 `zone`과 전체 `signal`을 연속으로 만들면 송신기는 1초 heartbeat 사이의 재송신을 생략한다. 반복 송신을 조사할 때 `seq`와 브로커 수신 기록을 대조해 실제 교차 변화, `zone`·`middle` 전환, 추론 만료, Motion 오류를 확인한다.

### PC 검증 결과

직접 관련 테스트 7개가 통과했다. 카메라 요청과 Motion의 묶음, 후처리·대기·송신 시 정상 갱신 허용, Pi A 로그의 지령각 변화, 실제 Motion 오류에 대한 정지, 연속 교차 판정과 기존 Pi C 연동을 검증했다. 카메라·브로커·릴레이 실장비 시험은 현장에서 수행한다.

전체 `hand` 테스트는 기준 5b05096의 130개에서 132개로 늘었다. 두 실행에서 실패 12건(하위 테스트 포함)과 원본 JPEG 누락 오류 9건의 목록이 동일했다.

## 2026-12-09 이동 정책 검토 및 로컬 교차 판정 시험

이번 변경은 기존 기본값인 `--test-mode`에만 교차 기반 판정 신호를 추가한다. 아래 이전 기록 중 시험 모드의 판정 비활성 설명은 이 절로 대체한다. `--operational`의 이동 강제 정지, 정지 후 1초+새 추론 5프레임, 송신 직전 Motion 검사, ONLINE/heartbeat, 만료 시 안전 정지는 유지한다. 공용 MQTT 송신기와 통신 규격은 수정하지 않았다.

시험에서는 유효한 현재 각도와 기존 보간·보정 구역을 사용해 이동·정지 모두 `none`(빈 손 마스크), `visible`(구역 밖), `middle`(경고 띠 교차), `inner`(위험구역 교차)로 판정한다. inner 우선순위와 middle 독립 신호를 유지한다. 첫 inner 프레임부터 `zone=inner`, 연속 두 번째의 새 추론에서 `signal.inner=true`다. 이동 시작·종료·각도 변경은 연속 횟수를 초기화하지 않는다. 교차 소멸, 유효하지 않은 입력, 중복·역순 추론, 2초 이상 추론 간격은 초기화한다. 시험에서는 정지 안정화 대기를 적용하지 않는다.

### 강제 inner 전체 경로

| 경로 | 강제 정지 조건과 결과 | 이번 처리 |
| --- | --- | --- |
| `imx500_angle_integrated_320.main` 이동 분기 | 유효한 moving 교차가 있어도 `sender.update(... signal.inner=True)`를 직접 호출. 후처리 중 Motion 변경 뒤 최신 상태가 moving인 경우도 이 분기에 들어감 | 운영 유지. 시험은 별도 `evaluate_trial` 결과를 로컬에만 전달 |
| `AngleDecisionRuntime.evaluate` → `result=None` → `sender.invalidate()` | 이동, Motion reason, 무효 구역·교차 후보, 추론 나이 음수/2초 이상, 자세·보정 변경 후 안정화 미충족, 중복·역순 추론. 이동 중에는 위 직접 송신 분기가 우선할 수 있음 | 운영 유지. 시험만 이동·자세·안정화 조건 제외 |
| main의 Motion 사전/사후 검사 | Motion 누락·만료·형식 오류·unavailable, 후처리 중 Motion 변경. 최신 moving 교차가 없으면 송신 무효화 | 운영 유지. 시험은 최신 Motion의 기존 구역을 재계산해 비교하고 변경 여부를 로그에 남김 |
| main의 구역/추론 검사 | 원본 크기 불일치, 각도 범위 밖·보간/보정 실패, 영상 밖/빈 구역, 손 마스크 크기·dtype 오류, 오래된 추론 출력, 추론 대기 중단·만료 | 양 모드에서 무효화. 시험도 계산 실패를 none으로 대체하지 않음 |
| `HandMQTT._run`의 `validity_check` | 운영 정상 관측도 송신 직전 Motion이 당시 값과 다르거나 stationary가 아니면 무효. 콜백 예외도 무효 | 수정 없음. 신선한 관측 필드는 보존하되 inner만 true. Motion 복귀만으로 복원 불가 |
| `HandMQTT.invalidate()` → `_run` | 위 무효화 호출은 최근 관측의 제어 유효성 취소. 신선한 관측이 있으면 zone·손 수·픽셀·middle 보존, inner=true 강제 | 수정 없음. 유효성 복원은 새 update만 가능 |
| `HandMQTT._run`의 fresh=false | 시작·재접속·추론 만료·관측 시각이 미래여서 신선한 관측이 없음 | 수정 없음. `zone=inner, signal.inner=true, hands=0`, 교차 픽셀 0인 대체 패킷. ONLINE과 1초 heartbeat 유지 |
| 예외·종료의 finally | sender가 만들어졌다면 invalidate 후 close. 실제 송신 완료를 보장하는 경로는 아니며 정상 close는 기존 offline 전송 | 수정 없음. 단절 시 기존 LWT/수신 timeout도 유지 |
| 호환 테이프/보관 실행기 | `imx500_tape_integrated_320`은 legacy로 연결. legacy의 구역 판정 실패·추론 공백·종료가 공용 sender 무효화로 연결. `archive/imx500_zone_overlay_320.py`, `imx500_zone_stream_320.py`도 공용 sender의 시작·만료·재접속 대체 패킷 영향을 받음 | 수정 없음. 이번 시험 명령으로 사용하지 않음 |

`HandMQTT.update`의 기본 `danger_pixels > 0`와 보관된 `hand_video_mqtt` 등의 2프레임 신호는 실제 교차 기반이며, 이동 자체의 강제 inner는 아니다. `camera_tilt.py`는 Motion만 발행하고 hand MQTT 신호는 발행하지 않는다. 이번 변경에서 손댄 실제 실행 경로는 각도 실행기와 그 판정 런타임뿐이다.

### 물리적으로 롤러 전원이 차단된 장비에서 확인

롤러 구동 전원의 물리적 차단을 현장에서 확인한 후 실행한다. 시험 모드는 카메라와 틸트 하드웨어를 사용하며 물리적 차단 여부를 소프트웨어로 확인하지 않는다. 같은 카메라를 사용하는 운영 프로세스와 동시에 실행하지 않는다. 기존 두 터미널에서:

```bash
python3 -m hand.camera_tilt
python3 -m hand.imx500_angle_integrated_320 --test-mode --conf 0.75 --opencv-threads 1
```

시험 MQTT는 기존 `TrialMQTTClient`의 최근 100개 로컬 메시지만 기록하고 실제 브로커 client·접속·네트워크 루프를 만들지 않는다. 콘솔의 `mqtt_connected=True`는 이 로컬 대역의 상태이며 실제 연결 증거가 아니다. `[TEST] ... NO CONTROL`과 `[HAND] ... local_trial=True`를 확인한다. 시험도 유효하지 않은 계산이나 만료에 대해서는 로컬 송신기의 기존 inner 대체 동작을 유지한다. 로컬 관측 로그의 `signal=None`은 유효한 교차 판정이 없다는 의미이며 정지 해제 신호가 아니다.

기존 관제 `http://<Pi-A-IP>:8001/`는 같은 프레임의 교차 결과로 기존 디자인·문구·색상을 사용한다. inner 첫 프레임도 기존 DANGER 표시이므로 **2프레임 확정 여부는 콘솔 signal로 확인**한다. 매 추론마다 `[HAND]`에 result=(zone, 위험 픽셀 수, 경고 픽셀 수), signal, 손 수, motion, angles, motion_changed, received_at(단조 시각), age_ms를 출력한다. 모델·confidence·보간·보정·마스크 복원은 동일하다.

1. 정지 상태에서 손 없음→구역 밖→경고 띠→위험구역 순서로 확인한다. inner 진입 첫/두 번째 추론의 signal이 false→true인지 확인한다. 손을 빼면 none/false이고 다시 진입하면 2프레임이 필요한지 확인한다.
2. 같은 손 배치에서 pan/tilt 이동·정지·방향 반전을 반복한다. 보정 9개 자세, 중간 각도, 빠른 이동, 경계와 공유 모서리, 한 픽셀 교차, 양 구역 동시 교차, 여러 손·가림·순간 미탐을 포함한다. 손 없음·구역 밖에서 이동만으로 inner가 되지 않는지 확인한다.
3. `motion_changed=True` 프레임도 시험에서는 최신 명령각으로 교차를 계산한다. 원본 :8000과 관제 :8001, 콘솔 시각을 실제 촬영 자세/주석과 대조한다. 지령각은 촬영 순간의 실측 자세가 아니므로 일치하는 합성 마스크만으로 이동 정확도를 입증하지 않는다.
4. 추론 중단/2초 만료, Motion 누락·만료, 범위 밖 각도, 구역 계산 실패에서 관측 무효화와 로컬 정지 신호를 확인한다. 정상 복귀 후 새로운 2프레임을 요구하는지 확인한다. `[PERF]`, `[MOTION]`, `[HANDS]`, `[STAGE]`로 이동 중 지연도 확인한다. 매 프레임 콘솔 출력의 부하도 포함된 측정이다.

### 운영 정책 변경 전 충족할 조건

- 현장 영상에 정답 손 마스크와 물리 위험·경고 경계를 주석하고, 정지/이동·각도·속도·손 수·가림·조명별 누락/오탐 및 경계 오차를 측정한다. 위험을 none/visible/middle로 낮추는 오류와 일시적 미탐을 별도로 집계한다. 시험 범위, 허용 오차·누락률·지연의 수치 기준을 먼저 정하고 반복 결과가 기준을 충족해야 한다.
- 촬영 시각과 실제 카메라 자세를 대응시켜 서보 지연·백래시·진동·모션 블러·후처리 중 각도 변경의 영향을 입증한다. 현재 명령각과 영상의 시간 정합이 기준을 만족하지 못하면 이동 강제 정지를 해제할 근거가 없다. 자세 피드백/동기화나 검증된 보수적 처리의 필요성을 판단한다.
- 2프레임 확정 지연, 추론 나이, MQTT/중앙/MCU 지연, 실제 정지 시간과 접근 속도를 합산해 필요한 정지 여유를 검증한다. PC 회귀나 nominal 30 FPS를 실제 최대 지연으로 간주하지 않는다.
- 추론·Motion·구역 실패/재접속에서 정지와 ONLINE/heartbeat가 보존되는지 실기 회귀한다. 이동 조건만 제거하더라도 만료·계산 실패의 정지, 중복 추론 방어, 기존 MQTT 필드·QoS·retain 계약은 보존해야 한다.
- Pi C/MCU 담당자와 현재 none/visible 복귀 및 일시적 미탐 때의 정지 잠금·재가동 승인 동작을 확인한다. 이 저장소의 현재 Pi C 시뮬레이션처럼 미탐 후 재가동 요청이 허용되는 동작을 실제 요구에 맞춰 검증해야 한다. 다른 팀원 코드나 제어 정책을 이번 시험에서 변경하지 않는다.
- 기존 회귀의 정책 불일치 기대값과 누락된 원본 사진을 해결하고, 현장 시험 결과·수치 기준 충족·담당자 검토가 갖춰진 뒤 별도 운영 변경으로 진행한다. 이번 변경은 운영 이동 정지를 해제하지 않는다.

### 이번 PC 검증 범위

추가/수정한 시험 판정·실행기 검사 8개 통과. 325개 보간 자세에서 이동/정지 교차 결과와 첫/두 번째 inner 신호가 같음을 합성 마스크로 확인했다. 이동/정지·자세 전환, clear 후 재진입, 중복·역순·미래·만료 추론, 무효 Motion/구역, 로컬 송신기의 네트워크 client 미생성 및 실패 시 정지도 검사했다. 변경 전 HEAD와 운영 실행기 13개 시나리오의 sender 호출·신호·관측 시각·관제 zone이 동일했다.

전체 hand 탐색은 125개 테스트를 실행했으며 기존 실패 12건(하위 테스트 포함), 원본 JPEG 9장 누락 오류가 남는다. 변경 전 소스·테스트를 메모리에서 로딩해 비교한 기준은 121개, 실패 14건, 사진 누락 오류 9건이다. 이번 시험 동작에 해당하는 기대값만 갱신했으며 ONLINE을 offline으로 기대하는 등 나머지 기존 정책 불일치 테스트는 변경하지 않았다. 따라서 전체 회귀 통과로 보고하지 않는다. 아래 이전 기록의 전체 통과 수치는 현재 작업 공간 결과가 아니다. 실제 Pi·카메라·서보·브로커·롤러 시험은 수행하지 않았다.

## 2026-12-09 이동 중 연결 표시 수정

추가 수정: `HandMQTT.invalidate()`와 송신 직전 Motion 검사 실패는 제어 유효성만 취소한다. 최근 관측이 원래 수신 시점부터 2초 미만이면 zone·손 수·교차 픽셀 수·middle을 보존하고 `signal.inner=true`만 강제한다. 무효화/heartbeat가 관측 시각을 갱신하지 않으며, 한번 취소한 제어 유효성은 Motion이 원래 값으로 돌아와도 복구되지 않는다. 새 `update()`가 필요하고, 운영 파이프라인은 기존 정지 후 1초+5프레임 조건을 통과해야 정상 정지 신호를 해제한다. 만료·시작·재접속처럼 보존할 관측이 없으면 아래의 기존 inner 대체 패킷을 유지한다.

이 변경은 이동 관측과 짧은 무효화 사이에서 발생하던 가짜 zone=inner 전환 및 변경 즉시 송신을 줄인다. 실제 검출 zone 변화나 2초 이상 추론 공백에 따른 대체 패킷 전환은 남는다. 기존 웹은 zone으로 제목, signal.inner로 붉은 색/“기계를 멈춰야 해요”를 정하므로 손 없음·안전 구역 제목과 정지 안내가 함께 나올 수 있다. Pi C는 이동 정지와 실제 위험 교차를 모두 hand_inner로 처리한다. ONLINE과 안전 정지를 유지하면서 이 둘의 표시까지 완전히 분리하려면 Pi C/표시 계약 변경이 필요하다. 화면 디자인·MQTT 필드·Pi C는 변경하지 않는다.

이 절은 아래 이전 기록의 **판정 불가 시 offline 처리 및 이동 중 UNAVAILABLE 표시** 설명을 대체한다. MQTT 연결 중에는 이동·안정화·각도 오류·추론 만료를 offline으로 보내지 않는다. 기존 데이터 토픽과 필드로 `signal.inner=true`를 송신해 Pi C의 단계 3 정지·재가동 차단을 유지하고, 1초 heartbeat를 계속 보낸다. 관측 자체가 없거나 만료되면 `zone=inner`, 손 수·교차 픽셀 수 0인 보수적 정지 패킷을 사용하며, 이전 SAFE는 재사용하지 않는다. 실제 단절의 LWT, Pi C 수신 timeout과 정상 종료 offline은 유지한다.

이동 중 유효한 각도·구역·추론이 있으면 기존 보간으로 현재 좌표를 갱신하고 실제 교차 zone·손 수·픽셀 수를 송신한다. 관제 영상은 같은 교차 결과의 기존 문구와 손 마스크 색상을 사용한다. 서보 명령 각도로 실제 이동 자세를 보증할 수 없으므로 이동 중에는 손 유무와 무관하게 `signal.inner=true`를 유지한다. 정지 후 기존 **1초 및 새 추론 5프레임**, inner 연속 **2프레임** 조건을 그대로 적용한다. Pi C/MCU의 정지 잠금·재가동 승인 로직과 MQTT 규격은 변경하지 않았다. Pi C에서는 판정 불가가 device_error 대신 기존 hand_inner 위험 상태로 표시된다.

이번 수정의 실장비·브로커 검증과 서비스 재시작은 수행하지 않는다. 아래 테스트 수치는 이전 작업 기록이다.

2026-12-08. 최종 역할 분담: Pi A는 손 관측·구역 판정·MQTT 송신, Pi C/MCU는 정지 잠금·재가동 승인이다. Pi C/MCU 코드는 변경하지 않았다. 이 문서는 이전 Pi A 정렬/인터록 승인 및 위험 래치 설명을 대체한다.

## 현재 판정과 상태

| 항목 | 의미 |
| --- | --- |
| `candidate` | 기존 손 마스크와 구역의 교차 결과. 이동 중에도 계산될 수 있으므로 단독으로 유효 판정이 아니다 |
| `observation`, `observation_valid` | 신선한 정지 입력, 구역 유효성, 안정화를 통과한 현재 관측값과 유효성 |
| `zone` | 현재 관측: none / visible / middle / inner. 확정 신호와 독립 |
| `signal.inner` | 유효한 inner 교차가 2프레임 연속일 때 true. 교차 소멸 시 false, 다음 검출은 다시 2프레임 필요 |
| `signal.middle` | 현재 경고 띠 교차 유무. inner와 동시에 true일 수 있음 |
| `HandMQTT.connected` | 브로커 연결 여부 |
| 기존 status online/offline | Pi C가 사용할 판정 데이터의 가용성. 현재 규격상 물리 연결/장애 종류를 완전히 표현하지 못함 |

정상 추론에서 손이 없으면 `zone=none, hands=0, danger_pixels=0, warning_pixels=0, signal={inner:false,middle:false}`를 송신하며 online을 유지한다. visible은 구역 밖 손, middle은 경고 띠 교차, inner는 위험구역 교차다. inner 첫 프레임은 zone=inner이지만 signal.inner=false이고 두 번째에 true가 된다. 손 제거 및 일시적 미탐은 현재 관측을 none으로 되돌리며 장치 장애로 처리하지 않는다. 한 픽셀이라도 inner에 남으면 zone=inner이며, 계속 교차하는 동안 확정 신호도 유지한다.

Pi A에는 재가동 승인 콜백·검증기·위험 해제 래치가 없다. `--alignment-check` 및 `--clearance-check` 옵션도 없다. signal=false는 현재 감지 결과이며 설비 안전 승인이나 재가동 명령이 아니다.

이동·각도/구역 오류·추론 만료·중복/역순 입력에서는 판정을 차단한다. 정지 후 같은 자세에서 **1초 및 새로운 추론 5프레임 모두** 충족해야 다시 송신한다. 이동 후 같은 각도로 돌아와도 재안정화한다. 기존 보간 구역은 다시 복원하며 새로 학습하거나 보정하지 않는다. 1초 수신 대기는 2초 추론 만료와 구별한다. 송신 직전에도 관측 나이와 최신 Motion을 재확인한다.

8001 관제는 같은 프레임의 유효 관측을 표시한다. CANDIDATE 문구를 제거했으며 DANGER / WARNING / NO HAZARD DETECTED / UNAVAILABLE 및 실제 손 수를 표시한다. NO HAZARD DETECTED는 재가동 승인이 아니다. 초기 안정화·이동·만료는 UNAVAILABLE이다. 영상 오버레이와 판정은 동일한 구역 마스크를 사용한다.

## 보존한 설정과 Git 비교

- 보간 최초 완료: `1d174a9` (2026-12-07), 3×3 좌표와 쌍선형 보간. 최초 구현 대비 현재 보간 본체는 동일하며, 이후 설치 보정 함수와 파일 경로 정리가 추가됐다.
- 최종 구역 보정: `c32168d`. 당시 `hand/angle_zones.py`와 현재 `hand/runtime/angle_zones.py`의 차이는 JSON 기본 경로 이동 한 줄뿐이다. 당시 JSON과 현재 `hand/config/angle_zones_calibrated.json`은 Git 비교에서 동일하다.
- 이번 작업에서는 루트/hand의 보간 모듈, JSON, 수동 좌표, 설치 보정값, 클리핑·구역 마스크·손 교차 계산을 변경하지 않았다.
- V5 YOLO11n-seg 320×320 INT8 모델 경로 유지. confidence 기본값을 요청값 **0.75**로 복원했다(이전 소스 기본값 0.7). OpenCV 기본 threads **1**.
- 카메라 640×480 RGB888, 설정 30 FPS, ROI/crop, mask 복원·합집합, 원본 8000/관제 8001, 웹 틸트, 기존 서비스 이름과 `--operational` 유지.
- 기존 브로커 `192.168.10.10:1883`, client ID, 토픽, 스키마 유지. 데이터 QoS 0/retain false, 상태 QoS 1/retain true, LWT offline, heartbeat 1초, 추론 유효기간 2초 미만.
- 시작/재접속은 offline이고 새 유효 데이터 송신 후 online이다. 정상 none에서도 데이터·heartbeat가 계속된다. 재접속·단절 때 과거 데이터 캐시를 비우며, 상태 publish enqueue 실패를 로컬 성공으로 처리하지 않고 재시도한다. enqueue 성공은 브로커 전달 보증과 구분한다.

## Pi C 담당자 전달 사항 — 실제 구동 재연결 전

| 항목 | 현재 Pi C 코드에서 확인한 동작 | 담당자에게 필요한 확인/변경 |
| --- | --- | --- |
| 신호 의미 | zone 대신 signal로 단계 판단. inner=true는 단계 3, middle만 true는 단계 2 | false를 재가동 승인으로 해석하지 말고 현재 관측으로 취급 |
| 재가동 | 신호 하강만으로 START를 전송하지 않음. 별도 스위치/MQTT 요청과 기존 조건이 맞으면 UNLOCK/START 전송 | 정지 잠금·리셋 승인·재가동 요청의 책임을 Pi C/MCU에서 유지. 새 관측이나 통신 복구가 잠금을 해제하지 않도록 확인 |
| 일시적 미탐 | 단계 3 inner 다음 none이면 단계 0으로 내려갈 수 있음. 이때 새 요청이 오면 기존 코드가 재가동을 허용할 수 있음을 회귀에서 재현 | 미탐만으로 위험 해제가 되지 않아야 한다면 Pi C/MCU에서 위험 래치와 검증된 리셋 정책 구현/검증 후 실제 구동 재연결 |
| 무효 판정/장치 연결 구분 | offline 또는 데이터 timeout을 모두 device_error로 표시 | 기존 토픽에서 연결/생존 상태와 별도로 decision_valid 및 invalid_reason(이동·안정화·만료·각도 오류 등)을 처리하는 계약 합의 필요 |
| 계약 확장 시 안전 차단 | 현재 Pi C는 추가 필드가 있어도 유효성 제어에 사용하지 않음 | decision_valid=false·만료·연결 끊김에서는 이전 정상 신호를 사용하지 않고 재가동 차단. 새 데이터나 재접속만으로 승인 복원 금지 |

현재 규격을 임의로 확장하거나 연결만 보고 online을 보내지 않았다. **손 미검출과 장애는 구분되지만, 이동/안정화 등 판정 불가와 실제 장치 장애를 Pi C 화면에서 완전히 구분하는 것은 아직 불가능하다.** 무효 상태는 기존 offline/device_error 차단을 유지한다. LWT, Pi C 데이터 timeout, MCU 잠금·통신 watchdog 코드는 그대로다.

관측/통신 실기 시험은 사용자가 명시한 대로 **롤러 구동 전원과 제어 연결이 물리적으로 분리된 상태**에서 진행해야 한다. PC 회귀에서는 실제 GPIO·시리얼·브로커·모터를 사용하지 않는다. 물리적 분리, 설치 인터록, 실제 정지 성능을 PC 결과로 확인했다고 주장하지 않는다.

## 기존 서비스와 전원 자동 실행 확인

현재 PC에는 Pi A의 설치된 systemd 유닛이나 실행 세션이 없고 저장소에도 hand/tilt 유닛 원본이 없다. 따라서 enabled 상태나 전원 복귀 동작은 확인하지 못했다. 기존 유닛을 교체하지 않으며 Pi A에서 다음을 확인한다.

```sh
systemctl cat stillsafe-hand stillsafe-tilt
systemctl show stillsafe-hand -p ExecStart -p WorkingDirectory -p Restart
systemctl show stillsafe-tilt -p ExecStart -p WorkingDirectory -p Restart
systemctl is-enabled stillsafe-hand stillsafe-tilt
```

hand는 기존 Python/WorkingDirectory에서 `-m hand.imx500_angle_integrated_320 --operational --conf 0.75 --opencv-threads 1`, tilt는 기존 `-m hand.camera_tilt`여야 한다. 이전 승인 옵션이 설치 유닛에 남아 있다면 해당 옵션만 제거해야 한다. 틸트는 기존 non-TTY 경로로 실행 가능하며 Motion 파일이 유효해질 때까지 hand는 판정을 차단한다.

실제 구동이 분리된 시험 상태에서 변경 소스를 기존 배포 경로에 반영한 뒤:

```sh
sudo systemctl enable stillsafe-hand stillsafe-tilt
sudo systemctl restart stillsafe-tilt stillsafe-hand
systemctl is-active stillsafe-hand stillsafe-tilt
journalctl -u stillsafe-hand -u stillsafe-tilt -n 100 --no-pager
```

전원 재인가 후 두 유닛 자동 실행, Motion 갱신, 8000/8001, MQTT heartbeat, 웹 틸트를 확인한다. Restart 설정/네트워크 복구 동작도 설치 유닛과 대조한다. 별도 브로커·시험 모드·실행 파일·서비스는 추가하지 않았다.

## 최종 점검표

| 발견한 문제 | 수정 파일 | 수정 전 → 후 | 해결/회귀 결과 | 실기·제약 |
| --- | --- | --- | --- | --- |
| 무위험 관측이 승인 부재로 차단 | runtime/angle_zone_runtime.py, imx500_angle_integrated_320.py | 시작 none/visible에서 offline → 안정화 뒤 현재 관측과 signal 송신 | 관측 순환·시작 none 회귀 통과 | 실카메라 미탐률 확인 |
| 위험 signal 영구 유지 및 Pi A 승인 책임 | 동일 | 콜백/래치로 해제 차단 → 현재 교차·2프레임 확정만 반영 | 제거·미탐·1픽셀 잔존 회귀 통과 | 실제 재가동 승인은 Pi C/MCU 담당, 위 연동 제약 참조 |
| 상태 송신 실패를 성공으로 기록 | runtime/hand_mqtt_runtime.py | publish rc 무시 → 실패 시 상태 재시도 | 실패/복구 Mock 회귀 통과 | 실제 브로커 전달·단절 확인 |
| 단절 후 송신 캐시 잔존 | 동일 | 단절 시 캐시 남음 → 즉시 폐기, 재접속 후 새 관측 필요 | 만료·재접속·이전 데이터 재사용 차단 통과 | 네트워크/LWT 실기 필요 |
| 소스 기본 confidence 차이 | imx500_angle_integrated_320.py | 0.7 → 0.75, OpenCV 기본 1 | 경계 confidence·실행 인수 회귀 통과 | 약 15 FPS 유지 실측 필요 |
| 관제 문구와 상태 | 동일, tests/test_angle_integrated.py | CANDIDATE/SAFE → 기존 작업 중 변경인 NO HAZARD DETECTED 보존, 관측과 표시 일치 | 관제·손 수·픽셀 회귀 통과 | 8000/8001 실제 영상 확인 |
| 이동·정지 안정화와 기존 구역 | 보간/JSON 수정 없음 | 기존 조건 그대로 | 1초+5프레임·2프레임, 같은 자세 복원, 325자세 픽셀 동일성 통과 | 모터/백래시 실측 필요 |
| 전원 자동 실행 | 문서만 정정 | enabled라고 가정 → 설치 상태 확인/enable 절차 명시 | PC에서 실행 불가 | Pi A 전원 재인가 검증 필요 |
| 유효성/연결 상태의 Pi C 표시 | 코드 우회 없음 | 무효 상태는 기존 offline 유지 | 중앙 기존 차단 규칙 회귀 통과 | Pi C 계약 확장 전 완전 분리 불가 |

최종 PC 회귀: 사용 가능한 hand/루트 테스트 **134개 통과**, 실제 Pi C 중앙 시나리오 **31/31**, 판단 규칙 **72/72**, `git diff --check` 통과. 325개 자세 픽셀 동일성과 7,381개 각도 보간 검사를 포함한다. 실제 Pi·브로커를 연결한 시험 결과는 아니다.

원래 전체 테스트 실행은 사진 테스트 한 메서드가 `hand/20261207_095929/`의 원본 9장을 찾지 못해 9개 오류로 실패한다. 134개 통과 수치는 그 메서드를 명시적으로 제외한 나머지 테스트를 실행한 결과다. 누락 사진을 합성 이미지로 대체하거나 테스트 자체를 통과/skip 처리하지 않았다. Git 이력/JSON 및 합성 마스크 픽셀 회귀와 실제 사진 검증은 구별한다.

중앙 검증은 다음 명령으로 재현한다.

```sh
python3 -m central.test_core
python3 -m central.rules
git diff --check
```

hand 전체 탐색 명령은 `python3 -m unittest discover -s hand/tests -t .`이며 위 원본 사진이 필요하다. 원본 사진을 복원한 뒤 이 명령을 다시 실행한다. 현재 작업 공간에는 루트 `test_angle_zones.py`가 없으며, 보간 테스트는 `hand/tests/test_angle_zones.py`에 있다.

2026-12-09 제출 정리 검증: 수정 전후 동일한 전체 탐색 명령에서 118개 테스트를 실행했으며, 사진 회귀 한 메서드의 원본 9장 누락 오류 9건이 동일하게 남았다. 나머지 117개는 통과했고 새 실패나 skip은 없다. 위 134개 통과 기록은 이전 검증 기록이며 이번 작업의 테스트 수와 구별한다. 하드웨어·서비스는 실행하거나 변경하지 않았다.
