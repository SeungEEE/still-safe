import React from 'react';
import { LEVEL_META, SCENARIOS } from '../../data/systemData';

export function ScenarioBar({ activeScenarioId, onSelectScenario }) {
  const current = SCENARIOS.find((s) => s.id === activeScenarioId) || SCENARIOS[0];
  const meta = LEVEL_META[current.level];

  return (
    <section className="scenario-dock" aria-label="central/rules.py 기반 시나리오 시뮬레이터">
      {/* 실시간 central/rules.py 판정 및 ESP32 반응 스트립 */}
      <div className="telemetry-strip">
        <div className="telemetry-rule">
          <span className="tag-mono" style={{ color: meta.color }}>central/rules.py</span>
          <code className="rule-expr">{current.ruleExpr}</code>
        </div>
        <div className="telemetry-badges">
          <span className={`mini-pill ${current.gpio.fallDangerHigh ? 'ok' : 'bad'}`}>
            Pi B GPIO17: {current.gpio.fallDangerHigh ? '3.3V HIGH' : '0V LOW!'}
          </span>
          <span className={`mini-pill ${current.gpio.handWarnHigh ? 'ok' : 'warn'}`}>
            Pi A 경고: {current.gpio.handWarnHigh ? 'HIGH' : 'LOW!'}
          </span>
          <span className={`mini-pill ${current.motor ? 'run' : 'bad'}`}>
            모터: {current.motor ? '회전(PWM 255)' : '브레이크 정지'}
          </span>
          <span className={`mini-pill ${current.latched ? 'bad' : 'ok'}`}>
            잠금: {current.latched ? 'LATCH:1' : 'LATCH:0'}
          </span>
          <span className="mini-pill neutral">
            Serial: {current.esp32Serial.tx}
          </span>
        </div>
      </div>

      {/* 5가지 시나리오 버튼 */}
      <div className="scenario-buttons">
        {SCENARIOS.map((sc, idx) => {
          const m = LEVEL_META[sc.level];
          const active = sc.id === activeScenarioId;
          return (
            <button
              key={sc.id}
              type="button"
              className={`scenario-btn ${active ? 'active' : ''}`}
              style={
                active
                  ? { borderColor: m.color, boxShadow: `0 0 18px ${m.color}40`, background: `${m.color}20` }
                  : undefined
              }
              onClick={() => onSelectScenario(sc.id)}
            >
              <div className="sc-btn-top">
                <span className="sc-dot" style={{ background: m.color }} />
                <span className="sc-badge" style={{ color: m.color }}>
                  {idx + 1}. {sc.badge}
                </span>
              </div>
              <div className="sc-title">{sc.title}</div>
            </button>
          );
        })}
      </div>
    </section>
  );
}
