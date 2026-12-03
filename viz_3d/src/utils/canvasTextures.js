// 순수 HTML5 Canvas 2D 기반 프로시저럴 텍스처 생성기 (Still Safe web/ 라이트 미니멀 테마 통일)
// 외부 폰트 CDN이나 .glb/.png 에셋을 전혀 사용하지 않고 선명한 한글 라벨, PCB 실크스크린, 실시간 관제 모니터 화면을 렌더링합니다.
import * as THREE from 'three';
import { LEVEL_META } from '../data/systemData';

const FONT_STACK =
  '"Pretendard Variable", Pretendard, -apple-system, "Apple SD Gothic Neo", "Noto Sans CJK KR", "Malgun Gothic", sans-serif';
const MONO_STACK = '"Cascadia Code", "Consolas", "D2Coding", ui-monospace, monospace';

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
 * 3D 공간용 라이트 화이트 카드 라벨 CanvasTexture (밝은 스튜디오 배경에서 선명한 대비)
 */
export function createLabelTexture({
  title,
  subtitle = '',
  accent = '#3182f6',
  bg = 'rgba(255, 255, 255, 0.96)',
  badge = '',
  width = 512,
  height = 148,
}) {
  // 2배 해상도로 그려서 확대해도 글씨가 흐리지 않게
  const RES = 2;
  const canvas = document.createElement('canvas');
  canvas.width = width * RES;
  canvas.height = height * RES;
  const ctx = canvas.getContext('2d');
  ctx.scale(RES, RES);

  ctx.clearRect(0, 0, width, height);
  const maxTextW = width - 60;
  const fit = (text) => {
    if (ctx.measureText(text).width <= maxTextW) return text;
    let s = text;
    while (s.length > 1 && ctx.measureText(s + '…').width > maxTextW) s = s.slice(0, -1);
    return s + '…';
  };

  // 부드러운 카드 그림자
  ctx.save();
  ctx.shadowColor = 'rgba(25, 31, 40, 0.14)';
  ctx.shadowBlur = 14;
  ctx.shadowOffsetY = 4;
  roundRect(ctx, 10, 10, width - 20, height - 22, 22);
  ctx.fillStyle = bg;
  ctx.fill();
  ctx.restore();

  // 깔끔한 라이트 보더
  roundRect(ctx, 10, 10, width - 20, height - 22, 22);
  ctx.lineWidth = 3;
  ctx.strokeStyle = '#d1d6db';
  ctx.stroke();

  // 좌측 액센트 필
  roundRect(ctx, 22, 26, 9, height - 54, 5);
  ctx.fillStyle = accent;
  ctx.fill();

  // 배지 (선택)
  let titleY = subtitle ? 64 : 84;
  if (badge) {
    ctx.font = `800 20px ${FONT_STACK}`;
    const bw = ctx.measureText(badge).width + 22;
    roundRect(ctx, 44, 22, bw, 28, 8);
    ctx.fillStyle = accent;
    ctx.globalAlpha = 0.14;
    ctx.fill();
    ctx.globalAlpha = 1.0;
    ctx.fillStyle = accent;
    ctx.fillText(badge, 55, 42);
    titleY = 85;
  }

  // 메인 타이틀 (#191f28)
  ctx.font = `800 ${badge ? 33 : 37}px ${FONT_STACK}`;
  ctx.fillStyle = '#191f28';
  ctx.fillText(fit(title), 44, titleY);

  // 서브타이틀 (#4e5968)
  if (subtitle) {
    ctx.font = `700 23px ${FONT_STACK}`;
    ctx.fillStyle = '#4e5968';
    ctx.fillText(fit(subtitle), 44, badge ? 119 : 106);
  }

  const tex = new THREE.CanvasTexture(canvas);
  tex.anisotropy = 8;
  tex.colorSpace = THREE.SRGBColorSpace;
  tex.needsUpdate = true;
  return tex;
}

/**
 * Raspberry Pi 4 PCB 상판 실크스크린 텍스처
 */
