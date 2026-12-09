# 각도 기반 위험구역 미리보기와 좌표 보정

## 보정용 원본 촬영

현장에서 롤러 구동 전원과 제어 연결을 물리적으로 분리한 상태에서 진행한다. 원본 영상의 8000 포트를 제공하는 카메라 프로세스가 필요하다. 마운트 제어 서비스와 촬영 도구가 동시에 서보를 제어하지 않도록 한다. 운영·시험 실행 조건은 [Pi A 운영 문서](ANGLE_OPERATION.md)에 있다.

```bash
python3 -m hand.tools.capture_angle_grid
```

도구는 pan과 tilt의 9개 조합을 지그재그 순으로 방문한다. 각 자세에서 안정화 대기 후 JPEG와 촬영 목록 `angle_zones.json`을 `hand/calibration/<촬영 시각>/`에 쓴다. 각도는 서보에 보낸 지령이다. 설치 위치나 촬영 자세가 바뀌면 같은 꼭짓점이 실제로 같은 물리 위치를 나타내는지 확인한다.

## HTML에서 좌표 편집

저장소 루트에서 `python3 -m http.server 8080`을 사용하면 `http://localhost:8080/hand/tools/angle_calibration.html`에서 편집기를 열 수 있다. 촬영 목록의 URL을 지정하고, 원본 이미지에서 위험·경고구역의 꼭짓점 1~4를 모든 자세에서 일관되게 지정한다. 픽셀 원점은 이미지의 왼쪽 위이고 화면 밖 좌표는 여백에서 지정할 수 있다.

편집기는 초안 JSON과 18개 구역을 확인한 완료 JSON을 브라우저 다운로드로 저장한다. 운영용 기본 경로는 `hand/config/angle_zones_calibrated.json`이다. 적용 전에 아래 미리보기의 `--calibration`으로 후보 파일을 전달해 결과를 확인할 수 있다. 런타임은 볼록성, 꼭짓점 방향, 구역 사이 공유 경계와 메타데이터를 검사한다.

## 독립 미리보기

```bash
python3 -m hand.tools.angle_zone_preview
python3 -m hand.angle_zone_preview
python3 -m hand.tools.angle_zone_preview --image <원본-JPEG> --pan 30 --tilt 135
```

첫 두 명령은 같은 도구를 시작한다. 기본 포트는 8002다. 카메라 모드에는 Picamera2가 필요하고 이미지 모드는 원본 640×480 JPEG를 사용한다. `--pan`·`--tilt`는 이미지 모드에서 한 쌍으로 지정할 수 있다. 생략하면 `--motion-file` 또는 기본 `hand/camera_motion.json`에서 지령을 읽는다. 같은 카메라를 사용하는 다른 실행기와 동시에 카메라 모드를 시작하지 않는다.

보정 각도의 꼭짓점은 원, 보간 위치는 십자 표식으로 표시한다. 이동 중에는 점선 경계만 그린다. 이 도구는 마운트 상태와 구역을 시각화하며 MQTT 판정은 [각도 실행기](../README.md)에서 수행한다.
