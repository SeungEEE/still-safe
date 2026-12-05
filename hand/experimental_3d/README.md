# 기계 좌표계 위험구역 미리보기

기계에 고정한 위험·경고 직육면체를 pan·tilt 지령 각도에 따라 원본 영상에 연속적으로 투영한다. 빨강이 위험, 노랑이 경고이며 같은 픽셀에서는 위험을 우선한다. RGB 손 마스크 교차는 영상상 **진입 가능성**이다. 빈 교차나 볼륨이 화면 밖에 있는 상태로 실제 안전 여부를 판단할 수 없다.

이 프로그램은 이미지·동영상 파일이나 기존 원본 MJPEG를 읽는 비교 도구다. GPIO, IMX500, MQTT를 사용하지 않는다. 현재 원본 MJPEG에는 손 마스크가 없어서 라이브 비교는 구역 표시까지만 제공한다. 정지 이미지에 같은 프레임의 이진 손 마스크를 `--hand-mask`로 줄 수 있다. 입력 없이 실행하면 회색 배경과 원형 모의 손 마스크를 사용한다. `--compare-tape`의 왼쪽은 원본 MJPEG 프레임으로 기존 테이프 모듈을 다시 실행한 결과다. 실제 서비스의 관제 영상은 기존 8001 포트에서 볼 수 있다.

## 모터 상태에 따른 구역 확정과 통합 편집기

이번 검증의 권장 진입점은 **`artifacts/review.html` 한 파일**이다. 로컬 컴퓨터로 복사하여 브라우저에서 직접 연다. 영상 프레임·썸네일·스크립트가 내장되어 서버, Python, 네트워크, 카메라 연결 없이 편집할 수 있다. `review.py build`는 이 한 파일과 전체 작업 JSON을 만들며, `offline prepare`는 이제 프레임마다 HTML을 만들지 않는다. 기존 개별 HTML은 이전 실험 자료로 남겨 두었다.

고정 5장과 이동 10장을 시작·이동 전후·확정·연속 추적 실패 장면에서 우선 선택했다. 이동 영상 38.44초(961번)는 이동 종료 후 재확정 위치를 검토할 장면이다. 모든 영상 프레임에 수동 좌표를 지정할 필요는 없다.

편집기 기능:

- fixed/moving 선택, 썸네일 목록, 이전/다음·좌우키 이동, 다음 미작성 이동, 프레임 번호·시간·작성 상태.
- 프레임별 끼임선 2점, 접근 방향 시작→끝 2점, 위험·경고 다각형, 서로 떨어진 고정 구조물 다각형 여러 개, 롤러·손 제외 다각형 여러 개.
- 점 추가·드래그, 프레임별 실행 취소(Ctrl/Cmd+Z), 선택 항목 초기화, 다각형 추가·삭제, 검증 메모.
- 프레임 이동 후에도 내용 유지, 브라우저 임시 저장·복원, 전체 작업을 하나의 JSON으로 저장·불러오기.
- 이전 대표 프레임 좌표 복사는 `copied_unconfirmed`이며 현재 프레임에서 사용자가 확인해야 작성 완료가 된다. 수정도 완료 상태를 해제한다.
- 자동 결과는 점선 참고값으로 따로 저장한다. 자동 결과를 클릭해 수정하거나 사용자 확인 기준으로 간주하지 않는다. 사용자 좌표는 `user_annotation`, 자동값은 `automatic`에 분리한다.

첫 프레임에 보이는 좌표는 이전 실험의 임시 초안이다. A 끼임선과 C 접근 방향을 확인한 사실과, 모든 영역을 이번 편집기에서 작성 완료하는 것은 다르다. 이후 프레임의 사용자 좌표는 비어 있으며 자동값만 있을 수 있다. 제외 영역은 **특징점 검색에만** 적용하고 위험·경고 구역을 지우지 않는다. 폴리곤은 둘레 순서의 볼록 다각형으로 지정한다. 떨어진 왼쪽·오른쪽 기둥을 한 다각형으로 연결하지 않는다.

