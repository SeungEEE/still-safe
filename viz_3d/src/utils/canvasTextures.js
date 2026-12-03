// 순수 HTML5 Canvas 2D 기반 프로시저럴 텍스처 생성기
// 외부 폰트 CDN이나 .glb/.png 에셋을 전혀 사용하지 않고 선명한 한글 라벨, PCB 실크스크린, 실시간 관제 모니터 화면을 렌더링합니다.
import * as THREE from 'three';
import { LEVEL_META } from '../data/systemData';

const FONT_STACK =
  '"Malgun Gothic", "Noto Sans KR", "Apple SD Gothic Neo", "Segoe UI", system-ui, -apple-system, sans-serif';
const MONO_STACK = '"Cascadia Code", "Consolas", "D2Coding", "Courier New", monospace';

/**
 * 둥근 사각형 헬퍼
 */
function roundRect(ctx, x, y, w, h, r) {
  ctx.beginPath();
  ctx.moveTo(x + r, y);
  ctx.arcTo(x + w, y, x + w, y + h, r);
  ctx.arcTo(x + w, y + h, x, y + h, r);
  ctx.arcTo(x, y + h, x, y, r);
  ctx.arcTo(x, y, x + w, y, r);
  ctx.closePath();
}

/**
 * 3D 공간에 띄울 선명한 라벨 배지 CanvasTexture
 */
export function createLabelTexture({
  title,
  subtitle = '',
  accent = '#38bdf8',
  bg = 'rgba(10, 16, 28, 0.90)',
  badge = '',
  width = 512,
  height = 148,
}) {
  const canvas = document.createElement('canvas');
  canvas.width = width;
  canvas.height = height;
  const ctx = canvas.getContext('2d');

  ctx.clearRect(0, 0, width, height);

  // 배경 카드
  roundRect(ctx, 8, 8, width - 16, height - 16, 20);
  ctx.fillStyle = bg;
  ctx.fill();
  ctx.lineWidth = 4;
  ctx.strokeStyle = accent;
  ctx.stroke();

  // 좌측 액센트 바
  roundRect(ctx, 18, 22, 10, height - 44, 5);
  ctx.fillStyle = accent;
  ctx.fill();

  // 배지 (선택)
  let titleY = subtitle ? 64 : 84;
  if (badge) {
    ctx.font = `700 20px ${MONO_STACK}`;
    const bw = ctx.measureText(badge).width + 24;
    roundRect(ctx, 44, 22, bw, 30, 8);
    ctx.fillStyle = accent;
    ctx.globalAlpha = 0.22;
    ctx.fill();
    ctx.globalAlpha = 1.0;
    ctx.fillStyle = accent;
    ctx.fillText(badge, 56, 44);
    titleY = 86;
  }

  // 메인 타이틀
  ctx.font = `800 ${badge ? 32 : 36}px ${FONT_STACK}`;
  ctx.fillStyle = '#f8fafc';
  ctx.fillText(title, 44, titleY);

  // 서브타이틀
  if (subtitle) {
    ctx.font = `600 22px ${MONO_STACK}`;
    ctx.fillStyle = '#cbd5e1';
    ctx.fillText(subtitle, 44, badge ? 120 : 106);
  }

  const tex = new THREE.CanvasTexture(canvas);
  tex.anisotropy = 4;
  tex.colorSpace = THREE.SRGBColorSpace;
  tex.needsUpdate = true;
  return tex;
}

/**
 * Raspberry Pi 4 PCB 상판 실크스크린 텍스처
 */
