# common

모든 파이가 같이 쓰는 코드. **각자 고치지 말고 import해서 쓴다.** 바꿀 것이 있으면 같이 정한다.

| 파일 | 하는 일 | 쓰는 곳 |
| --- | --- | --- |
| `messages.py` | 메시지 형식 `SCHEMA`와 검사 함수 `check` (+ 시험: `python -m common.messages`) | 중앙(받을 때), Pi A·B(보내기 전 확인) |
| `mjpeg.py` | 카메라 영상을 웹으로 보내는 MJPEG 서버 `start_mjpeg_server` | Pi A·B 추론 프로그램 |

## import하는 법
레포 맨 위에서 `python -m ...`으로 실행하면 바로 된다 (중앙: `python -m central.main`).

폴더 안 파일을 바로 실행한다면 (`python fall/deploy/main.py`), 파일 맨 위에서 레포 맨 위 경로를 알려 준다.
```python
import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))   # 파일 위치에 맞게 숫자 조정
from common.messages import SCHEMA, check
from common.mjpeg import start_mjpeg_server
```
`parents[숫자]`는 레포 맨 위까지 올라가는 단계 수다. `fall/deploy/main.py`는 2, `hand/xxx.py`는 1.

## `messages.py`: 보내기 전에 형식 확인
```python
why = check(data, SCHEMA["stillsafe/fall"])
if why:
    print("형식 오류:", why)   # 중앙이 버리기 전에 보내는 쪽에서 바로 알 수 있다
```

## `mjpeg.py`: 카메라 영상을 웹으로
웹(`web/`)의 카메라 칸에 Pi A·B 영상을 보낸다. 보기 전용이고 안전 판단에는 쓰지 않는다.

- 주소 약속: `http://<Pi 주소>:8000/stream.mjpg` (Pi A, Pi B 같은 형식)
- 640×480, 초당 10장 (와이파이와 추론 속도 부담을 줄이기 위해)
- 카메라를 다시 열지 않는다. 추론 프로그램이 이미 카메라를 쓰고 있으므로 (카메라는 한 프로그램만 열 수 있음), 추론 프로그램이 들고 있는 **최신 프레임**을 받아서 JPEG로 만든다.
- 보는 사람이 없으면 JPEG를 만들지 않는다 (추론 속도에 영향 없음). 여러 명이 봐도 JPEG는 한 번만 만든다.
- 영상 쪽 오류는 잡아서 출력만 하고, 추론은 계속 돈다.

**Pi B (`fall/deploy/main.py`) 예:** 이미 `_camera_worker`가 `self.latest_frame`에 최신 프레임을 넣고 있으므로 그걸 넘기기만 하면 된다.
1. 위 "import하는 법"대로 맨 위에 경로와 import를 넣는다 (`parents[2]`).
2. 카메라와 스레드를 시작하는 곳에 1줄을 넣는다.
   ```python
   start_mjpeg_server(lambda: self.latest_frame)
   ```
3. 브라우저에서 `http://<Pi B 주소>:8000/` 을 열어 확인한다.

**Pi A**도 같은 방식이다. 최신 프레임을 돌려주는 함수를 넘긴다.

손 구역 선이나 사람 상자를 그린 화면을 보내고 싶으면, 그림을 그린 프레임을 따로 변수(예: `self.view_frame`)에 넣고 그걸 넘긴다.

**주소:** 웹은 브라우저가 각 Pi에 **직접** 접속해서 영상을 받는다. 휴대폰이 와이파이에 있으면 Pi의 와이파이 쪽 주소를 쓴다 (`hostname -I`로 확인). 유선 공유기 망의 주소는 그 공유기에 붙은 기기에서만 닿는다.
웹에 넣는 법은 `web/README.md` (`?cam_a=`, `?cam_b=`).

**노트북에서 시험 (카메라 없이):** `python -m tools.fake_cam 8000 "Pi A"`가 같은 형식으로 그림을 보낸다.