```bash
python3 -m hand.experimental_3d.review build

# 사용자 작업 JSON에서 명시적으로 확인한 한 프레임만 실험용 설정으로 내보내기.
# 아래는 사용자가 작성 완료한 JSON을 저장한 이후의 사용 예이며 이번 실행 명령은 아니다.
python3 -m hand.experimental_3d.review export-reference \
  --project hand/experimental_3d/artifacts/hand3d-review-project.json \
  --video moving --frame 961 \
  --annotation-output hand/experimental_3d/artifacts/user_moving_961.json \
  --manual-motion-output hand/experimental_3d/artifacts/user_moving_961_motion.json
```

내보내기는 미확정·복사 미확정·자동 결과를 거부한다. 출력은 `locked_preview`에 사용할 수 있는 사용자 기준과 여러 고정/제외 영역이며 서비스 설정을 갱신하지 않는다. 실제 원본과 기준 프레임의 해시도 다시 검사하므로 다른 영상에 좌표를 잘못 적용하지 않는다.

### 특징점 점검 결과

기존 `PlanarTracker`의 기준 특징점 중심은 주로 테이프 양 끝과 지지부 경계에 있었다. 그러나 중심만 ROI로 제한하고 ORB 패치 전체는 제한하지 않았으며, 현재 프레임 후보는 영상 전체에서 검출했다. 이동 기준 특징점 87개 중 68개의 회전 패치 범위가 ROI 위쪽을 넘고, 78개는 수동으로 넉넉하게 잡은 롤러 제외 띠와 겹쳤다. 고정 영상은 79개 중 62개가 ROI 위쪽을 넘었다. 이는 **잠재적 표면 오염**의 확인이며, 모든 흔들림이 롤러 회전 때문임을 증명하지 않는다. 제외 띠는 실제 롤러 픽셀 정답 마스크가 아니다.

`diagnose.py`는 특징점 중심·패치 범위·현재 후보·매칭/인라이어를 구분한 이미지와 JSON을 저장한다. `planar.py`에는 이전 계산을 바꾸지 않고 진단용 자료만 노출했다. `artifacts/locked/*_feature_support_audit.jpg`, `*_audit_matches_*.jpg`, `*_feature_audit.json`을 참고한다.

### 구역 고정 상태 전이

`latch.py`는 파일 I/O 없이 신선한 `moving/stationary/unavailable` 모터 상태를 먼저 소비한다.

1. 이동이면 이전 구역을 즉시 무효화하고 숨긴다. 상태 미확정·만료·프레임 간격 이상도 무효화한다.
2. 연속 정지 0.6초 동안 대기한다. 실제 진동이 반드시 0.6초에 사라진다는 가정은 하지 않는다.
3. 고정 구조물을 약 8.3Hz로 재검출하고, 연속 8개 이상·0.8초 이상·후보 좌표 범위 1.5px 이하를 만족해야 확정한다. 검출 실패는 연속 확인을 초기화하고 미확정으로 둔다. 느린 드리프트도 전체 후보 창에서 검사한다.
4. 확정한 변환/좌표를 복사해 고정한다. 확정 중에는 **새 방식의 영상 검출을 호출하지 않는다.** 롤러 회전·손 가림·영상 매칭 실패로 구역을 갱신하지 않는다. 다음 이동이나 상태 미확정에서만 무효화한다.

미래 실험 호출자는 기존 `MotionHistory`에서 프레임 시각에 해당하는 표본을 얻어 `latch.motion_state`에 전달할 수 있다. 표본 누락·미래 시각·기본 0.35초 초과는 미확정이다. 이번 작업에서는 **현재 camera_motion.json을 읽는 호출자나 서비스 연결을 추가하지 않았다.** 저장 영상에는 `manual_fixed.json`, `manual_moving.json`만 사용한다. `manual_moving.json`은 눈으로 확인한 시점 변화를 넉넉하게 덮도록 7~37초를 이동, 나머지를 정지로 둔 **수동 상태 시뮬레이션**이다. 실제 과거 모터 기록이 아니며 짧은 정지 구간도 포함한다. JSON의 구간을 수정해 다른 시나리오를 시험할 수 있다. 명시하지 않은 시간은 미확정이다.

