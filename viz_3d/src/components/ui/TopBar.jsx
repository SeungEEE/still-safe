import React from 'react';
import { LEVEL_META } from '../../data/systemData';

const VIEWS = [
  { id: 1, keyHint: '1', label: '전체 장치' },
  { id: 2, keyHint: '2', label: '쓰러짐 판단 순서' },
  { id: 3, keyHint: '3', label: '코드 연결' },
];

// Pi C 웹 서버의 /3d/ 에서 열었을 때만 모니터링 웹(/)으로 가는 버튼을 보여 준다
const ON_PI_SERVER = window.location.pathname.startsWith('/3d');

const WIRE_FILTERS = [
  { id: 'all', label: '전체' },
  { id: 'mqtt', label: 'MQTT' },
  { id: 'serial', label: '시리얼' },
  { id: 'mjpeg', label: '영상' },
  { id: 'ws', label: '화면 · 소리' },
  { id: 'actuator', label: '모터 · 경보' },
];

export function TopBar({
  activeView,
  onChangeView,
  scenario,
  wireFilter,
  onChangeWireFilter,
  onResetCamera,
}) {
  const meta = LEVEL_META[scenario.level];

  return (
    <header className="top-bar">
      <div className="brand-group">
        <div className="brand-dot" style={{ background: meta.color }} />
        <div>
          <div className="brand-eyebrow">그래도 지켰조</div>
          <div className="brand-title">3D 구조 보기</div>
        </div>
      </div>

      <nav className="view-tabs" aria-label="화면 바꾸기">
        {VIEWS.map((v) => (
          <button
            key={v.id}
            type="button"
            className={`view-tab ${activeView === v.id ? 'active' : ''}`}
            onClick={() => onChangeView(v.id)}
          >
            <span className="kbd">{v.keyHint}</span>
            <span>{v.label}</span>
          </button>
        ))}
      </nav>

      <div className="top-actions">
        {activeView === 1 && (
          <div className="wire-filter-bar" title="선 골라 보기">
            {WIRE_FILTERS.map((f) => (
              <button
                key={f.id}
                type="button"
                className={`filter-pill ${wireFilter === f.id ? 'active' : ''}`}
                onClick={() => onChangeWireFilter(f.id)}
              >
                {f.label}
              </button>
            ))}
          </div>
        )}

        <div
          className="live-level-pill"
          style={{ background: meta.badgeBg, borderColor: meta.border, color: meta.ink }}
        >
          <strong>{scenario.level}단계 {meta.name}</strong>
          <span className="sep">|</span>
          <span>{scenario.motor ? '모터 도는 중' : '모터 멈춤'}</span>
        </div>

        {ON_PI_SERVER && (
          <a className="icon-btn" href="../" title="모니터링 웹으로">
            모니터링 웹
          </a>
        )}

        <button type="button" className="icon-btn" onClick={onResetCamera} title="시점 처음으로 (R)">
          시점 처음으로 <span className="kbd">R</span>
        </button>
      </div>
    </header>
  );
}
