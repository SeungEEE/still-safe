import React from 'react';
import { LEVEL_META } from '../../data/systemData';

const VIEWS = [
  { id: 1, keyHint: '1', label: '전체 시스템 디지털 트윈' },
  { id: 2, keyHint: '2', label: 'Pi B 내부 AI X-Ray' },
  { id: 3, keyHint: '3', label: '코드베이스 모듈 네트워크' },
];

const WIRE_FILTERS = [
  { id: 'all', label: '전체' },
  { id: 'gpio', label: 'GPIO 백업' },
  { id: 'mqtt', label: 'MQTT' },
  { id: 'serial', label: '시리얼' },
  { id: 'mjpeg', label: 'MJPEG' },
  { id: 'ws', label: 'WS/관제' },
  { id: 'actuator', label: '모터/I/O' },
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
        <div className="brand-dot" style={{ background: meta.color, boxShadow: `0 0 12px ${meta.color}` }} />
        <div>
          <div className="brand-title">STILL SAFE · 3D DIGITAL TWIN</div>
          <div className="brand-sub">Pi A · Pi B · Pi C · ESP32 이중 안전 하드웨어 & AI 파이프라인</div>
        </div>
      </div>

      <nav className="view-tabs" aria-label="3D 카메라 뷰 전환">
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
          <div className="wire-filter-bar" title="통신선 레이어 필터">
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
          style={{ background: meta.badgeBg, borderColor: meta.border, color: meta.color }}
        >
          <span>LV.{scenario.level}</span>
          <strong>{meta.name}</strong>
          <span className="sep">|</span>
          <span>{scenario.motor ? '모터 회전' : '비상 정지'}</span>
        </div>

        <button type="button" className="icon-btn" onClick={onResetCamera} title="카메라 시점 초기화 (R)">
          시점 초기화 <span className="kbd">R</span>
        </button>
      </div>
    </header>
  );
}