`structure.py`는 수동 지정한 지지부 양 끝의 고정 표식만 사용한다. 기준/현재 프레임 모두 패치 전체가 허용 영역 안에 있어야 하며 롤러·손 접근 영역을 제외한다. 두 구조물의 21×21 고정 템플릿에 대해 NCC 0.95 이상과 떨어진 두 번째 후보 대비 0.05 이상 차이를 요구한다. 두 지점을 잇는 제한된 2D 유사변환만 허용한다(배율 0.85~1.2, 회전 ±12도). 템플릿이 불충분하거나 영역이 더 많으면 전체 패치를 제한한 ORB/RANSAC 유사변환을 별도로 검사하며, 양쪽 구조물의 증거가 부족하면 거부한다. 이 마스크들은 **해당 녹화의 홈 근처 정지 시점에서 수동 검토한 영역**이며 범용 롤러/손 분할기가 아니다. 다른 시점에서는 새 영역을 지정하거나 미확정으로 둬야 한다.

이 변환은 고정 표식 두 개의 2D 위치 정합이다. 원근·높이가 다른 실제 끼임선 위치를 정확히 복원하지 않는다. 모터 상태가 틀리거나 기록 없이 카메라가 움직이면 고정된 구역은 자동으로 따라가지 않는다.

```bash
python3 -m hand.experimental_3d.locked_preview --video test_videos/fixed.mkv --annotation hand/experimental_3d/saved_fixed.json --manual-motion hand/experimental_3d/manual_fixed.json --output hand/experimental_3d/artifacts/locked/fixed_latched_v2.mp4
python3 -m hand.experimental_3d.locked_preview --video test_videos/moving.mkv --annotation hand/experimental_3d/saved_moving.json --manual-motion hand/experimental_3d/manual_moving.json --baseline-log hand/experimental_3d/artifacts/moving_planar_comparison_final.jsonl --output hand/experimental_3d/artifacts/locked/moving_latched_v2.mp4
python3 -m unittest -v hand.experimental_3d.test_latch hand.experimental_3d.test_review hand.experimental_3d.test_offline hand.experimental_3d.test_experimental
```

비교 순서는 **원본(고정 구조물 검색 영역 표시) / 이전 연속 평면 추적 / 새 모터 상태 구역 고정**이다. 이전 방식에만 영상 전체 후보 검출을 계속 실행해 차이를 보여 준다. 이동 영상의 이전 결과는 같은 원본·FPS·프레임 수의 완료 로그를 검증해 재사용했다.

고정 영상은 1.44초 확정 후 33.72초까지 808프레임에서 좌표 변동 0px, 새 검출 호출 0회다. 같은 구간에서 이전 방식은 유효 결과 340프레임의 위험 꼭짓점 좌표 범위가 최대 약 160px까지 흔들렸다(프레임별 꼭짓점 범위의 대각 크기이며 실제 위치 오차가 아님). 이동 영상은 1.44초 최초 확정, 7.00초 무효화, 37초 수동 정지, 38.44초 재확정이며 두 고정 구간에서 변동은 각각 0px다. 844/1,310프레임 모두 저장·재디코딩을 통과했다. 재확정 때 고정 표식 양 끝의 대응 위치를 이미지로 확인했지만 **실제 끼임선 정답 좌표와 높이 오차는 미검증**이다. 통합 편집기의 961번 프레임에서 사용자 기준과 대조해야 한다.

## 이전 저장 영상 실험 (비교용)

`offline.py`는 로컬 일반 파일만 받으며 카메라, MJPEG, 모터 파일, MQTT 옵션이 없다. `preview.py --video`는 기존 모의 각도 투영이며 전체 영상 저장 기능이 없으므로 이번 검증에는 사용하지 않는다. 현재 `camera_motion.json`은 녹화 당시 이력이 아니므로 연결하지 않는다.