export function createPiPcbTexture({ name, role, accent = '#03b26c', pinsText = 'GPIO 40-PIN' }) {
  const canvas = document.createElement('canvas');
  canvas.width = 512;
  canvas.height = 340;
  const ctx = canvas.getContext('2d');

  // 선명한 라즈베리파이 그린 솔더마스크
  ctx.fillStyle = '#0f6b3c';
  ctx.fillRect(0, 0, 512, 340);

  // 미세 동박 트레이스
  ctx.strokeStyle = 'rgba(134, 239, 172, 0.25)';
  ctx.lineWidth = 2;
  for (let i = 0; i < 18; i++) {
    ctx.beginPath();
    ctx.moveTo(20 + i * 26, 20);
    ctx.lineTo(20 + i * 26, 120 + (i % 4) * 35);
    ctx.lineTo(50 + i * 24, 180 + (i % 3) * 40);
    ctx.stroke();
  }

  ctx.strokeStyle = 'rgba(255,255,255,0.55)';
  ctx.lineWidth = 3;
  ctx.strokeRect(10, 10, 492, 320);

  // 금도금 마운팅 홀 4개
  [
    [28, 28],
    [484, 28],
    [28, 312],
    [484, 312],
  ].forEach(([hx, hy]) => {
    ctx.beginPath();
    ctx.arc(hx, hy, 12, 0, Math.PI * 2);
    ctx.fillStyle = '#eab308';
    ctx.fill();
    ctx.beginPath();
    ctx.arc(hx, hy, 7, 0, Math.PI * 2);
    ctx.fillStyle = '#e5e8eb';
    ctx.fill();
  });

  // 상단 GPIO 헤더 영역 마킹
  ctx.fillStyle = 'rgba(0,0,0,0.28)';
  ctx.fillRect(68, 18, 300, 42);
  ctx.strokeStyle = accent;
  ctx.lineWidth = 2.5;
  ctx.strokeRect(68, 18, 300, 42);

  ctx.fillStyle = '#f8fafc';
  ctx.font = `700 16px ${MONO_STACK}`;
  ctx.fillText(pinsText, 78, 76);

  ctx.fillStyle = '#ffffff';
  ctx.font = `800 34px ${FONT_STACK}`;
  ctx.fillText(name, 26, 245);

  ctx.fillStyle = '#dcfce7';
  ctx.font = `600 20px ${FONT_STACK}`;
  ctx.fillText(role, 26, 278);

  ctx.fillStyle = 'rgba(255,255,255,0.72)';
  ctx.font = `600 15px ${MONO_STACK}`;
  ctx.fillText('RASPBERRY PI 4 MODEL B · 그래도 지켰조', 26, 308);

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

  // 매트 차콜 PCB (실물 ESP32 DevKitC 질감)
  ctx.fillStyle = '#242c38';
  ctx.fillRect(0, 0, 512, 260);

  ctx.strokeStyle = 'rgba(254, 152, 0, 0.3)';
  ctx.lineWidth = 2;
  for (let i = 0; i < 16; i++) {
    ctx.beginPath();
    ctx.moveTo(40 + i * 28, 32);
    ctx.lineTo(40 + i * 28, 228);
    ctx.stroke();
  }

  // PCB 미앤더 안테나 패턴
  ctx.strokeStyle = '#f59e0b';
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

  ctx.fillStyle = '#f8fafc';
  ctx.font = `700 13px ${MONO_STACK}`;
  ctx.fillText('3V3  EN  VP  VN  34  35  32(SWA)  33(SWB)  25(BK_H)  26(BK_F)  27  14  GND', 20, 26);
  ctx.fillText('GND  23(EN)  22(IN1)  TX  RX  21(IN2)  19  18(BZ)  5  17(LY)  16(LR)  4(LG)', 20, 246);

  ctx.fillStyle = '#ffc342';
  ctx.font = `800 22px ${MONO_STACK}`;
  ctx.fillText('ESP32 SAFETY INTERLOCK', 180, 138);

  const tex = new THREE.CanvasTexture(canvas);
  tex.anisotropy = 4;
  tex.colorSpace = THREE.SRGBColorSpace;
  tex.needsUpdate = true;
  return tex;
}

