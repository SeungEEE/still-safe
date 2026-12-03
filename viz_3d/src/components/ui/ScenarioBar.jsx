import React from 'react';
import { BUZZER_TEXT, LED_TEXT, LEVEL_META, SCENARIOS } from '../../data/systemData';

export function ScenarioBar({ activeScenarioId, onSelectScenario }) {
  const current = SCENARIOS.find((s) => s.id === activeScenarioId) || SCENARIOS[0];
  const meta = LEVEL_META[current.level];

  return (
    <section className="scenario-dock" aria-label="상황 고르기 (central/rules.py 판단 그대로)">
      {/* 지금 상황: 왜 이 단계인지 한 문장 + 기계 반응 */}
      <div className="telemetry-strip">
        <div className="telemetry-why">
          <span className="level-chip" style={{ background: meta.badgeBg, color: meta.ink, borderColor: meta.border }}>
            {current.level}단계 {meta.name}
          </span>
          <div className="why-text">
            <strong>{current.reasonKo}</strong>
            <code className="rule-expr" title="central/rules.py decide_level">판단: {current.ruleExpr}</code>
          </div>
        </div>
        <div className="telemetry-badges">
          <span className={`mini-pill ${current.motor ? 'run' : 'bad'}`}>
            모터 {current.motor ? '도는 중' : '멈춤'}
          </span>
          <span className={`mini-pill ${current.latched ? 'bad' : 'ok'}`}>
            {current.latched ? '잠금' : '잠금 풀림'}
          </span>
          <span className="mini-pill neutral">LED {LED_TEXT[current.ledMode]}</span>
          <span className="mini-pill neutral">부저 {BUZZER_TEXT[current.buzzerMode]}</span>
        </div>
      </div>

      {/* 상황 버튼 */}
      <div className="scenario-buttons">
        {SCENARIOS.map((sc) => {
          const m = LEVEL_META[sc.level];
          const active = sc.id === activeScenarioId;
          return (
            <button
              key={sc.id}
              type="button"
              className={`scenario-btn ${active ? 'active' : ''}`}
              style={active ? { borderColor: m.color, background: m.badgeBg } : undefined}
              onClick={() => onSelectScenario(sc.id)}
            >
              <div className="sc-btn-top">
                <span className="sc-dot" style={{ background: m.color }} />
                <span className="sc-badge" style={{ color: m.ink }}>
                  {sc.level}단계 {m.name}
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