기존 `geometry.py`의 임의 관절 축·피벗·카메라 홈 회전은 상부 프레임에서 앞으로 돌출된 브래킷과 수직 하향 홈 자세를 표현할 수 있다. 그러나 기존 `scene.json`은 단일 롤러 메타데이터와 겹치는 경고 상자, `mount.json`은 가상 홈 자세를 담고 있어 해당 기계의 실측 모델이 아니다. `examples/scene_vertical_rollers.json`은 +X 롤러 가로축, +Y 작업자 쪽, +Z 위쪽, 원점은 끼임선 중앙으로 두 롤러를 위아래에 배치한 구조 예시다. `examples/mount_downward.json`은 광학 +Z가 기계 -Z로 향하는 하향 홈과 브래킷 오프셋 예시다. **400mm를 포함한 모든 치수·피벗·각도 영점·부호는 미측정 가정**이다. 롤러는 기록용이며 투영에는 위험·경고 상자만 사용한다. 기존 기본 JSON은 모의 보정 시험과의 호환을 위해 유지했다.

이번 결과는 3D 상자나 PnP로 복원하지 않고 **한 프레임에 눈으로 맞춘 임시 시각 정합**이다. 사용자는 `artifacts/confirm_geometry.png`의 A 끼임선과 C 접근 방향을 확인했다. `saved_fixed.json`, `saved_moving.json`에 그 기준선과 영상별 SHA256·기준 프레임을 기록했다. 위험 폭은 기준선 위아래 각 10px, 경고는 화면 아래로 70px의 임시 예시이며 실제 mm 폭 또는 사용자 실측값이 아니다. `geometry_confirmation`은 A/C의 확인만 뜻하며 구역 폭·추적 평면·3D의 확인을 뜻하지 않는다. 손이 보이지만 손 마스크 입력이 없으므로 구역 표시와 추적만 시험한다. 손 검출·깊이·실제 3D 진입 판정·안전 판정은 하지 않는다.

```bash
# 먼저 전체 디코딩 검사. 성공 시 코덱 조사나 변환을 하지 않는다.
python3 -m hand.experimental_3d.offline prepare --video test_videos/fixed.mkv --out-dir hand/experimental_3d/artifacts/fixed --seconds 0 5 10 20 30
python3 -m hand.experimental_3d.offline prepare --video test_videos/moving.mkv --out-dir hand/experimental_3d/artifacts/moving --seconds 0 5 10 20 30 40 50

# 결과 경로가 이미 있으면 덮어쓰지 않는다. 재실행은 새 출력 이름을 지정한다.
python3 -m hand.experimental_3d.offline render --video test_videos/fixed.mkv --annotation hand/experimental_3d/saved_fixed.json --mode fixed --compare-tape --output hand/experimental_3d/artifacts/fixed_comparison_v2.mp4
python3 -m hand.experimental_3d.offline render --video test_videos/moving.mkv --annotation hand/experimental_3d/saved_moving.json --mode planar --compare-tape --output hand/experimental_3d/artifacts/moving_planar_comparison_final.mp4
python3 -m unittest -v hand.experimental_3d.test_offline hand.experimental_3d.test_experimental
```

완료 결과는 `artifacts/fixed_comparison_v2.mp4`(844프레임), `artifacts/moving_planar_comparison_final.mp4`(1,310프레임)이며 모두 출력 전체 재디코딩을 통과했다. 이동 영상은 695프레임에서 평면 수치 기준을 통과하고 615프레임에서 구역을 숨겼다. **53.1%는 수치 기준 통과 비율이며 실제 끼임선 추적 정확도가 아니다.** 10~30초에는 500프레임 중 467프레임에서 실패했다. 자세한 변경 이유·현장 확인 항목은 `artifacts/RESULTS.txt`, 실제 실행 명령은 `artifacts/RUN_COMMANDS.txt`에 기록했다. 테스트 15개가 통과했다.

### 구역과 기준점 수정

현재는 위 통합 편집기를 사용한다. `offline prepare`는 원본 대표 이미지와 기존 호환용 템플릿 JSON만 저장한다. 과거의 `fixed_editor.html`, `moving_editor.html`, 프레임별 편집기는 이전 실험 자료다. 정확한 3D 기준점을 실측한 뒤 쓰는 기존 PnP 수동 입력 `calibrate observe --points`는 별도 기능으로 유지한다.