/**
 * 실시간 관제 모니터 화면 — still-safe/web/ 라이트 디자인 시스템 완벽 재현
 */
export function drawControlMonitorCanvas(canvas, scenario) {
  const ctx = canvas.getContext('2d');
  const W = canvas.width;
  const H = canvas.height;
  const meta = LEVEL_META[scenario.level];
  const isDanger = scenario.level === 3;

  // web/ --bg (#f2f4f6)
  ctx.fillStyle = '#f2f4f6';
  ctx.fillRect(0, 0, W, H);

  // 상단 헤더 (Still Safe / 실시간 모니터링)
  ctx.fillStyle = '#3182f6';
  ctx.font = `700 15px ${FONT_STACK}`;
  ctx.fillText('그래도 지켰조', 24, 30);

  ctx.fillStyle = '#191f28';
  ctx.font = `800 24px ${FONT_STACK}`;
  ctx.fillText('실시간 모니터링', 24, 58);

  // 실시간 연결 배지 (화이트 필)
  const wsOk = scenario.mqttAlive.central;
  roundRect(ctx, W - 208, 22, 184, 34, 17);
  ctx.fillStyle = '#ffffff';
  ctx.fill();
  ctx.fillStyle = wsOk ? '#3182f6' : '#f04452';
  ctx.font = `700 15px ${MONO_STACK}`;
  ctx.fillText(wsOk ? '● WS :9001 실시간' : '● WS 연결 끊김', W - 192, 44);

  // 상태 배너 (L0~L2는 화이트 카드 + 틴트 원형 아이콘, L3는 솔리드 #f04452)
  roundRect(ctx, 22, 74, W - 44, 108, 20);
  ctx.fillStyle = isDanger ? '#f04452' : '#ffffff';
  ctx.fill();

  // 원형 상태 아이콘
  ctx.beginPath();
  ctx.arc(72, 128, 26, 0, Math.PI * 2);
  ctx.fillStyle = isDanger ? 'rgba(255,255,255,0.22)' : meta.badgeBg;
  ctx.fill();
  ctx.fillStyle = isDanger ? '#ffffff' : meta.ink;
  ctx.font = `900 24px ${FONT_STACK}`;
  ctx.fillText(isDanger ? '!' : '✓', 63, 137);

  ctx.fillStyle = isDanger ? '#ffffff' : '#191f28';
  ctx.font = `800 30px ${FONT_STACK}`;
  ctx.fillText(`${scenario.level}단계 · ${meta.title}`, 114, 120);

  ctx.fillStyle = isDanger ? 'rgba(255,255,255,0.88)' : '#6b7684';
  ctx.font = `600 18px ${FONT_STACK}`;
  ctx.fillText(scenario.reasonKo, 114, 152);

  // 좌측: 카메라 카드 (화이트 패널)
  const drawCamTile = (x, y, w, h, title, port, statusOk, highlightColor, infoText, isFall) => {
    roundRect(ctx, x, y, w, h, 16);
    ctx.fillStyle = '#ffffff';
    ctx.fill();

    ctx.fillStyle = '#4e5968';
    ctx.font = `700 14px ${MONO_STACK}`;
    ctx.fillText(`${title} (:${port}/stream.mjpg)`, x + 14, y + 25);

    // 카메라 프레임 영역
    roundRect(ctx, x + 12, y + 34, w - 24, h - 70, 10);
    ctx.fillStyle = '#191f28';
    ctx.fill();

    if (!statusOk) {
      ctx.fillStyle = '#f04452';
      ctx.font = `700 17px ${FONT_STACK}`;
      ctx.fillText('연결 끊김 · 재시도 중', x + 36, y + 92);
    } else if (!isFall) {
      ctx.strokeStyle = '#f04452';
      ctx.lineWidth = 2;
      ctx.strokeRect(x + 64, y + 50, 86, 54);
      ctx.strokeStyle = '#fe9800';
      ctx.strokeRect(x + 42, y + 42, 130, 72);
      const zone = scenario.handMsg.zone;
      const handX = zone === 'inner' ? x + 107 : zone === 'middle' ? x + 52 : x + 190;
      ctx.beginPath();
      ctx.arc(handX, y + 76, 10, 0, Math.PI * 2);
      ctx.fillStyle = scenario.handMsg.signal.inner ? '#f04452' : scenario.handMsg.signal.middle ? '#fe9800' : '#03b26c';
      ctx.fill();
    } else {
      const people = scenario.fallMsg.people;
      const fallen = scenario.fallMsg.signal.fall;
      for (let i = 0; i < people; i++) {
        const px = x + 68 + i * 90;
        const py = y + 66;
        ctx.strokeStyle = fallen && i === 0 ? '#f04452' : '#03b26c';
        ctx.lineWidth = 3;
        ctx.beginPath();
        if (fallen && i === 0) {
          ctx.moveTo(px - 22, py + 30);
          ctx.lineTo(px + 26, py + 32);
          ctx.arc(px - 28, py + 29, 6, 0, Math.PI * 2);
        } else {
          ctx.arc(px, py - 10, 6, 0, Math.PI * 2);
          ctx.moveTo(px, py - 4);
          ctx.lineTo(px, py + 20);
          ctx.moveTo(px - 12, py + 6);
          ctx.lineTo(px + 12, py + 6);
          ctx.moveTo(px, py + 20);
          ctx.lineTo(px - 9, py + 38);
          ctx.moveTo(px, py + 20);
          ctx.lineTo(px + 9, py + 38);
        }
        ctx.stroke();
      }
    }

    ctx.fillStyle = highlightColor;
    ctx.font = `700 15px ${FONT_STACK}`;
    ctx.fillText(infoText, x + 14, y + h - 12);
  };

  drawCamTile(
    22,
    198,
    274,
    174,
    'Pi A · 손 감지',
    '8000',
    scenario.mqttAlive.hand,
    scenario.handMsg.signal.inner ? '#f04452' : scenario.handMsg.signal.middle ? '#fe9800' : '#03b26c',
    `구역: ${scenario.handMsg.zone} · ${scenario.handMsg.signal.inner ? '위험 구역' : scenario.handMsg.signal.middle ? '경고 구역' : '정상'}`,
    false
  );

  drawCamTile(
    22,
    384,
    274,
    174,
    'Pi B · 쓰러짐',
    '8001',
    scenario.mqttAlive.fall,
    scenario.fallMsg.signal.fall ? '#f04452' : '#03b26c',
    `인원: ${scenario.fallMsg.people}명 · 누움: ${scenario.fallMsg.lying_sec.toFixed(1)}s`,
    true
  );

  // 우측 KPI 카드 (화이트 카드)
  const drawKpi = (x, y, w, h, label, value, sub, accent) => {
    roundRect(ctx, x, y, w, h, 16);
    ctx.fillStyle = '#ffffff';
    ctx.fill();

    ctx.fillStyle = '#4e5968';
    ctx.font = `700 15px ${FONT_STACK}`;
    ctx.fillText(label, x + 16, y + 28);

    ctx.fillStyle = accent;
    ctx.font = `800 28px ${FONT_STACK}`;
    ctx.fillText(value, x + 16, y + 66);

    ctx.fillStyle = '#8b95a1';
    ctx.font = `600 14px ${FONT_STACK}`;
    ctx.fillText(sub, x + 16, y + 95);
  };

  drawKpi(
    310,
    198,
    224,
    114,
    '기계 · 모터',
    scenario.motor ? '돌아가는 중' : '비상 멈춤',
    scenario.latched ? '정지 잠김 (LATCH:1)' : '잠금 풀림 (LATCH:0)',
    scenario.motor ? '#3182f6' : '#f04452'
  );

  drawKpi(
    548,
    198,
    230,
    114,
    '작업 인원',
    `${scenario.fallMsg.people} 명`,
    scenario.fallMsg.people >= 2 ? '2인 1조 지키는 중' : scenario.fallMsg.people === 0 ? '아무도 없어요' : '2명 이상 있어야 해요',
    scenario.fallMsg.people >= 2 ? '#03b26c' : scenario.fallMsg.people === 0 ? '#f04452' : '#fe9800'
  );

  // 장치 상태 카드 (화이트 패널)
  roundRect(ctx, 310, 326, 468, 232, 16);
  ctx.fillStyle = '#ffffff';
  ctx.fill();

  ctx.fillStyle = '#191f28';
  ctx.font = `700 17px ${FONT_STACK}`;
  ctx.fillText('장치 상태', 330, 358);

  const devRows = [
    ['Pi A · 손 감지', scenario.mqttAlive.hand, scenario.mqttAlive.hand ? `zone ${scenario.handMsg.zone}` : 'offline'],
    ['Pi B · 쓰러짐 감지', scenario.mqttAlive.fall, `${scenario.fallMsg.people}명`],
    ['ESP32 · 기계 제어', scenario.mqttAlive.esp32, scenario.watchdogAlive ? 'PING OK' : 'PING 끊김'],
    ['Pi C · 중앙', true, `${scenario.reason}`],
  ];

  devRows.forEach(([name, ok, tag], idx) => {
    const ry = 398 + idx * 41;
    ctx.fillStyle = '#191f28';
    ctx.font = `600 16px ${FONT_STACK}`;
    ctx.fillText(name, 330, ry);

    ctx.fillStyle = ok ? '#03b26c' : '#f04452';
    ctx.font = `700 15px ${FONT_STACK}`;
    ctx.fillText(ok ? '정상' : '끊김', 575, ry);

    ctx.fillStyle = !ok || tag.includes('끊김') ? '#f04452' : '#8b95a1';
    ctx.font = `600 14px ${MONO_STACK}`;
    ctx.fillText(tag, 628, ry);
  });
}

