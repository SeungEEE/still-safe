# speaker

Pi C에 꽂은 USB 스피커로 한국어 음성 안내를 한다. 중앙 상태(`stillsafe/central/state`)와 재가동 결과(`stillsafe/central/cmd_result`)를 듣고, 미리 만든 wav 파일을 `aplay`로 튼다.

```
central.main ──▶ Mosquitto ──▶ speaker.main ──(aplay)──▶ USB 스피커
```

중앙과 따로 도는 프로그램이다. 스피커가 빠지거나 이 프로그램이 죽어도 위험 판단과 ESP32 정지는 그대로 된다. ESP32 부저도 그대로 울린다.

## 파일
| 파일 | 하는 일 |
| --- | --- |
| `main.py` | 상태를 듣고 상황이 바뀌면 안내 (안내 문장은 `TEXT`) |
| `sounds/*.wav` | 안내 음성 11개 (파일 이름 = `TEXT`의 키) |
| `../deploy/stillsafe-speaker.service` | 부팅 때 자동 실행 |

## 언제 무엇을 말하나
| 상황 | 안내 |
| --- | --- |
| `two_people` | 2인 1조 인원이 부족해요. |
| `no_people` | 작업자가 아무도 없어 기계를 멈춥니다. |
| `one_person` | 작업자가 한 명뿐이라 기계를 멈춥니다. |
| `hand_middle` | 손이 경고 구역에 들어왔어요. 손을 빼 주세요. |
| `hand_inner` | 위험합니다. 손이 위험 구역에 들어와 기계를 멈춥니다. |
| `fall` | 위험합니다. 쓰러진 사람이 있어 기계를 멈춥니다. |
| `device_error` | 장치 연결이 끊겨 기계를 멈춥니다. |
| 중앙 상태가 3초 넘게 안 옴 | 중앙 응답이 없어요. 장치를 확인해 주세요. |
| 위 상황에서 `safe`로 돌아옴 | 안전 상태로 돌아왔어요. |
| 재가동 성공 | 기계를 다시 돌립니다. 주의하세요. |
| 재가동 거부 | 지금은 기계를 시작할 수 없어요. 화면을 확인해 주세요. |

- 상황이 **바뀔 때** 한 번 말한다. 위험 5가지(손 위험, 쓰러짐, 작업자 없음, 작업자 1명, 장치 끊김)와 중앙 응답 없음은 이어지는 동안 **10초마다** 다시 말한다.
- 말하는 중에 새 상황이 오면 앞의 안내를 끊고 새 안내를 튼다.
- 켜자마자 안전이면 아무 말도 하지 않는다.
- retain으로 남은 옛 상태(`ts`가 3초보다 오래됨)는 무시한다. 중앙과 같은 Pi에서 돌아서 시계가 같기 때문이다.

## Pi C 설정 (처음 한 번)
**1. 스피커 이름 찾기**
```bash
aplay -l
```
`card 3: Device [USB Audio Device], device 0: ...`처럼 나오면 이름은 `Device`다.

**2. 소리 확인, 크기 조절**
```bash
aplay -D plughw:CARD=Device,DEV=0 speaker/sounds/hand_inner.wav
alsamixer -c Device          # 위아래 화살표로 크기, Esc로 나가기
sudo alsactl store           # 크기를 재부팅 뒤에도 유지
```

**3. 직접 실행해 보기**
```bash
cd ~/still-safe/still-safe
SPEAKER_DEVICE=plughw:CARD=Device,DEV=0 .venv/bin/python -m speaker.main
```

**4. 자동 실행** (이름이 `Device`가 아니면 서비스 파일의 `SPEAKER_DEVICE`를 먼저 고친다)
```bash
sudo cp deploy/stillsafe-speaker.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now stillsafe-speaker
journalctl -u stillsafe-speaker -f
```

## 안 될 때
| 증상 | 확인 |
| --- | --- |
| `재생 실패` | `aplay`가 없음 → `sudo apt install -y alsa-utils` |
| `Device or resource busy` | 데스크톱 소리 서버가 스피커를 잡고 있음. `SPEAKER_DEVICE`를 지우고(기본 장치) 다시 해 본다 |
| `안내:`는 찍히는데 소리가 없음 | `alsamixer`에서 음소거(MM)인지, 이름이 맞는지 확인 |
| 앞 글자가 잘림 | wav 앞에 0.3초 쉼을 넣어 두었다. 그래도 잘리면 더 늘려서 다시 만든다 |

## 음성 파일 다시 만들기
Windows 노트북 기본 한국어 음성(Microsoft Heami)으로 만들었다. 22050Hz, 16비트, 모노이고 앞에 0.3초 쉼이 있다. 문장을 바꾸면 `main.py`의 `TEXT`와 wav 파일을 같이 바꾼다.