### 이동 영상의 평면 추적 한계

`--mode planar`는 기준 프레임의 고정 지지부/테이프 주변 좁은 영역에서 ORB 특징을 추출하고, 매 프레임을 원래 기준 프레임과 직접 매칭하여 RANSAC 호모그래피를 계산한다. 이전 호모그래피를 누적하거나 실패 후 마지막 구역을 유지하지 않는다. 평면은 기준점의 픽셀 배치를 뜻하며 카메라 3D 자세나 pan·tilt를 산출하지 않는다. 실험용 수치 기준은 고유 매칭 12개 이상, 인라이어 12개·비율 55% 이상, 기준 특징 외곽 대비 공간 분포 20% 이상, RMS 2.5px 이하 및 투영 면적·뒤집힘·발산 검사다. 이 기준을 통과해도 반복 무늬나 잘못된 평면 때문에 틀릴 수 있다. RMS는 인라이어의 잔차이며 끼임선의 실제 오차가 아니다.

추적 실패 또는 구역 화면 이탈 시 `TRACKING FAILED - ZONES HIDDEN`과 빨간 테두리를 표시하고 구역을 숨긴다. 기준 프레임과 다시 매칭되면 자동 재획득한다. **기준 평면과 높이가 다른 롤러 틈은 시차 때문에 틀릴 수 있으므로 성공 프레임도 `PLANE FIT ONLY`, `NIP HEIGHT ERROR UNKNOWN`이다.** 현재 좁은 기준 영역과 무늬 부족은 큰 시점 변화에서 실패를 유발할 수 있다. 월요일 실측 후 고정 프레임의 넓고 분산된 기준점/마커를 마련해야 한다.

비교 영상은 원본 / 기존 테이프 기하 / 새 임시 구역 순서다. 테이프 쪽은 기존 `detect_tapes`, `make_zone_masks`, `draw_zones`를 수정 없이 재사용한다. 지령 이력이 없으므로 실제 서비스의 이동·정지·잠금 상태는 재현하지 않으며 **프레임별 이미지 검출 비교**다. 고정 모드는 영상 전체에서 같은 픽셀 구역을 유지하며 흔들림을 자동 검증하지 않는다. 새 방식의 경고는 접근 방향의 유한 구역이며, 기존 테이프 위험은 선 위쪽 전체에 걸칠 수 있어 차이를 볼 수 있다.

출력 MP4는 입력 FPS의 무음 비교 영상이다. 영상에는 항상 `UNCALIBRATED` 표시가 남는다. `.jsonl`에는 프레임별 성공·실패 사유와 성공 시 호모그래피, `.report.json`에는 디코딩 프레임 수·출력 재디코딩 프레임 수·추적 통계·상태 전이가 남는다. 이는 실시간 FPS 성능 시험이 아니다. 결과는 `artifacts/`에 두고 Git에서 제외한다. 원본을 변경하지 않는다.

## PC 실행

저장소 루트에서 실행한다. Python 3, NumPy, OpenCV 4.10에서 확인했다. ArUco 옵션은 `cv2.aruco.ArucoDetector`가 있는 빌드가 필요하다. 기본 실행은 headless OpenCV에서 동작한다. `--show`에만 GUI 빌드와 디스플레이가 필요하다.

```bash
python3 -m hand.experimental_3d.preview --output /tmp/hand_3d.png
python3 -m hand.experimental_3d.preview --frames 120 --sweep-deg 15 --output /tmp/hand_3d_sweep.png

python3 -m hand.experimental_3d.preview --image /tmp/frame.png \
  --angles 61.5 135 --hand-mask /tmp/hand-mask.png --output /tmp/hand_3d_still.png
python3 -m hand.experimental_3d.preview --video /tmp/recording.mp4 \
  --sweep-deg 15 --output /tmp/hand_3d_recording.png

python3 -m hand.experimental_3d.calibrate demo --output /tmp/hand_3d_observations.json
python3 -m hand.experimental_3d.calibrate fit /tmp/hand_3d_observations.json \
  --output /tmp/hand_3d_sim_mount.json
python3 -m unittest -v hand.experimental_3d.test_experimental
```