/**
 * View 2 AI 파이프라인 스테이지 상단 카드 텍스처 (화이트 카드 테마)
 */
export function createPipelineCardTexture(stage) {
  const RES = 2;
  const canvas = document.createElement('canvas');
  canvas.width = 480 * RES;
  canvas.height = 180 * RES;
  const ctx = canvas.getContext('2d');
  ctx.scale(RES, RES);

  ctx.save();
  ctx.shadowColor = 'rgba(25, 31, 40, 0.14)';
  ctx.shadowBlur = 12;
  ctx.shadowOffsetY = 4;
  roundRect(ctx, 10, 10, 460, 160, 20);
  ctx.fillStyle = 'rgba(255, 255, 255, 0.97)';
  ctx.fill();
  ctx.restore();

  roundRect(ctx, 10, 10, 460, 160, 20);
  ctx.lineWidth = 3.5;
  ctx.strokeStyle = stage.color;
  ctx.stroke();

  // Step 번호 배지
  roundRect(ctx, 24, 24, 62, 32, 9);
  ctx.fillStyle = stage.color;
  ctx.fill();
  ctx.fillStyle = '#ffffff';
  ctx.font = `800 20px ${MONO_STACK}`;
  ctx.fillText(stage.step, 40, 46);

  // Latency 배지
  ctx.fillStyle = '#6b7684';
  ctx.font = `700 19px ${MONO_STACK}`;
  ctx.fillText(stage.latencyMs, 100, 46);

  // 타이틀 (#191f28)
  ctx.fillStyle = '#191f28';
  ctx.font = `800 34px ${FONT_STACK}`;
  ctx.fillText(stage.koName, 24, 98);

  ctx.fillStyle = '#6b7684';
  ctx.font = `600 21px ${MONO_STACK}`;
  ctx.fillText(stage.name, 24, 132);

  // 나오는 값
  ctx.fillStyle = stage.color;
  ctx.font = `700 17px ${MONO_STACK}`;
  ctx.fillText(`→ ${stage.tensorOut}`, 24, 158);

  const tex = new THREE.CanvasTexture(canvas);
  tex.anisotropy = 4;
  tex.colorSpace = THREE.SRGBColorSpace;
  tex.needsUpdate = true;
  return tex;
}
