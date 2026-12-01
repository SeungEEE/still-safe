# state_tracker

ARFDNet의 추론(pred_cls)과 신체 기하 정보(geom)를 결합해 (NORMAL -> FALLING -> FALLEN)의 3단계를 판정하는 상태 머신

## FallStateTracker

개별 작업자 1명의 낙상 상태(NORMAL, FALLING, FALLEN)와 눕기 지속 시간을 관리하는 클래스

### update

#### 1. 양 프레임 모두 유효한 관절만 골라 중앙값 이동량(motion) 계산

이전 프레임과 현재 프레임 모두 유효한 관절끼리 유클리드 거리를 구해 중앙값을 motion으로 산출한다.

motion은 움직이는 정도로 보면 되고 이에 따라 motion의 값이 낮으면 움직임이 없는 것으로 봐도 된다.

현재 geom["valid"]가 참이면 현재 좌표를 다음 프레임 비교용으로 저장하고, 거짓이면 None으로 초기화한다.

geom["valid"]는 현재 프레임에서 검출된 사람의 관절 데이터가 신뢰할 수 있는 유효한 상태인지에 대한 boolean이다.

#### 2. 기하학적 누움/기립 판정

is_lying_pose: 몸통 각도(torso_deg)가 LYING_TORSO_DEG 이상이거나, 38° 이상이면서 종횡비(aspect_ratio)가 낮거나, AI가 2로 예측하며 35° 이상일 때 참이 된다.

is_settled_lying: is_lying_pose이면서 움직임(motion)이 LYING_SETTLE_MOTION(0.15) 미만으로 바닥에 가라앉은 상태다.

is_standing_pose: 몸통 각도가 STAND_TORSO_DEG 미만이고 종횡비가 STAND_ASPECT_RATIO보다 큰 직립 상태다.

#### 3단계: 3-State 상태 머신 분기

STATE_NORMAL (정상 상태)

pred_cls == 1이 trigger_streak만큼 연속되면 낙상 진행(STATE_FALLING)으로 전이하고 fall_start_ts를 기록한다.

AI가 2로 안정적 누움(is_settled_lying)을 5프레임(LYING_CONFIRM_FRAMES) 유지하거나, 움직임 없이 누운 자세(static_lying_streak)가 static_lying_frames만큼 지속되면 즉시 쓰러짐(_enter_fallen)으로 확정한다.

STATE_FALLING (낙상 진행 중)

바닥에 가라앉아 누운 상태(is_settled_lying)가 5프레임(0.5초) 연속 유지되면 _enter_fallen을 호출해 쓰러짐으로 확정한다.

완전히 일어서거나(is_standing_pose and pred_cls == 0), 상체 각도가 35° 미만인 앉은 자세가 5프레임(0.5초) 유지되면 오탐으로 보고 _reset()으로 정상 복귀한다.

STATE_FALLEN (쓰러짐 확정)

검출이 끊겨(not geom["valid"]) lost_frames가 유예 한도(lost_grace_frames)를 초과하면 _reset()으로 초기화한다.

검출이 유지되는 동안 직립 자세(is_standing_pose)가 recover_frames만큼 연속되면 스스로 일어난 것으로 판단해 _reset()으로 정상 복귀한다.

#### 4단계: 최종 출력 산출

현재 상태가 STATE_FALLEN일 때만 is_lying = True가 되며, frame_ts - fall_start_ts로 눕기 지속 시간(lying_sec)을 계산해 반환한다.