출력 이미지는 마지막으로 처리한 프레임이다. 저장 영상에는 고정 모의 지령 또는 모의 스윕을 적용한다. 지령과 원본 영상이 동기화되지 않은 저장 영상의 오버레이는 예시다. 모의 데이터로 추정한 마운트 파일의 출처는 `simulated`로 남는다.

## Pi에서 기존 서비스와 비교

기존 영상·모터 프로세스를 그대로 실행한 상태에서 Pi A의 저장소 루트에서 아래를 실행한다. 키보드·웹 제어는 기존 경로를 사용한다. 프레임 제한 없이 실행하려면 `--frames 180`을 빼고 종료할 때 Ctrl+C를 누른다. 브라우저에서 실제 관제 화면을 따로 보려면 Pi 주소의 `http://<Pi-A-IP>:8001/`를 연다.

```bash
python3 -m hand.experimental_3d.preview \
  --mjpeg http://127.0.0.1:8000/stream.mjpg \
  --motion-file hand/camera_motion.json --compare-tape \
  --frames 180 --output /tmp/hand_3d_compare.jpg
```

모터 기록이 없거나 만료되면 `TRACKING UNAVAILABLE`을 표시한다. 유효한 지령은 있지만 최근 PnP 보정이 없으면 `PREDICTION ONLY`를 표시한다. 예시 파일로 실행하면 `UNCALIBRATED`가 표시된다. 보정 후에는 위 명령에 다음 옵션을 추가한다. ROI의 네 값은 원본 영상에서 기준점이 들어오는 영역으로 현장에서 정한다.

```bash
--scene /tmp/hand3d-field/scene.json --camera /tmp/hand3d-field/camera.json \
--mount /tmp/hand3d-field/mount.json --markers /tmp/hand3d-field/markers.json \
--roi 20 20 600 440 --marker-scale 0.75 --marker-period 1.0 --stream-delay 0.15
```

### 시각과 성능

MJPEG 계약에는 촬영 시각이 없다. 소비자는 JPEG 수신 완료 시각을 단조 시계로 기록하고 `--stream-delay`(초, 기본 0.15, 현장 미측정)를 빼 촬영 시각을 근사한다. `camera_motion.json`의 Unix 시각은 같은 Pi의 벽시계에서 단조 시계로 변환한다. 그 프레임 이전의 가장 최근 지령만 사용하며 I/O 오류, 시계 점프, 만료는 추적을 무효화한다. 이동 중에는 서보 지연, 백래시, 스트림 버퍼링으로 오차가 생길 수 있다. 원격 Pi의 모터 파일 복사본을 실시간 기준으로 사용하지 않는다.

MJPEG 읽기는 별도 스레드에서 최신 프레임 한 장을 덮어쓴다. ArUco는 정지·동일 지령이 확인된 구간에만 별도 단일 스레드에서 ROI 또는 축소 영상으로 실행한다. 이전 작업이 실행 중이면 새 작업을 제출하지 않는다. OpenCV 연산은 백그라운드에서 실행되며 CPU와 메모리는 기존 서비스와 공유한다. 마커 손실 후 마지막 보정은 기본 3초와 지령 편차 8도 한도 내에서만 사용한다. 큰 위치·회전 보정 및 큰 재투영 잔차는 거부한다.

영상 보정은 관측 시각의 예측과 PnP 관측의 차이 `Δ = T_obs · inverse(T_pred_at_capture)`를 구해서 다음 프레임의 예측에 `Δ · T_pred_now`로 합성한다. 과거 자세를 현재 영상에 그대로 적용하지 않는다. 누적 드리프트 필터나 모터의 실제 각도 기록 없이 지령을 기반으로 추정한다.