export function createPiPcbTexture({ name, role, accent = '#22c55e', pinsText = 'GPIO 40-PIN' }) {
  const canvas = document.createElement('canvas');
  canvas.width = 512;
  canvas.height = 340;
  const ctx = canvas.getContext('2d');

  // 라즈베리파이 그린 솔더마스크
  ctx.fillStyle = '#0c5c33';
  ctx.fillRect(0, 0, 512, 340);

  // 미세 동박 트레이스 패턴
  ctx.strokeStyle = 'rgba(34, 197, 94, 0.25)';
  ctx.lineWidth = 2;
  for (let i = 0; i < 18; i++) {
    ctx.beginPath();
    ctx.moveTo(20 + i * 26, 20);
    ctx.lineTo(20 + i * 26, 120 + (i % 4) * 35);
    ctx.lineTo(50 + i * 24, 180 + (i % 3) * 40);
    ctx.stroke();
  }

  // 외곽 테두리 실크
  ctx.strokeStyle = 'rgba(255,255,255,0.45)';
  ctx.lineWidth = 3;
  ctx.strokeRect(10, 10, 492, 320);

  // 마운팅 홀 4개 (금도금 링)
  const holes = [
    [28, 28],
    [484, 28],
    [28, 312],
    [484, 312],
  ];
  holes.forEach(([hx, hy]) => {
    ctx.beginPath();
    ctx.arc(hx, hy, 12, 0, Math.PI * 2);
    ctx.fillStyle = '#d4af37';
    ctx.fill();
    ctx.beginPath();
    ctx.arc(hx, hy, 7, 0, Math.PI * 2);
    ctx.fillStyle = '#09111a';
    ctx.fill();
  });

  // 상단 GPIO 헤더 영역 마킹
  ctx.fillStyle = 'rgba(0,0,0,0.35)';
  ctx.fillRect(68, 18, 300, 42);
  ctx.strokeStyle = accent;
  ctx.lineWidth = 2;
  ctx.strokeRect(68, 18, 300, 42);

  ctx.fillStyle = '#e2e8f0';
  ctx.font = `700 16px ${MONO_STACK}`;
  ctx.fillText(pinsText, 78, 76);

  // 보드 명칭 실크스크린
  ctx.fillStyle = '#ffffff';
  ctx.font = `800 34px ${FONT_STACK}`;
  ctx.fillText(name, 26, 245);

  ctx.fillStyle = '#bbf7d0';
  ctx.font = `600 20px ${FONT_STACK}`;
  ctx.fillText(role, 26, 278);

  ctx.fillStyle = 'rgba(255,255,255,0.65)';
  ctx.font = `600 15px ${MONO_STACK}`;
  ctx.fillText('RASPBERRY PI 4 MODEL B · STILL SAFE', 26, 308);

  const tex = new THREE.CanvasTexture(canvas);
  tex.anisotropy = 4;
  tex.colorSpace = THREE.SRGBColorSpace;
  tex.needsUpdate = true;
  return tex;
}

/**
 * ESP32 DevKit PCB 실크스크린 텍스처
 */
export function createEsp32PcbTexture() {
  const canvas = document.createElement('canvas');
  canvas.width = 512;
  canvas.height = 260;
  const ctx = canvas.getContext('2d');

  // 다크 매트 블랙 PCB
  ctx.fillStyle = '#141923';
  ctx.fillRect(0, 0, 512, 260);

  // 구리 트레이스
  ctx.strokeStyle = 'rgba(245, 158, 11, 0.25)';
  ctx.lineWidth = 2;
  for (let i = 0; i < 16; i++) {
    ctx.beginPath();
    ctx.moveTo(40 + i * 28, 32);
    ctx.lineTo(40 + i * 28, 228);
    ctx.stroke();
  }

  // PCB 미앤더 안테나 패턴 (좌측 끝)
  ctx.strokeStyle = '#d97706';
  ctx.lineWidth = 4;
  ctx.beginPath();
  ctx.moveTo(22, 60);
  ctx.lineTo(54, 60);
  ctx.lineTo(54, 92);
  ctx.lineTo(28, 92);
  ctx.lineTo(28, 124);
  ctx.lineTo(54, 124);
  ctx.lineTo(54, 156);
  ctx.lineTo(22, 156);
  ctx.lineTo(22, 195);
  ctx.stroke();

  // 핀 라벨 실크
  ctx.fillStyle = '#f8fafc';
  ctx.font = `700 13px ${MONO_STACK}`;
  ctx.fillText('3V3  EN  VP  VN  34  35  32(SWA)  33(SWB)  25(BK_H)  26(BK_F)  27  14  GND', 20, 26);
  ctx.fillText('GND  23(EN)  22(IN1)  TX  RX  21(IN2)  19  18(BZ)  5  17(LY)  16(LR)  4(LG)', 20, 246);

  ctx.fillStyle = '#fbbf24';
  ctx.font = `800 22px ${MONO_STACK}`;
  ctx.fillText('ESP32 SAFETY INTERLOCK', 180, 138);

  const tex = new THREE.CanvasTexture(canvas);
  tex.anisotropy = 4;
  tex.colorSpace = THREE.SRGBColorSpace;
  tex.needsUpdate = true;
  return tex;
}

