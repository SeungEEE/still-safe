# deploy

파이 설치 설정 (Mosquitto, 자동 실행).

## Pi C 부팅 때 자동 실행 (systemd)
| 파일 | 하는 일 |
| --- | --- |
| `stillsafe-central.service` | 중앙(`python -m central.main`). 죽으면 2초 뒤 다시 켬 |
| `stillsafe-web.service` | 모니터링 웹(`web/dist`)을 8080 포트로 제공 |
| `stillsafe-speaker.service` | USB 스피커 음성 안내(`python -m speaker.main`). 스피커 이름 설정은 `speaker/README.md` |

사용자 `linux`, 레포 위치 `/home/linux/still-safe/still-safe` 기준이다. 다르면 파일 안의 경로를 고친다.

**설치 (처음 한 번)**
```bash
cd ~/still-safe/still-safe
sudo cp deploy/stillsafe-*.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now stillsafe-central stillsafe-web
sudo systemctl enable --now stillsafe-speaker     # SPEAKER_DEVICE 를 맞춘 뒤
```

**자주 쓰는 명령**
| 하고 싶은 것 | 명령 |
| --- | --- |
| 상태 보기 | `systemctl status stillsafe-central stillsafe-web` |
| 중앙 출력 보기 | `journalctl -u stillsafe-central -f` |
| 코드 고친 뒤 다시 켜기 | `sudo systemctl restart stillsafe-central` |
| 잠깐 끄기 (직접 실행해 볼 때) | `sudo systemctl stop stillsafe-central` |
| 자동 실행 해제 | `sudo systemctl disable --now stillsafe-central` |

- 서비스로 돌고 있을 때 `python -m central.main`을 또 켜면 ESP32 포트를 둘이 다투므로, 먼저 `stop` 한다.
- 웹을 고쳤으면 `cd web && npm run build`만 하면 된다 (서버는 그대로).
