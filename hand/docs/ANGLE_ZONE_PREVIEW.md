# 각도 보정과 읽기 전용 미리보기

## 보정 데이터

[기본 JSON](../config/angle_zones_calibrated.json)은 Pan 5·30·65°와 Tilt 120·135·150°의 조합 9개를 담은 배열이다. 기준 자세는 (30°, 135°)다. 각 항목의 필드는 다음과 같다.

| 필드 | 형식과 의미 |
| --- | --- |
| `pan`, `tilt`, `image` | 지령각(°)과 촬영 JPEG 파일명. `image`는 보정 도구와 사진 회귀에 사용한다. |
| `inner`, `middle` | 각 구역의 시계 방향 꼭짓점 4개. `[x, y]`는 좌상단 원점의 640×480 원본 픽셀이며 화면 밖 좌표도 허용한다. |
| `image_width`, `image_height`, `coordinate_system` | `640`, `480`, `"original_image_pixels"` |
| `vertex_order`, `confirmed` | `corner_1`부터 `corner_4`까지의 순서, 작업자가 확인한 `inner`와 `middle`의 확정 여부 |

경고구역은 위험구역 옆의 별도 띠다. 공유 끝점은 `inner[1] == middle[0]` 및 `inner[2] == middle[3]`으로 맞춘다(0부터 시작하는 인덱스). 지령각 격자의 같은 물리 지점은 언제나 같은 번호로 지정한다. 보간기는 격자점에서 원본을 그대로 쓰고, 이웃 각도 사이에서는 `(angle - low) / (high - low)`로 축별 가중치를 구해 꼭짓점별 x와 y를 이중선형 보간한다. 외삽은 거부한다. 보간과 설치 보정 이후의 공유 경계·볼록성도 검사한다. 화면 밖 부분은 판정 마스크와 표시를 생성하는 단계에서 자른다. [보간과 설치 보정 코드](../runtime/angle_zones.py)

`hand/camera_motion.json`은 마운트의 동작 상태 `moving`, `stationary`, `unavailable`과 지령각을 약 100ms 간격으로 공유한다. 상태 구독부는 미래 시각과 기본 1초보다 오래된 시각을 무효로 처리한다. 지령각만으로는 실제 촬영 자세나 정확한 구역 정합을 증명할 수 없다.

## 재보정

1. 구동부를 물리적으로 분리한 시험 상태에서 카메라 원본 MJPEG가 포트 8000에 나오도록 각도 실행기를 로컬 시험 모드로 실행한다. 아래 수집기는 마운트를 직접 구동하고 상태 파일을 쓰므로 같은 PWM을 쓰는 `hand.camera_tilt` 실행·서비스와 중복하면 안 된다.
2. Pi A 저장소 루트에서 `python3 -m hand.tools.capture_angle_grid`를 실행한다. `hand/calibration/<촬영시각>/`에 원본 사진 9장과 초안 `angle_zones.json`이 저장된다.
3. 저장소 루트에서 `python3 -m http.server 8003 --bind 127.0.0.1`을 실행하고 같은 장치의 브라우저에서 `http://127.0.0.1:8003/hand/tools/angle_calibration.html`을 연다. 촬영 JSON 경로에 `../calibration/<촬영시각>/angle_zones.json`을 입력하고 **이미지 자동 로딩**을 누른다.
4. 각 사진에서 위험·경고 사각형을 같은 물리 꼭짓점 순서로 지정한다. 화면 밖 꼭짓점은 여백이나 X/Y 입력으로 지정할 수 있다. 각 구역의 꼭짓점 대응을 확인·확정하고 **완료 JSON 내보내기**로 `angle_zones_calibrated.json`을 받는다.
5. 새 파일을 별도 경로에 두고 아래 명령으로 전체 9개 자세와 원본 좌표를 검사한다. 미리보기의 `--calibration`으로 기준 자세와 중간 각도를 대조한 뒤 운영 파일과 교체 여부를 결정한다. 기존 운영 JSON은 교체 전에 보관한다.

```bash
python3 -c "import sys; from hand.runtime.angle_zones import AngleZones; AngleZones(sys.argv[1])" /path/to/angle_zones_calibrated.json
```

## 미리보기

사진 모드는 PC에서도 실행할 수 있다. 아래 사진은 직접 확보한 원본 640×480 JPEG로 바꾼다.

```bash
python3 -m hand.tools.angle_zone_preview --image /path/to/p030_t135.jpg --pan 30 --tilt 135 --host 127.0.0.1
```

브라우저에서 `http://127.0.0.1:8002/` 또는 `/stream.mjpg`를 연다. `--image`를 빼면 Pi의 Picamera2를 직접 열며 기존 운영 실행기가 잡고 있는 카메라와 동시에 사용할 수 없다. 실시간 모드는 기본 Motion 파일을 읽으며, 다른 파일에는 `--motion-file`, 다른 보정에는 `--calibration`을 쓴다. 이전 명령 `python3 -m hand.angle_zone_preview`도 같은 도구를 실행한다.

정지 시 구역을 채우고 이동 시 예상 경계를 점선으로 그린다. 기준각은 점, 보간 자세는 십자 표시다. 이 도구는 구역만 검토하며 손 검출, 위험 신호와 모터 제어는 별도 실행기가 담당한다. [Pi A README](../README.md)
