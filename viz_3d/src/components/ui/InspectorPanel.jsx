import React from 'react';
import {
  COMM_WIRES,
  HARDWARE_NODES,
  LEVEL_META,
} from '../../data/systemData';

export function InspectorPanel({ selectedItem, scenario, onSelect, onClose }) {
  // 아무것도 선택되지 않았을 때 안내 & 빠른 탐색 패널
  if (!selectedItem) {
    const quickWires = [
      COMM_WIRES.find((w) => w.id === 'wire_pib_backup'),
      COMM_WIRES.find((w) => w.id === 'wire_pic_esp32_serial'),
      COMM_WIRES.find((w) => w.id === 'wire_pib_mqtt'),
    ].filter(Boolean);

    return (
      <aside className="inspector-panel">
        <div className="inspector-header">
          <div>
            <span className="eyebrow">INTERACTIVE INSPECTOR</span>
            <h2>보드 · 통신선 상세 인스펙터</h2>
          </div>
        </div>

        <div className="inspector-body">
          <div className="guide-box">
            <p>
              3D 화면의 <strong>보드, 액추에이터, 통신선, AI 파이프라인 블록, 코드 파일</strong>을 클릭하면
              실제 코드베이스에서 추출한 핀 번호·토픽·JSON 스키마·이중 안전 설계를 확인할 수 있습니다.
            </p>
            <ul className="hint-list">
              <li>마우스 좌클릭 드래그: 3D 회전 / 우클릭: 이동 / 휠: 확대·축소</li>
              <li>단축키 <code>1</code> <code>2</code> <code>3</code>: 3가지 3D 뷰 즉시 전환</li>
              <li>단축키 <code>R</code>: 현재 뷰 카메라 시점 초기화</li>
            </ul>
          </div>

          <div className="section-block">
            <div className="section-label">핵심 안전 통신선 바로 보기</div>
            <div className="quick-list">
              {quickWires.map((w) => {
                const dyn = w.getDynamicState(scenario);
                return (
                  <button
                    key={w.id}
                    type="button"
                    className="quick-chip"
                    onClick={() => onSelect({ type: 'wire', id: w.id, data: w, dynamicState: dyn })}
                  >
                    <span className="chip-dot" style={{ background: dyn.color }} />
                    <div>
                      <strong>{w.shortLabel}</strong>
                      <small>{dyn.statusText}</small>
                    </div>
                  </button>
                );
              })}
            </div>
          </div>

          <div className="section-block">
            <div className="section-label">핵심 하드웨어 노드 바로 보기</div>
            <div className="quick-grid">
              {['pi_a', 'pi_b', 'pi_c', 'esp32'].map((nid) => {
                const n = HARDWARE_NODES[nid];
                return (
                  <button
                    key={nid}
                    type="button"
                    className="quick-card"
                    style={{ borderColor: `${n.color}55` }}
                    onClick={() => onSelect({ type: 'node', id: nid, data: n })}
                  >
                    <span className="badge-mini" style={{ color: n.color }}>{n.badge}</span>
                    <strong>{n.name.split('·')[0].trim()}</strong>
                  </button>
                );
              })}
            </div>
          </div>

          <div className="section-block">
            <div className="section-label">현재 시나리오 실시간 MQTT 상태</div>
            <pre className="code-block">
              {JSON.stringify(scenario.centralState, null, 2)}
            </pre>
          </div>
        </div>
      </aside>
    );
  }

  // 1) 통신선 클릭 시
  if (selectedItem.type === 'wire') {
    const wire = selectedItem.data;
    const dyn = wire.getDynamicState(scenario);

    return (
      <aside className="inspector-panel">
        <div className="inspector-header">
          <div>
            <span className="eyebrow" style={{ color: dyn.color }}>{wire.protocol}</span>
            <h2>{wire.label}</h2>
          </div>
          <button type="button" className="close-btn" onClick={onClose} aria-label="닫기">✕</button>
        </div>

        <div className="inspector-body">
          <div className="status-banner" style={{ borderColor: `${dyn.color}55`, background: `${dyn.color}12` }}>
            <span className="status-label">현재 시나리오 실시간 신호</span>
            <strong style={{ color: dyn.color }}>{dyn.statusText}</strong>
          </div>

          <div className="route-card">
            <div className="route-end">
              <span className="route-tag">송신 (TX)</span>
              <strong>{wire.fromNode}</strong>
              <code>{wire.fromPin}</code>
            </div>
            <div className="route-arrow">➜</div>
            <div className="route-end">
              <span className="route-tag">수신 (RX)</span>
              <strong>{wire.toNode}</strong>
              <code>{wire.toPin}</code>
            </div>
          </div>

          <div className="section-block">
            <div className="section-label">실제 프로토콜 · 스키마 · 명령어 코드</div>
            <pre className="code-block">{wire.codeBlock}</pre>
          </div>

          <div className="safety-callout">
            <div className="safety-callout-title">이중 안전 설계 (Dual-Safety Fail-Safe)</div>
            <p>{wire.dualSafetyNote}</p>
          </div>

          {wire.category === 'gpio' && (
            <div className="section-block">
              <div className="section-label">Active-Low Fail-Safe 전압 규약</div>
              <div className="voltage-table">
                <div className="v-row safe">
                  <span>HIGH (3.3V)</span>
                  <span>정상 / 안전 (추론·감시 정상 가동 중)</span>
                </div>
                <div className="v-row danger">
                  <span>LOW (0V)</span>
                  <span>위험 확정 · 단선 · 부팅 · 프로세스 크래시 → ESP32 즉시 차단</span>
                </div>
              </div>
            </div>
          )}
        </div>
      </aside>
    );
  }

  // 2) 하드웨어 보드 / 액추에이터 클릭 시
  if (selectedItem.type === 'node') {
    const node = selectedItem.data;

    return (
      <aside className="inspector-panel">
        <div className="inspector-header">
          <div>
            <span className="eyebrow" style={{ color: node.color }}>{node.badge}</span>
            <h2>{node.name}</h2>
            <div className="header-sub">{node.subtitle}</div>
          </div>
          <button type="button" className="close-btn" onClick={onClose} aria-label="닫기">✕</button>
        </div>

        <div className="inspector-body">
          <div className="section-block">
            <div className="section-label">실제 프로젝트 파일 경로</div>
            <div className="file-tags">
              {node.files.map((f) => (
                <code key={f} className="file-pill">{f}</code>
              ))}
            </div>
          </div>

          <div className="section-block">
            <div className="section-label">핵심 역할 및 입출력 규격</div>
            <p className="summary-text">{node.summary}</p>
            <div className="io-box">{node.ioSpec}</div>
          </div>

          <div className="section-block">
            <div className="section-label">핵심 클래스 · 함수</div>
            <ul className="mono-list">
              {node.classesAndFuncs.map((fn) => (
                <li key={fn}><code>{fn}</code></li>
              ))}
            </ul>
          </div>

          <div className="section-block">
            <div className="section-label">실제 핀맵 & 인터페이스</div>
            <div className="pin-table">
              {node.pinout.map((p) => (
                <div key={p.pin} className="pin-row">
                  <code className="pin-name">{p.pin}</code>
                  <div>
                    <strong>{p.role}</strong>
                    <small>{p.spec}</small>
                  </div>
                </div>
              ))}
            </div>
          </div>

          <div className="section-block">
            <div className="section-label">핵심 구현 코드 발췌</div>
            <pre className="code-block">{node.codeSample}</pre>
          </div>
        </div>
      </aside>
    );
  }

  // 3) View 2 AI 파이프라인 블록 클릭 시
  if (selectedItem.type === 'ai_stage') {
    const st = selectedItem.data;
    const ai = scenario.aiPipeline;

    return (
      <aside className="inspector-panel">
        <div className="inspector-header">
          <div>
            <span className="eyebrow" style={{ color: st.color }}>
              STAGE {st.step} · {st.latencyMs}
            </span>
            <h2>{st.name}</h2>
            <div className="header-sub">{st.koName}</div>
          </div>
          <button type="button" className="close-btn" onClick={onClose} aria-label="닫기">✕</button>
        </div>

        <div className="inspector-body">
          <div className="section-block">
            <div className="section-label">실제 모듈 & 함수</div>
            <code className="file-pill">{st.file}</code>
            <div className="io-box" style={{ marginTop: 8 }}>{st.func}</div>
          </div>

          <div className="route-card">
            <div className="route-end">
              <span className="route-tag">입력 텐서</span>
              <code>{st.tensorIn}</code>
            </div>
            <div className="route-arrow">➜</div>
            <div className="route-end">
              <span className="route-tag">출력 텐서</span>
              <code>{st.tensorOut}</code>
            </div>
          </div>

          <div className="section-block">
            <div className="section-label">현재 시나리오 실시간 추론 값</div>
            <div className="metric-grid">
              <div className="metric-cell">
                <span>인원 (ROI)</span>
                <strong>{ai.people} 명</strong>
              </div>
              <div className="metric-cell">
                <span>몸통 각도</span>
                <strong>{ai.torsoDeg}°</strong>
              </div>
              <div className="metric-cell">
                <span>종횡비 (H/W)</span>
                <strong>{ai.aspectRatio}</strong>
              </div>
              <div className="metric-cell">
                <span>FSM / 누움</span>
                <strong style={{ color: ai.fallConfirmed ? '#f04452' : '#03b26c' }}>
                  {ai.fsmState} ({ai.lyingSec}s)
                </strong>
              </div>
            </div>
            <div className="prob-bar-box">
              <span>ARFDNetLite 확률:</span>
              <code>
                normal {(ai.probs[0] * 100).toFixed(0)}% · falling {(ai.probs[1] * 100).toFixed(0)}% · fallen{' '}
                {(ai.probs[2] * 100).toFixed(0)}%
              </code>
            </div>
          </div>

          <div className="section-block">
            <div className="section-label">동작 로직 요약</div>
            <p className="summary-text">{st.summary}</p>
          </div>

          <div className="section-block">
            <div className="section-label">실제 구현 코드</div>
            <pre className="code-block">{st.codeSample}</pre>
          </div>
        </div>
      </aside>
    );
  }

  // 4) View 3 코드베이스 파일 노드 클릭 시
  if (selectedItem.type === 'code_node') {
    const node = selectedItem.data;
    const edges = selectedItem.edges || [];

    return (
      <aside className="inspector-panel">
        <div className="inspector-header">
          <div>
            <span className="eyebrow" style={{ color: node.color }}>MODULE · {node.cluster.toUpperCase()}/</span>
            <h2>{node.label}</h2>
          </div>
          <button type="button" className="close-btn" onClick={onClose} aria-label="닫기">✕</button>
        </div>

        <div className="inspector-body">
          <div className="section-block">
            <div className="section-label">모듈 역할 요약</div>
            <p className="summary-text">{node.summary}</p>
          </div>

          <div className="section-block">
            <div className="section-label">주요 Export · 상수 · 엔트리포인트</div>
            <ul className="mono-list">
              {node.exports.map((ex) => (
                <li key={ex}><code>{ex}</code></li>
              ))}
            </ul>
          </div>

          <div className="section-block">
            <div className="section-label">연결된 의존성 및 프로토콜 ({edges.length}건)</div>
            <div className="pin-table">
              {edges.map((e) => (
                <div key={e.id} className="pin-row">
                  <code className="pin-name" style={{ color: e.color }}>{e.kind.toUpperCase()}</code>
                  <div>
                    <strong>{e.label}</strong>
                    <small>{e.fromLabel} → {e.toLabel}</small>
                  </div>
                </div>
              ))}
            </div>
          </div>
        </div>
      </aside>
    );
  }

  // 5) View 3 코드베이스 엣지 클릭 시
  if (selectedItem.type === 'code_edge') {
    const edge = selectedItem.data;
    const meta = LEVEL_META[scenario.level];

    return (
      <aside className="inspector-panel">
        <div className="inspector-header">
          <div>
            <span className="eyebrow" style={{ color: edge.color }}>DEPENDENCY · {edge.kind.toUpperCase()}</span>
            <h2>{edge.label}</h2>
          </div>
          <button type="button" className="close-btn" onClick={onClose} aria-label="닫기">✕</button>
        </div>

        <div className="inspector-body">
          <div className="route-card">
            <div className="route-end">
              <span className="route-tag">출발 모듈</span>
              <strong>{edge.fromNode.label}</strong>
            </div>
            <div className="route-arrow">➜</div>
            <div className="route-end">
              <span className="route-tag">도착 모듈</span>
              <strong>{edge.toNode.label}</strong>
            </div>
          </div>

          <div className="section-block">
            <div className="section-label">출발 모듈 설명</div>
            <p className="summary-text">{edge.fromNode.summary}</p>
          </div>

          <div className="section-block">
            <div className="section-label">도착 모듈 설명</div>
            <p className="summary-text">{edge.toNode.summary}</p>
          </div>

          <div className="status-banner" style={{ borderColor: meta.border, background: meta.badgeBg }}>
            <span className="status-label">현재 시나리오 시스템 레벨</span>
            <strong style={{ color: meta.ink }}>
              Level {scenario.level} ({scenario.reason})
            </strong>
          </div>
        </div>
      </aside>
    );
  }

  return null;
}