/**
 * 실시간 관제 모니터 화면 (web/ + display/index.html 미니 라이브 렌더링)
 */
export function drawControlMonitorCanvas(canvas, scenario) {
  const ctx = canvas.getContext('2d');
  const W = canvas.width;
  const H = canvas.height;
  const meta = LEVEL_META[scenario.level];

  // 배경
  ctx.fillStyle = '#0c1218';
  ctx.fillRect(0, 0, W, H);

  // 상단 헤더 바
  ctx.fillStyle = '#131d26';
  ctx.fillRect(0, 0, W, 56);
  ctx.fillStyle = '#38bdf8';
  ctx.font = `800 24px ${FONT_STACK}`;
  ctx.fillText('STILL SAFE 관제 대시보드', 22, 37);

  // 연결 배지
  const wsOk = scenario.mqttAlive.central;
  roundRect(ctx, W - 215, 13, 195, 30, 15);
  ctx.fillStyle = wsOk ? 'rgba(34,197,94,0.2)' : 'rgba(239,68,68,0.25)';
  ctx.fill();
  ctx.fillStyle = wsOk ? '#4ade80' : '#f87171';
  ctx.font = `700 16px ${MONO_STACK}`;
  ctx.fillText(wsOk ? '● WS :9001 실시간' : '● WS 연결 끊김', W - 198, 34);

  // 상태 배너 (level 0~3)
  roundRect(ctx, 20, 72, W - 40, 118, 16);
  ctx.fillStyle = meta.color;
  ctx.fill();

  ctx.fillStyle = scenario.level === 1 ? '#1c1917' : '#ffffff';
  ctx.font = `900 44px ${FONT_STACK}`;
  ctx.fillText(`LEVEL ${scenario.level} · ${meta.name}`, 42, 126);

  ctx.font = `700 22px ${FONT_STACK}`;
  ctx.fillText(scenario.reasonKo, 42, 164);

  // 좌측: Pi A / Pi B MJPEG 미니 피드 2개
  const drawCamTile = (x, y, w, h, title, port, statusOk, highlightColor, infoText, isFall) => {
    roundRect(ctx, x, y, w, h, 12);
    ctx.fillStyle = '#111a22';
    ctx.fill();
    ctx.lineWidth = 2;
    ctx.strokeStyle = statusOk ? highlightColor : '#ef4444';
    ctx.stroke();

    ctx.fillStyle = '#94a3b8';
    ctx.font = `700 15px ${MONO_STACK}`;
    ctx.fillText(`${title} (:${port}/stream.mjpg)`, x + 12, y + 24);

    // 모의 영상 프레임 영역
    ctx.fillStyle = '#070b10';
    ctx.fillRect(x + 12, y + 34, w - 24, h - 72);

    if (!statusOk) {
      ctx.fillStyle = '#ef4444';
      ctx.font = `700 18px ${FONT_STACK}`;
      ctx.fillText('연결 끊김 · 재시도 중', x + 36, y + 92);
    } else if (!isFall) {
      // 손 구역 박스 시각화
      ctx.strokeStyle = '#ef4444';
      ctx.lineWidth = 2;
      ctx.strokeRect(x + 64, y + 52, 86, 56);
      ctx.strokeStyle = '#f59e0b';
      ctx.strokeRect(x + 42, y + 42, 130, 76);
      // 손 포인트
      const handX = scenario.handMsg.zone === 'middle' ? x + 52 : x + 190;
      ctx.beginPath();
      ctx.arc(handX, y + 78, 10, 0, Math.PI * 2);
      ctx.fillStyle = scenario.handMsg.signal.middle ? '#f97316' : '#22c55e';
      ctx.fill();
    } else {
      // 사람 스켈레톤 미니 뷰
      const people = scenario.fallMsg.people;
      const fallen = scenario.fallMsg.signal.fall;
      for (let i = 0; i < people; i++) {
        const px = x + 68 + i * 90;
        const py = y + 66;
        ctx.strokeStyle = fallen && i === 0 ? '#ef4444' : '#22c55e';
        ctx.lineWidth = 3;
        ctx.beginPath();
        if (fallen && i === 0) {
          ctx.moveTo(px - 22, py + 32);
          ctx.lineTo(px + 26, py + 34);
          ctx.arc(px - 28, py + 31, 6, 0, Math.PI * 2);
        } else {
          ctx.arc(px, py - 10, 6, 0, Math.PI * 2);
          ctx.moveTo(px, py - 4);
          ctx.lineTo(px, py + 22);
          ctx.moveTo(px - 12, py + 6);
          ctx.lineTo(px + 12, py + 6);
          ctx.moveTo(px, py + 22);
          ctx.lineTo(px - 9, py + 40);
          ctx.moveTo(px, py + 22);
          ctx.lineTo(px + 9, py + 40);
        }
        ctx.stroke();
      }
    }

    ctx.fillStyle = '#e2e8f0';
    ctx.font = `700 16px ${FONT_STACK}`;
    ctx.fillText(infoText, x + 12, y + h - 12);
  };

  drawCamTile(
    20,
    206,
    275,
    170,
    'Pi A · 손 감지',
    '8000',
    scenario.mqttAlive.hand,
    scenario.handMsg.signal.middle ? '#f97316' : '#22c55e',
    `구역: ${scenario.handMsg.zone} · signal=${scenario.handMsg.signal.middle ? 'WARN' : 'OK'}`,
    false
  );

  drawCamTile(
    20,
    388,
    275,
    170,
    'Pi B · 쓰러짐',
    '8001',
    scenario.mqttAlive.fall,
    scenario.fallMsg.signal.fall ? '#ef4444' : '#22c55e',
    `인원: ${scenario.fallMsg.people}명 · 누움: ${scenario.fallMsg.lying_sec.toFixed(1)}s`,
    true
  );

  // 우측 KPI 카드 4개
  const drawKpi = (x, y, w, h, label, value, sub, accent) => {
    roundRect(ctx, x, y, w, h, 12);
    ctx.fillStyle = '#131d28';
    ctx.fill();
    ctx.lineWidth = 2;
    ctx.strokeStyle = accent;
    ctx.stroke();

    ctx.fillStyle = '#94a3b8';
    ctx.font = `700 15px ${FONT_STACK}`;
    ctx.fillText(label, x + 14, y + 26);

    ctx.fillStyle = accent;
    ctx.font = `800 30px ${FONT_STACK}`;
    ctx.fillText(value, x + 14, y + 66);

    ctx.fillStyle = '#cbd5e1';
    ctx.font = `600 15px ${FONT_STACK}`;
    ctx.fillText(sub, x + 14, y + 96);
  };

  drawKpi(
    312,
    206,
    220,
    112,
    '기계 · 모터 상태',
    scenario.motor ? '돌아가는 중' : '비상 멈춤',
    scenario.latched ? '정지 잠김 (LATCH:1)' : '잠금 풀림 (LATCH:0)',
    scenario.motor ? '#38bdf8' : '#ef4444'
  );

  drawKpi(
    546,
    206,
    234,
    112,
    '작업 인원 (2인 1조)',
    `${scenario.fallMsg.people} 명`,
    scenario.fallMsg.people >= 2 ? '2인 1조 준수 중' : '2명 미만 주의!',
    scenario.fallMsg.people >= 2 ? '#22c55e' : '#eab308'
  );

  // 장치 연결 목록
  roundRect(ctx, 312, 332, 468, 226, 12);
  ctx.fillStyle = '#131d28';
  ctx.fill();
  ctx.strokeStyle = '#334155';
  ctx.lineWidth = 2;
  ctx.stroke();

  ctx.fillStyle = '#94a3b8';
  ctx.font = `700 16px ${FONT_STACK}`;
  ctx.fillText('장치 연결 & 하드웨어 백업 상태 (central/state)', 328, 360);

  const devRows = [
    ['Pi A · 손 끼임 AI (GPIO27)', scenario.mqttAlive.hand, scenario.gpio.handDangerHigh ? 'GPIO HIGH' : 'GPIO LOW!'],
    ['Pi B · 쓰러짐 AI (GPIO17)', scenario.mqttAlive.fall, scenario.gpio.fallDangerHigh ? 'GPIO HIGH' : 'GPIO LOW!'],
    ['ESP32 · 안전 인터록 MCU', scenario.mqttAlive.esp32, scenario.watchdogAlive ? 'PING OK' : 'WDG 0.5s TRIP'],
    ['Pi C · 중앙 Mosquitto', true, `LEVEL:${scenario.level} (${scenario.reason})`],
  ];

  devRows.forEach(([name, ok, tag], idx) => {
    const ry = 398 + idx * 39;
    ctx.fillStyle = '#e2e8f0';
    ctx.font = `600 17px ${FONT_STACK}`;
    ctx.fillText(name, 330, ry);

    ctx.fillStyle = ok ? '#4ade80' : '#f87171';
    ctx.font = `700 15px ${MONO_STACK}`;
    ctx.fillText(ok ? '정상' : '끊김', 575, ry);

    ctx.fillStyle = tag.includes('LOW') || tag.includes('WDG') ? '#f87171' : '#94a3b8';
    ctx.fillText(tag, 632, ry);
  });
}