콘솔은 자세 예측, 마커 검출, PnP, 투영·마스크, 전체 미리보기 판정·오버레이 시간을 표본 수·평균·P95로 각각 보여 준다. 마지막 항목은 미리보기 프레임 처리 구간으로 영상 수신·디코딩, 테이프 비교, GUI, 기존 YOLO 추론 시간은 포함하지 않는다. Pi에서 기존 서비스와 동시에 실행한 FPS, 발열, CPU 사용량, 촬영 시각 오차, 이동·반복 정지 시 위치 오차는 현장에서 확인한다.

## 현장 좌표 설정과 보정 순서

1. **기계 기준계와 볼륨을 실측한다.** 고정 프레임에 재현 가능한 원점을 표시하고 서로 직교하는 세 축을 정의한다. 예시의 축은 정면 지령에서 영상 오른쪽 +X, 아래 +Y, 카메라가 향하는 쪽 +Z인 오른손 좌표계다. 바닥 높이와 롤러 중심 높이, 롤러 유효 가로 길이·지름, 양 끝과 축 방향, 실제 끼임점·끼임선의 3D 위치, 위험·경고 범위의 각 축 경계를 같은 원점에서 mm로 기록한다. `scene.json`의 400 mm 길이는 미측정 추정값이다. 나머지 치수와 볼륨도 예시다. `roller`와 `pinch_point_mm`는 측정 기록용이며 실제 투영에는 `danger`와 `warning`의 `min_mm/max_mm`를 사용한다. 현장 사본을 직접 갱신하고 실측 확인 후에만 `provenance`를 `measured`로 변경한다.
2. **실제 640×480 원본 영상으로 내부 파라미터를 보정한다.** 영상 크롭, 렌즈 초점 및 회전 조건을 운용과 맞춘다. `crop_xywh`는 센서 크롭 기록이다. 예시와 기존 코드의 요청 값은 `0 0 4056 3040`이며 실제 적용 크롭을 확인한다. 보드의 내부 교점 개수와 실제 칸 간격을 측정한다. 화면 가장자리까지 분포하도록 각도·거리·위치를 바꾼 이미지 15–25장을 확보한다. 도구는 8개 이상 검출된 뷰, 영상 영역·자세 커버리지 및 전체/개별 RMS를 검사한다.
3. **고정 기준점을 설치한다.** 롤러 바깥의 프레임·브래킷에 서로 다른 ID의 평평한 마커를 붙인다. 마커 자체는 평평하게 설치하고, 마커들을 예상 시야 내 서로 다른 깊이·면에 배치한다. 검은 사각형의 네 꼭짓점을 인쇄 패턴 기준 좌상→우상→우하→좌하 순으로 mm 실측해 `corners_mm`에 넣는다. 검출 프레임 하나에 비공면 기준점 6개 이상이 보여야 한다. `--points`를 쓰면 동일 순서의 `world_mm`과 원본 픽셀 `image_px` 배열을 JSON으로 제공할 수 있다. 회전 롤러 표면과 손은 기준점에서 제외한다.
4. **마운트 초기값과 지령-영상 쌍을 준비한다.** 각 모터 지령 영점과 부호를 고정하고, pan 축과 pan 영점에서의 tilt 축의 방향·축 위치, 두 축 사이 거리, 카메라 광학 중심까지의 장착 오프셋을 mm로 기록한다. 회전은 오른손 법칙이며 각도와 Rodrigues 회전벡터는 파일에서 도 단위다. `T_camera→machine = A_pan · A_tilt · T_home`이며 각 관절은 `p + R(x-p)`로 축 위치를 반영한다. 카메라 홈의 +X/+Y/+Z는 OpenCV의 오른쪽/아래/앞 방향이다. 작업자가 기존 제어로 이동하고 정지 후 각 위치마다 `capture`와 `observe`를 반복한다. 최소 9개 학습 위치에서 각 축을 20도 이상 독립적으로 변화시키고, 실제 운용 범위의 격자와 양쪽 접근 방향을 포함한다. 별도 각도 최소 3개를 검증용으로 남긴다.
5. **마운트를 적합하고 현장에서 대조한다.** 도구는 두 축의 방향과 축선, 카메라 홈 자세를 추정한다. 영점·부호를 입력에 고정하고, 축 위 피벗의 축 방향 평행이동은 관측 불가능하므로 원점에 가장 가까운 축점을 사용한다. 모델 적합 가능성, PnP 재투영 RMS, 위치·회전 RMS/P95, 조건수와 홀드아웃 오차를 보고한다. 실측 홀드아웃을 통과하지 않은 실측 모델은 `provisional`이다. 오버레이를 여러 각도에서 실측 기준과 비교하고 화면 가장자리, 양방향 이동, 정지 후 재접근, 기준점 가림, 스트림 단절도 시험한다.

