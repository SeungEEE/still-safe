# recorder (블랙박스: 위험 순간 앞뒤 녹화)

중앙이 **3단계(기계 정지)** 가 되는 순간의 **직전 10초 + 직후 10초**를 두 카메라 모두 사진 묶음으로 남긴다. 모니터링 웹의 기록 패널에서 그 줄의 **▶ 영상**으로 돌려 본다.

```
Pi A :8001 ─┐                       평소: 메모리에 최근 10초만 (초당 5장, 계속 덮어씀). 디스크에 안 씀
Pi B :8001 ─┼─▶ recorder (Pi C)
중앙 상태 ──┘   (MQTT 구독)          3단계가 되면: 직전 10초를 꺼내 두고, 직후까지 모아서 끝날 때 한 번에 저장
                      │
        recordings/2026-12-02_143011_hand_inner/
          cam_a/000001.jpg …  cam_b/000001.jpg …  index.json
                      │
        web_server.py /recordings/  →  웹 기록 패널 [▶ 영상] → 재생 창 (두 카메라, 시간 막대, 사건 순간)
```

- 중앙과 **따로 도는** 프로그램이다. 중앙 상태만 듣는다. recorder가 죽어도 위험 판단과 ESP32 정지는 그대로 된다.
- Pi A·B 코드는 고칠 게 없다. 영상 서버(`common/mjpeg.py`)는 달라고 하는 쪽 누구에게나 준다. recorder는 브라우저처럼 보는 쪽이 하나 늘어나는 것이다.
- 사진을 그대로 저장한다 (영상 변환 없음). 그래서 Pi C의 CPU 부담이 작다.

## 파일
| 파일 | 하는 일 |
| --- | --- |
| `blackbox.py` | 로직: 스트림에서 JPEG 자르기, 링 버퍼, 사건 규칙, 저장, 보관 정리 + 시험 (`python -m recorder.blackbox`) |
| `main.py` | 연결: 카메라 스레드, MQTT 상태 듣기, 사건이 끝나면 저장, 1시간마다 정리, 저장한 사건을 mp4 변환 대기 줄에 넣음 |
| `export.py` | 영상 내보내기: 사건 → `export.mp4` (두 카메라 나란히 + 자막), 상태 파일, 공용 잠금, 수동 명령 + 시험 (`python -m recorder.export --test`) |
| `.env.example` | 설정 예시 (`recorder/.env`로 복사, git에 안 올라감) |
| `../deploy/stillsafe-recorder.service` | 부팅 때 자동 실행 (중앙보다 낮은 우선순위) |

## 사건 규칙
| 상황 | 동작 |
| --- | --- |
| 단계가 **3이 아닌 값 → 3** | 사건 시작. 메모리의 직전 10초를 꺼내 둠 |
| 3단계에서 내려감 | 10초 더 모은 뒤 끝 → 한 번에 저장 |
| 위험이 길게 이어짐 | 전체(직전 포함) **60초**에서 끊고 저장 (`cut: true`) |
| 직후 10초를 모으는 중 다시 3단계 | 같은 사건으로 이어 붙임 (`reasons`에 이유 추가) |
| 사건 안의 **3단계 진입마다** (처음, 다시 3단계, 3단계 안에서 이유가 바뀜) | `entries`에 시각을 남김. 중앙이 기록 CSV에 3단계 줄을 남기는 기준과 같아서, 웹이 **기록 줄마다** 이 시각으로 녹화를 잇는다 |
| recorder를 켜자마자 받은 첫 상태 | 기준으로만 씀 (부팅 때의 장치 오류 3단계는 녹화 안 함) |
| retain으로 남은 옛 상태 (`ts`가 3초보다 오래됨) | 무시 (중앙과 같은 Pi라 시계가 같다) |
| 카메라가 끊겨 있음 | 그 카메라는 있는 만큼만 (끊긴 것 자체가 단서). 2초마다 다시 붙음 |

**끝날 때 한 번 저장**이라, 사건이 끝나기 전에 recorder가 죽거나 전원이 꺼지면 그 사건은 남지 않는다. 대신 디스크 쓰기가 사건당 한 번이고, 저장된 폴더는 항상 완성된 사건이다 (임시 폴더 `.tmp-…`에 다 쓴 뒤 이름을 바꿈).

