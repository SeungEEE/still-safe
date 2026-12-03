# Still Safe — 3D 시스템 디지털 트윈 (`viz_3d/`)

실제 `still-safe/` 코드베이스(`common/`, `central/`, `firmware/`, `web/`, `display/`, `fall/`, `hand/`, `tools/`)에서 추출한 핀 번호·MQTT 토픽·JSON 스키마·시리얼 명령·AI 추론 파이프라인을 시각화한 React + Three.js(`@react-three/fiber`, `@react-three/drei`) + Vite 웹 애플리케이션입니다.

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

## 주요 기능

- **3가지 3D 카메라 뷰 전환 (상단 탭 / 단축키 `1`, `2`, `3`, 시점 초기화 `R`)**
  1. **전체 시스템 디지털 트윈**: Pi A · Pi B · Pi C · ESP32 · L293D & TT 롤러 모터 ×2 · LED ×3 · 부저 · 토글 스위치 · 공통 GND · HDMI 관제 모니터 · USB 스피커 및 실제 통신선
  2. **Pi B 내부 AI 파이프라인 X-Ray**: `Picamera2` → `letterbox 320×320` → `YOLOv11n-pose INT8` → `MultiPersonFallManager` → `38D 피처` → `deque(1×38×20)` → `ARFDNetLite` → `FallStateTracker` → `GPIO17 / MQTT / MJPEG`
  3. **전체 코드베이스 모듈 의존성 네트워크**: `common/`, `hand/`, `fall/`, `central/`, `firmware/`, `web/ & display/`, `tools/` 파일 간 `import`·토픽·시리얼·GPIO 의존성 3D 그래프
- **우측 상세 인스펙터**: 보드·통신선·파이프라인 블록·파일 노드 클릭 시 실제 핀맵, JSON 스키마, 시리얼 명령어, 이중 안전(Dual-Safety) 설계 해설 표시
- **하단 5단계 시나리오 시뮬레이터**: `central/rules.py` 및 `esp32_controller.ino` 실로직에 연동되어 모터 회전/제동, LED 점멸, 부저, 배선 전압/색상, 관제 모니터 화면이 실시간 반응