```bash
mkdir -p /tmp/hand3d-field/{boards,images,train,holdout}
cp hand/experimental_3d/{scene,mount,markers}.json /tmp/hand3d-field/
mv /tmp/hand3d-field/mount.json /tmp/hand3d-field/mount-initial.json
# 보드 이미지 저장과 실측 JSON 입력 후 실행. 아래 8×6, 24mm, 크롭은 예시.
python3 -m hand.experimental_3d.calibrate intrinsics --board 8 6 --square-mm 24 \
  --crop 0 0 4056 3040 --measured /tmp/hand3d-field/boards/*.png \
  --output /tmp/hand3d-field/camera.json

# 각 정지 위치에서 ID를 바꾸고, 검증용 위치는 subset=holdout으로 저장한다.
id=01
subset=train
python3 -m hand.experimental_3d.calibrate capture \
  --mjpeg http://127.0.0.1:8000/stream.mjpg --motion-file hand/camera_motion.json \
  --image "/tmp/hand3d-field/images/$id.png" --output "/tmp/hand3d-field/images/$id.json"
python3 -m hand.experimental_3d.calibrate observe \
  --capture "/tmp/hand3d-field/images/$id.json" --camera /tmp/hand3d-field/camera.json \
  --markers /tmp/hand3d-field/markers.json --output "/tmp/hand3d-field/$subset/$id.json"

python3 -m hand.experimental_3d.calibrate fit \
  --initial /tmp/hand3d-field/mount-initial.json \
  /tmp/hand3d-field/train/*.json --holdout /tmp/hand3d-field/holdout/*.json \
  --output /tmp/hand3d-field/mount.json
```

수동 수집은 `observe --image FRAME --angles PAN TILT`를 사용한다. PnP 관측 JSON은 지령 각도, 카메라→기계 4×4 변환, 출처, RMS와 기준점 수를 담고, `capture` 경유일 때 추정 촬영 epoch·지연도 기록한다. 라이브 미리보기에는 위 명령의 `--scene/--camera/--mount/--markers` 경로를 전달한다. 센서 크롭·해상도·초점 조건을 바꾸면 내부 보정을 다시 확인한다. 프로그램은 프레임 해상도를 검사하며 센서 크롭은 MJPEG에서 조회할 수 없으므로 운용자가 대조한다.

## 현장 검증 이후 통합 지점

기존 `imx500_tape_integrated_320.py`의 단일 카메라 결과 패킷과 `restore_hand_mask` 마스크를 같은 프레임 단위로 사용한다. 카메라 메타데이터에서 실제 프레임 시각과 시계 도메인을 확인해 지령 이력과 연결하고, 가능하면 실측 관절 각도와 함께 검증한다. 미확정 시 기존 `HandMQTT.invalidate()` 경로로 보내고 신선한 유효 판정에서만 기존 스키마로 갱신한다. 현재 계약에서 `invalidate()`는 마지막 판정을 지우고 MQTT 작업자가 `stillsafe/status/hand`에 retained `offline`을 발행한다. 중앙은 offline 장치를 즉시 `device_error`로 처리한다. 별도 상태나 토픽을 추가할 필요는 없다. 현장 검증과 운영 판정 정책은 별도 통합 단계다.

왜곡이 있는 투영은 샘플링한 박스 모서리의 볼록 외곽을 사용하므로 강한 왜곡의 화면 가장자리에서 오차가 있을 수 있다. 근거리 평면을 가로지르거나 영상 대부분을 덮는 비정상 투영은 폐기한다. 현장 동작은 모의 검증과 별도로 확인한다.
