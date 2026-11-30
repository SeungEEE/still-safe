# web

같은 와이파이의 휴대폰·노트북에서 보는 Still Safe 웹. **보기 전용**이다 (기계 제어 없음).
TypeScript + Vite.

- 실시간 상태: 중앙이 발행하는 `stillsafe/central/state`를 MQTT 웹소켓(9001)으로 받는다. 형식은 `display/README.md`.
- 현장 정보: `stillsafe/hand`, `stillsafe/fall`을 직접 받아 작업 인원, 손 위치, 누운 시간, 추론 속도를 보여 준다. **보여 주기용**이고 단계 판단은 중앙 상태만 따른다. 3초 넘게 안 오면 회색으로 바뀐다.
- 카메라 영상: Pi A(손), Pi B(쓰러짐) 카메라의 MJPEG를 `<img>`로 보여 준다. 누르면 화면 가득 커지고, 다시 누르거나 `Esc`로 돌아온다 (같은 영상을 키우므로 Pi 접속이 늘지 않음). 내보내는 쪽은 `common/README.md`의 `mjpeg.py`.

## 화면 모드
| 모드 | 언제 | 모양 |
| --- | --- | --- |
| 보통 | 휴대폰, 노트북 | 위에서 아래로 스크롤. 기록 표까지 보인다 |
| **한 화면** | 7인치 화면(800×480), 띄워 두는 모니터 | 스크롤 없이 화면을 꽉 채운다. 왼쪽 카메라 2대, 오른쪽 숫자 카드와 장치. 기록 표는 숨긴다. 글자 크기는 화면 높이에 맞춰 커진다 |

- 화면이 낮고 넓으면(높이 560px 이하, 폭 700px 이상) 자동으로 한 화면 모드가 된다.
- 주소창 `?view=screen`: 항상 한 화면 모드 (큰 모니터에 띄워 둘 때)
- 주소창 `?view=full`: 항상 보통 모드

```
Pi C  central.main ──(1883)──▶ Mosquitto ──(9001, 웹소켓)──┐
Pi A  카메라 ──(8000, MJPEG)───────────────────────────────┤
Pi B  카메라 ──(8000, MJPEG)───────────────────────────────┼─▶ 브라우저 (이 웹)
Pi C  웹 파일 (web/dist) ──(HTTP)──────────────────────────┘
```

## 파일
| 파일 | 하는 일 |
| --- | --- |
| `index.html` | 화면 뼈대 |
| `src/main.ts` | MQTT 접속, 화면 그리기, "중앙 응답 없음", 카메라 다시 연결 |
| `src/state.ts` | 상태 메시지 형식, 형식 검사, 단계·원인 한글 이름 |
| `src/config.ts` | 브로커·카메라 주소, 화면 모드(`?view=`) 정하기 |
| `src/style.css` | 화면 모양 (휴대폰은 한 줄, 넓은 화면은 두 줄, 맨 아래는 한 화면 모드) |

## 처음 한 번
Node.js 18 이상 (노트북에서만 필요, Pi에는 빌드 결과만 올린다).
```
cd web
npm install
```

## 개발 (노트북)
```
npm run dev
```
- `http://localhost:5173` 이 열린다. 코드를 저장하면 바로 바뀐다.
- 같은 와이파이의 휴대폰에서는 터미널에 나오는 `Network:` 주소로 열 수 있다.

## 주소 정하기
우선순위: 주소창 → `web/.env` → 기본값

| 값 | 주소창 | `.env` | 기본값 |
| --- | --- | --- | --- |
| 브로커 | `?mqtt=ws://<Pi C 주소>:9001` | `VITE_MQTT_URL` | 페이지를 연 컴퓨터의 `ws://…:9001` |
| Pi A 카메라 | `?cam_a=http://<Pi A 주소>:8000/stream.mjpg` | `VITE_CAM_A_URL` | 없음 ("주소가 설정되지 않았어요") |
| Pi B 카메라 | `?cam_b=http://<Pi B 주소>:8000/stream.mjpg` | `VITE_CAM_B_URL` | 없음 |

각 Pi의 실제 주소는 통신 약속 문서를 본다. 휴대폰으로 볼 때는 휴대폰이 닿는 와이파이 쪽 주소를 쓴다.
주소창에 여러 개를 쓸 때는 `&`로 잇는다. `.env.example`을 `.env`로 복사해서 쓰면 매번 붙이지 않아도 된다 (`npm run dev` 다시 시작). `.env`는 커밋하지 않는다.

## 노트북에서 전부 가짜로 돌려 보기
레포 맨 위에서, 터미널을 여러 개 연다 (`.venv` 켠 상태).
```
python -m tools.fake_esp32                      # 가짜 ESP32 (7000)
python -m tools.fake_cam 8000 "Pi A"            # 가짜 카메라 A (Pillow 필요)
python -m tools.fake_cam 8001 "Pi B"            # 가짜 카메라 B
$env:ESP32_PORT="socket://127.0.0.1:7000"       # PowerShell, 다음 줄과 따로 입력
python -m central.main                          # 중앙
cd web; npm run dev                             # 웹
```
가짜 Pi A·B 메시지는 `mosquitto_pub -h 127.0.0.1`로 보낸다. Windows에서 `-h localhost`를 쓰면 IPv6를 먼저 시도하느라 한 번에 2초씩 걸려서, 중앙이 장치 끊김(3초)으로 판단해 0과 3을 왔다 갔다 한다. 브라우저에서 연다.
```
http://localhost:5173/?cam_a=http://localhost:8000/stream.mjpg&cam_b=http://localhost:8001/stream.mjpg
```
노트북 Mosquitto에 웹소켓 리스너(9001)가 있어야 한다 (`display/README.md`의 브로커 설정).

중앙이 꺼져 있으면 "중앙 응답 없음"이 뜬다. Pi C의 중앙을 보려면 `?mqtt=ws://<Pi C 주소>:9001`을 붙인다.

## Pi C에 올리기
```
npm run build        # web/dist 가 만들어진다
```
`web/dist` 폴더를 Pi C로 옮겨서 웹 서버로 제공한다. 간단히는
```bash
python3 -m http.server 8080 -d web/dist
```
휴대폰에서 `http://<Pi C 주소>:8080/?cam_a=...&cam_b=...`. 브로커 주소는 페이지를 연 Pi C로 자동으로 잡힌다.

## 아직 없는 것
- 부팅 시 웹 서버 자동 실행 (Pi C)
- 휴대폰 홈 화면에 추가 (PWA)
- 긴 기록 보기 (7단계 로그 CSV 이후)