## 저장 형식
`recordings/<날짜_시각_이유>/index.json` (+ 목록용 작은 요약 `meta.json`: id, 이유, 시각, `entries`만. 웹 서버가 사건 수백 개를 훑을 때 사진 목록을 다 읽지 않게)
```json
{"v": 1, "id": "2026-12-02_143011_hand_inner", "reason": "hand_inner", "reasons": ["hand_inner"],
 "trigger": 1764653411.2, "start": 1764653401.2, "end": 1764653431.2, "entries": [1764653411.2], "fps": 5, "cut": false,
 "cams": {"cam_a": [{"f": "000001.jpg", "t": 1764653401.25}, ...], "cam_b": [...]}}
```
- `t`는 Pi C가 **받은 시각**이다 (실제 촬영보다 수십 ms 늦을 수 있음). 두 카메라를 이 시각으로 맞춰 재생한다.
- 크기 (Pi C 실측, 표시 영상 640×480): 사진 한 장 약 25~27KB. 보통 사건(약 20초) 사진 약 5MB + mp4 약 1MB, 최대(60초) 사진 16MB + mp4 3.0MB. 2GB면 보통 사건 약 340개 (최대 길이만이면 약 105개), 1GB면 그 절반. `du -sh recordings/*`로 확인.

## 보관 (자동 삭제)
| 언제 | 하는 일 |
| --- | --- |
| recorder가 시작될 때 | 30일 지난 사건, 2GB 초과분(오래된 것부터), 저장하다 끊긴 임시 폴더 삭제 |
| 사건 저장 직후 | 30일, 2GB 정리 |
| 1시간마다 | 30일, 2GB 정리 |

웹에는 삭제 버튼이 없다 (같은 망이면 누구나 웹을 열 수 있어서, 사고 증거를 지울 수 있으면 안 된다). 직접 지우려면 Pi C에서 `rm -r recordings/<사건 id>`.

## 영상 내보내기 (mp4, zip)
재생 창 오른쪽 위 **⤓** → **영상 (mp4)** / **원본 사진 (zip)**.

| 파일 | 만드는 쪽 | 언제 |
| --- | --- | --- |
| `export.mp4` | recorder (`export.py`) | 사건을 저장한 **직후**, 별도 스레드에서 하나씩, 낮은 우선순위(`nice 19`, `ionice idle`) |
| zip | 웹 서버 | 받을 때 바로 묶음 (압축 없이 `index.json` + **거기 적힌 사진**). 적힌 사진을 하나라도 못 읽으면(보관 정리 중 등) 실패(404). 사진이 빠진 zip을 정상 파일로 받지 않게 |

```
┌───────────────┬───────────────┐
│ 손 감지 · Pi A │ 쓰러짐 감지 · Pi B│   1280×540 (위 640×480 두 개 + 아래 자막 줄)
└───────────────┴───────────────┘
 14:31:05 · 사건 3.0초 전              사건 순간 ±1초는 빨강
```
- **장면 고르기는 재생 창과 똑같다** (재생 창도 재생 위치를 같은 0.2초 칸으로 내려서 고른다. 시작 후 250ms 사진은 웹과 mp4 모두 400ms 칸부터) (`export.py`의 `select`/`timeline` = `web/src/clipframes.ts`). 0.2초 칸마다 카메라별로 그 시각 바로 전 사진, 없으면 바로 다음 사진. 1초 넘게 떨어져 있으면 **영상 끊김**, 카메라가 없으면 **녹화 없음**. 바꾸면 둘 다 바꾼다.
- H.264, 초당 5장, `yuv420p`, `+faststart` (휴대폰·웹 호환). 한글 자막 글꼴은 `fonts-noto-cjk` (`REC_FONT`로 바꿈).
- 변환 도중에도 녹화(다음 사건 감시와 저장)는 그대로 된다 (따로 도는 스레드).
- 변환 시간 (Pi C 실측): 60초 사건(601장) **14.5초**, mp4 **3.0MB**. 보통 사건(약 20초)은 약 5초, 약 1MB 예상.

