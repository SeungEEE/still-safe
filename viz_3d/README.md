# Still Safe — 3D 시스템 디지털 트윈 (`viz_3d/`)

실제 `still-safe/` 코드베이스(`common/`, `central/`, `firmware/`, `web/`, `fall/`, `hand/`, `recorder/`, `speaker/`, `tools/`)에서 추출한 핀 번호·MQTT 토픽·JSON 스키마·시리얼 명령·AI 추론 파이프라인을 시각화한 React + Three.js(`@react-three/fiber`, `@react-three/drei`) + Vite 웹 애플리케이션입니다.

- **외부 `.glb` 모델 및 외부 폰트 CDN 0개**: 순수 Three.js 기본 지오메트리와 HTML5 Canvas 2D 텍스처만으로 오프라인 즉시 실행됩니다.
- **기존 프로젝트 코드 100% 격리**: 모든 소스·패키지·빌드 산출물은 `viz_3d/` 내부에만 위치합니다.

## 실행 방법

Node.js 18 이상 환경에서 실행합니다.

```bash
cd viz_3d
npm install
npm run dev
```

브라우저에서 `http://localhost:5174` 를 열어 확인하세요.

**Pi C에서 (모니터링 웹과 같이)**: `npm run build`를 해 두면 `deploy/web_server.py`가 `http://<Pi C 주소>:8080/3d/`로 보여 준다. 모니터링 웹 위쪽 "3D 구조" 링크가 여기로 오고, 3D 위쪽 "모니터링 웹" 버튼으로 돌아간다. 실제 상태와는 연결하지 않았다 (설명·발표용 시뮬레이션).

**인터넷에서 (GitHub Pages)**: https://seungeee.github.io/still-safe/ . `main`에서 `viz_3d/`가 바뀌면 GitHub Actions(`.github/workflows/viz-3d-pages.yml`)가 빌드해서 자동으로 올린다. Pi C를 켜지 않아도 링크만으로 볼 수 있다. 처음 한 번은 레포 Settings → Pages → Source를 "GitHub Actions"로 바꿔야 한다.

## 주요 기능

- **화면 3개 (위쪽 탭 / 단축키 `1`, `2`, `3`, 시점 처음으로 `R`, 닫기 `Esc`)**
  1. **전체 장치**: Pi A · Pi B · Pi D(보조 쓰러짐 카메라) · Pi C · ESP32 · L293D와 TT 모터 1개 · RGB LED · 부저 · 7인치 화면 · 스피커, 그리고 실제 연결(랜선 MQTT, USB 시리얼, 웹소켓, 카메라 영상)
  2. **쓰러짐 판단 순서 (Pi B 안)**: 카메라 → 크기 맞추기 → 관절 찾기(YOLOv11n-pose INT8) → 사람마다 따라가기 → 자세 숫자 38개 → 최근 2초 → 2초 흐름 분류(ARFDNetLite) → 누움 5초 확정 → MQTT / 영상
  3. **코드 연결**: `common/`, `hand/`, `fall/`, `central/`, `recorder/`, `speaker/`, `firmware/`, `web/`, `tools/` 파일끼리의 import · 토픽 · 시리얼 연결
- **오른쪽 설명**: 장치·선·판단 단계·코드 파일을 누르면 하는 일, 핀, 실제 코드와 메시지가 나온다. 평소에는 접혀 있다 (오른쪽 위 "도움말").
- **아래 상황 7개**: `central/rules.py`의 판단과 `esp32_controller.ino`의 LED·부저 동작 그대로
  - 0단계 안전 / 1단계 주의(1명이 10초, 0명이 된 직후) / 2단계 경고(손 경고 구역) / 3단계 위험: 손 위험 구역 · 쓰러짐 · 0명 5초 · 장치 이상(Pi A 끊김)
  - 상황을 바꾸면 선 색, 모터, LED, 부저, 화면, 스피커 안내가 같이 바뀐다.

## 실제와 맞추기

내용은 거의 다 `src/data/systemData.js` 한 파일에 있다. 각 항목의 `files`에 근거 파일을 적어 두었으니, 코드의 숫자(초, 핀 번호, 토픽)를 바꾸면 여기도 같이 고친다.

- Pi끼리는 **랜선 MQTT로만** 연결된다. GPIO 직통 백업선은 없다 (Pi B의 GPIO17 출력 코드는 남아 있지만 선 없음).
- Pi D는 Pi C가 아니라 **Pi B로** 보낸다 (`stillsafe/fall_sub`). Pi B가 두 카메라를 합쳐 `stillsafe/fall`로 보낸다.
- 기계(모터)는 **ESP32만** 움직인다. Pi C가 `LEVEL:3`을 보내거나 PING이 0.5초 넘게 끊기면 ESP32가 멈추고 잠근다.

## Windows에서 `npm run dev`가 바로 꺼질 때

`An Application Control policy has blocked this file ... rollup.win32-x64-msvc.node`가 나오면, Windows 보안 기능이 새로 받은 rollup 파일을 막은 것이다. `web/`에서 이미 쓰던 같은 파일을 복사하면 된다 (`node_modules`라 레포에는 안 올라감).

```powershell
copy ..\web
ode_modules\@rollupollup-win32-x64-msvcollup.win32-x64-msvc.node node_modules\@rollupollup-win32-x64-msvc```
