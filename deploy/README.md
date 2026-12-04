# deploy

파이 설치 설정 (Mosquitto, 자동 실행).

## 코드 받기 (Pi C, 업데이트할 때마다)
```bash
cd ~/still-safe/still-safe
bash deploy/update.sh
```
`update.sh`가 `git pull` → 바뀐 것만 빌드 → 바뀐 서비스만 다시 켜기 → 서비스 상태 보여 주기를 한 번에 한다.

| 바뀐 곳 | 하는 일 |
| --- | --- |
| `web/`, `viz_3d/` | `npm run build` (`package.json`·`package-lock.json`이 바뀌었거나 `node_modules`가 없으면 `npm ci`도) |
| `central/`, `common/` | `stillsafe-central` 다시 켜기 |
| `deploy/web_server.py` | `stillsafe-web` 다시 켜기 |
| `speaker/`, `recorder/` | 그 서비스 다시 켜기 (자동 실행을 켜 둔 것만) |
| `deploy/stillsafe-*.service`, `deploy/labwc-autostart` | 바뀌었다고 알려 주기만 한다 (아래 설치 방법대로 손으로) |

- "바뀐 것"은 마지막으로 `update.sh`가 끝까지 성공한 커밋과 비교한다 (`.git/stillsafe-deployed`). 그래서 손으로 `git pull`을 먼저 했어도 빠뜨리지 않는다. 처음 실행은 전부 빌드하고 전부 다시 켠다.
- 빌드는 임시 폴더에 하고 성공하면 `dist`와 바꾼다. **빌드가 실패해도 웹은 이전 화면 그대로** 뜨고, 그 자리에서 멈춘다 (서비스는 다시 켜지 않음). 고치고 다시 실행하면 이어서 한다.
- 이 Pi에서 고친 파일이 있으면 `git pull`이 받지 않고 멈춘다. `git status`로 확인한다.
- 꼬였을 때: `bash deploy/update.sh --all` (바뀐 것과 상관없이 전부)
- 웹 화면은 빌드 후 새로고침하면 바로 바뀐다. 7인치 화면은 `F5`가 없으니 재부팅하거나 그대로 두면 다음 부팅 때 반영된다.

## Pi C 부팅 때 자동 실행 (systemd)
| 파일 | 하는 일 |
| --- | --- |
| `stillsafe-central.service` | 중앙(`python -m central.main`). 죽으면 2초 뒤 다시 켬 |
| `stillsafe-web.service` | `web_server.py`로 모니터링 웹(`web/dist`), 3D 구조 보기(`/3d/` = `viz_3d/dist`), 기록 CSV(`/logs/`)를 8080 포트로 제공 |
| `web_server.py` | 웹 서버 (파이썬 기본 기능만). `/` = `web/dist`, `/3d/` = `viz_3d/dist` (없으면 404), `/logs/index.json` = Pi C 날짜와 파일 목록, `/logs/YYYY-MM-DD.csv` = 내려받기 (목록 페이지는 없음), `/recordings/` = 블랙박스(위험 순간 앞뒤 녹화), 사건마다 `export.json`(mp4 상태)·`export.mp4`·`export.zip` |
| `stillsafe-speaker.service` | USB 스피커 음성 안내(`python -m speaker.main`). 스피커 이름 설정은 `speaker/README.md` |
| `stillsafe-recorder.service` | 블랙박스 녹화(`python -m recorder.main`). 3단계 앞뒤 영상 저장. 카메라 주소는 `recorder/.env` (`recorder/README.md`) |

사용자 `linux`, 레포 위치 `/home/linux/still-safe/still-safe` 기준이다. 다르면 파일 안의 경로를 고친다.

**설치 (처음 한 번)**
```bash
cd ~/still-safe/still-safe
sudo cp deploy/stillsafe-*.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now stillsafe-central stillsafe-web
sudo systemctl enable --now stillsafe-speaker     # SPEAKER_DEVICE 를 맞춘 뒤
sudo apt install -y ffmpeg                        # 블랙박스 영상 내보내기(mp4)용
sudo systemctl enable --now stillsafe-recorder    # recorder/.env 에 카메라 주소를 넣은 뒤
```

**자주 쓰는 명령**
| 하고 싶은 것 | 명령 |
| --- | --- |
| 상태 보기 | `systemctl status stillsafe-central stillsafe-web` |
| 중앙 출력 보기 | `journalctl -u stillsafe-central -f` |
| 코드 고친 뒤 다시 켜기 | `sudo systemctl restart stillsafe-central` |
| 잠깐 끄기 (직접 실행해 볼 때) | `sudo systemctl stop stillsafe-central` |
| 자동 실행 해제 | `sudo systemctl disable --now stillsafe-central` |

## Pi C 7인치 화면 자동 실행 (키오스크)
부팅하면 데스크톱에 자동 로그인하고, labwc가 `~/.config/labwc/autostart`를 실행해 모니터링 웹을 화면 가득 띄운다. `stillsafe-web`이 켜져 있어야 한다.

**설치 (처음 한 번)**
```bash
cd ~/still-safe/still-safe
sudo raspi-config nonint do_boot_behaviour B4      # 데스크톱 자동 로그인
sudo raspi-config nonint do_blanking 1             # 화면 꺼짐(절전) 끄기
mkdir -p ~/.config/labwc
cat ~/.config/labwc/autostart 2>/dev/null          # 이미 있으면 내용 확인 (덮어쓰지 않게)
cat deploy/labwc-autostart >> ~/.config/labwc/autostart
sudo reboot
```
- `~/.config/labwc/autostart`가 있으면 기본 데스크톱 자동 실행(작업 표시줄 등) 대신 이 파일만 실행된다. 키오스크에는 오히려 맞다.
- 끄기: 화면에서 `Alt + F4`, SSH에서 `pkill chromium`. 다시 켜려면 재부팅하거나, SSH에서 `export WAYLAND_DISPLAY=wayland-0 XDG_RUNTIME_DIR=/run/user/$(id -u)` 후 `sh deploy/labwc-autostart`
- 자동 실행 해제: `~/.config/labwc/autostart`에서 그 줄을 지운다.

- 서비스로 돌고 있을 때 `python -m central.main`을 또 켜면 ESP32 포트를 둘이 다투므로, 먼저 `stop` 한다.
- 웹·3D를 고쳤으면 `bash deploy/update.sh`로 받으면 빌드까지 된다 (손으로 하려면 `cd web && npm run build`, `cd viz_3d && npm install && npm run build`). 3D를 안 만들면 웹의 "3D 구조" 링크만 404가 되고 나머지는 그대로.