**상태 파일 `recordings/<id>/export.json`** (웹 서버가 `/recordings/<id>/export.json`으로 전달)
| `state` | 뜻 | 재생 창 |
| --- | --- | --- |
| `queued` / `running` | 대기 / 만드는 중 | 10초마다 다시 확인 |
| `done` | 완성 (`sec` 걸린 시간, `size`) | 영상 받기 |
| `failed` | 실패 (`ffmpeg_error`, `timeout`, `bad_index` / 웹 서버가 바로잡은 `missing`, `interrupted`) | 원본 사진(zip) 안내 |
| `unavailable` | 만들 수 없음 (`ffmpeg_missing`, `no_frames`) | 원본 사진(zip) 안내 |
| (파일 없음) → `none` | 이 기능 전 녹화 | 원본 사진(zip) 안내, 수동 명령으로 만들 수 있음 |

- recorder가 켜질 때 **변환 스레드가 잠금을 잡은 뒤에** 남은 임시 파일을 지우고, `queued`·`running`이던 사건을 다시 대기 줄에 넣는다 (그때 수동 변환이 돌고 있으면 끝날 때까지 기다림. 녹화는 기다리지 않음).
- **한 번에 하나만:** recorder 자동 변환과 수동 명령이 같은 잠금(`recordings/.export.lock`, OS 파일 잠금)을 쓴다. 다른 쪽이 변환 중이면 기다린다.
- 수동 변환 (옛 사건, 실패한 사건): `python -m recorder.export <사건 id> [--force]` (`REC_DIR` 기준). 이미 `done`이면 건너뜀, `--force`로 다시.
- `export.mp4`, `export.json`도 사건 폴더 안이라 30일·2GB 정리에 같이 들어간다.

## 설정 (`recorder/.env`)
| 이름 | 기본 | 뜻 |
| --- | --- | --- |
| `REC_CAM_A`, `REC_CAM_B` | 없음 (필수) | 녹화할 영상 주소. Pi A·B 표시 영상(8001)의 **랜선 주소** |
| `REC_FPS` | 5 | 저장하는 초당 장수 |
| `REC_PRE_SEC`, `REC_POST_SEC`, `REC_MAX_SEC` | 10, 10, 60 | 직전, 직후, 최대 길이 |
| `REC_DIR` | `recordings` | 저장 위치 (웹 서버의 `REC_DIR`과 같아야 함) |
| `REC_KEEP_DAYS`, `REC_MAX_MB` | 30, 2048 | 보관 기간, 최대 용량 |
| `REC_FFMPEG` | `PATH`의 `ffmpeg` | 영상 변환에 쓸 ffmpeg (노트북 시험용으로 바꿀 때) |
| `REC_FONT` | `Noto Sans CJK KR` | mp4 자막 글꼴 |

## Pi C 설치 (처음 한 번)
```bash
sudo apt install -y ffmpeg             # 영상 내보내기(mp4)용. 없으면 녹화·zip 만 된다
cd ~/still-safe/still-safe
cp recorder/.env.example recorder/.env
nano recorder/.env                     # REC_CAM_A, REC_CAM_B 를 Pi A·B 랜선 주소로
sudo cp deploy/stillsafe-recorder.service deploy/stillsafe-web.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now stillsafe-recorder
sudo systemctl restart stillsafe-web   # /recordings/ 를 제공하도록
journalctl -u stillsafe-recorder -f    # "cam_a: 영상 받는 중", "녹화 시작", "녹화 저장"
```

## 노트북에서 시험
```bash
python -m recorder.blackbox                          # 로직 시험
python -m tools.fake_cam 8000 "CAM A"                # 가짜 카메라 두 대
python -m tools.fake_cam 8001 "CAM B"
REC_CAM_A=http://127.0.0.1:8000/stream.mjpg REC_CAM_B=http://127.0.0.1:8001/stream.mjpg python -m recorder.main
```
가짜 중앙 상태(`stillsafe/central/state`, `ts`는 지금 시각)를 안전 → 3단계 → 안전으로 보내면 `recordings/`에 사건이 생긴다.

## 부담 (Pi C)
| 항목 | 예상 |
| --- | --- |
| 네트워크 (랜선) | 영상 두 개, 초당 약 1.6MB |
| CPU | 녹화: JPEG를 풀지 않고 잘라서 들고만 있음. 변환: 사건 저장 뒤 ffmpeg 가 잠깐(60초 사건 14.5초), 가장 낮은 우선순위 |
| 메모리 | 평소 약 3MB, 녹화 중 최대 약 16MB |
| 디스크 | 사건 때만, 보통 약 6MB (사진 5MB + mp4 1MB), 최대 약 19MB (실측) |