/**
 * View 2 AI 파이프라인 스테이지 상단 카드 텍스처
 */
export function createPipelineCardTexture(stage) {
  const canvas = document.createElement('canvas');
  canvas.width = 480;
  canvas.height = 180;
  const ctx = canvas.getContext('2d');

  roundRect(ctx, 8, 8, 464, 164, 18);
  ctx.fillStyle = 'rgba(11, 18, 30, 0.94)';
  ctx.fill();
  ctx.lineWidth = 4;
  ctx.strokeStyle = stage.color;
  ctx.stroke();

  // Step 번호 배지
  roundRect(ctx, 22, 22, 64, 34, 8);
  ctx.fillStyle = stage.color;
  ctx.fill();
  ctx.fillStyle = '#090d14';
  ctx.font = `900 22px ${MONO_STACK}`;
  ctx.fillText(stage.step, 38, 46);

  // Latency 배지
  ctx.fillStyle = '#cbd5e1';
  ctx.font = `700 20px ${MONO_STACK}`;
  ctx.fillText(stage.latencyMs, 102, 46);

  // 타이틀
  ctx.fillStyle = '#ffffff';
  ctx.font = `800 30px ${FONT_STACK}`;
  ctx.fillText(stage.name, 22, 94);

  ctx.fillStyle = '#94a3b8';
  ctx.font = `600 21px ${FONT_STACK}`;
  ctx.fillText(stage.koName, 22, 126);

  // 텐서 출력
  ctx.fillStyle = stage.color;
  ctx.font = `700 18px ${MONO_STACK}`;
  ctx.fillText(`OUT: ${stage.tensorOut}`, 22, 156);

  const tex = new THREE.CanvasTexture(canvas);
  tex.anisotropy = 4;
  tex.colorSpace = THREE.SRGBColorSpace;
  tex.needsUpdate = true;
  return tex;
}
