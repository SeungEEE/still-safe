import React from 'react';
import {
  COMM_WIRES,
  HARDWARE_NODES,
} from '../../data/systemData';

const KIND_KO = {
  import: '파이썬 import',
  mqtt: 'MQTT',
  serial: '시리얼',
  ws: '웹소켓',
  mjpeg: '영상',
  sim: '시험 도구',
  onnx: '모델 파일',
};

export function InspectorPanel({ selectedItem, scenario, onSelect, onClose, helpOpen, onToggleHelp }) {
  // 아무것도 고르지 않았을 때: 평소에는 작은 안내만 (3D 화면을 가리지 않게)
  if (!selectedItem && !helpOpen) {
    return (
      <button type="button" className="help-chip" onClick={onToggleHelp}>
        <strong>도움말</strong>
        <span>부품이나 선을 누르면 설명이 열려요</span>
      </button>
    );
  }

  if (!selectedItem) {
    const quickWires = [
      COMM_WIRES.find((w) => w.id === 'wire_pia_mqtt'),
      COMM_WIRES.find((w) => w.id === 'wire_pib_mqtt'),
      COMM_WIRES.find((w) => w.id === 'wire_pic_esp32_serial'),
    ].filter(Boolean);

    return (
      <aside className="inspector-panel">
        <div className="inspector-header">
          <div>
            <span className="eyebrow">도움말</span>
            <h2>부품과 선 설명</h2>
          </div>
          <button type="button" className="close-btn" onClick={onToggleHelp} aria-label="닫기">✕</button>
        </div>

        <div className="inspector-body">
          <div className="guide-box">
            <p>
              3D 화면의 <strong>장치, 선, 판단 단계, 코드 파일</strong>을 누르면 하는 일, 연결, 실제 코드와 메시지가 나와요.
              Pi끼리는 <strong>랜선 MQTT로만</strong> 연결돼 있고, 기계(모터)는 <strong>ESP32만</strong> 움직여요.
            </p>
            <ul className="hint-list">
              <li>왼쪽 드래그: 돌리기 · 오른쪽 드래그: 옮기기 · 휠: 크게/작게</li>
              <li><code>1</code> <code>2</code> <code>3</code>: 화면 바꾸기 · <code>R</code>: 시점 처음으로 · <code>Esc</code>: 닫기</li>
              <li>아래 버튼으로 상황을 바꾸면 선 색, LED, 모터, 화면이 같이 바뀌어요</li>
            </ul>
          </div>

          <div className="section-block">
            <div className="section-label">중요한 연결</div>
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
            <div className="section-label">장치</div>
            <div className="quick-grid">
              {['pi_a', 'pi_b', 'pi_d', 'pi_c', 'esp32'].map((nid) => {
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
                    <strong>{n.name}</strong>
                  </button>
                );
              })}
            </div>
          </div>

          <div className="section-block">
            <div className="section-label">지금 중앙 상태 (stillsafe/central/state)</div>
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
            <span className="status-label">지금 상황에서</span>
            <strong style={{ color: dyn.color }}>{dyn.statusText}</strong>
          </div>

          <div className="route-card">
            <div className="route-end">
              <span className="route-tag">보내는 쪽</span>
              <strong>{wire.fromNode}</strong>
              <code>{wire.fromPin}</code>
            </div>
            <div className="route-arrow">➜</div>
            <div className="route-end">
              <span className="route-tag">받는 쪽</span>
              <strong>{wire.toNode}</strong>
              <code>{wire.toPin}</code>
            </div>
          </div>

          <div className="safety-callout">
            <div className="safety-callout-title">끊기거나 고장 나면</div>
            <p>{wire.dualSafetyNote}</p>
          </div>

          <div className="section-block">
            <div className="section-label">주고받는 내용</div>
            <pre className="code-block">{wire.codeBlock}</pre>
          </div>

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
            <div className="section-label">하는 일</div>
            <p className="summary-text">{node.summary}</p>
            <div className="io-box">{node.ioSpec}</div>
          </div>

          <div className="section-block">
            <div className="section-label">연결 · 핀</div>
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
            <div className="section-label">코드에서 하는 일</div>
            <ul className="plain-list">
              {node.classesAndFuncs.map((fn) => (
                <li key={fn}>{fn}</li>
              ))}
            </ul>
          </div>

          <div className="section-block">
            <div className="section-label">코드 · 메시지 예</div>
            <pre className="code-block">{node.codeSample}</pre>
          </div>

          <div className="section-block">
            <div className="section-label">근거 파일</div>
            <div className="file-tags">
              {node.files.map((f) => (
                <code key={f} className="file-pill">{f}</code>
              ))}
            </div>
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
              {Number(st.step)}단계 · {st.latencyMs}
            </span>
            <h2>{st.name}</h2>
            <div className="header-sub">{st.koName}</div>
          </div>
          <button type="button" className="close-btn" onClick={onClose} aria-label="닫기">✕</button>
        </div>

        <div className="inspector-body">
          <div className="section-block">
            <div className="section-label">하는 일</div>
            <p className="summary-text">{st.summary}</p>
          </div>

          <div className="route-card">
            <div className="route-end">
              <span className="route-tag">들어감</span>
              <code>{st.tensorIn}</code>
            </div>
            <div className="route-arrow">➜</div>
            <div className="route-end">
              <span className="route-tag">나옴</span>
              <code>{st.tensorOut}</code>
            </div>
          </div>

          <div className="section-block">
            <div className="section-label">지금 상황의 값</div>
            <div className="metric-grid">
              <div className="metric-cell">
                <span>작업 구역 인원</span>
                <strong>{ai.people} 명</strong>
              </div>
              <div className="metric-cell">
                <span>몸통 각도</span>
                <strong>{ai.torsoDeg}°</strong>
              </div>
              <div className="metric-cell">
                <span>세로/가로 비율</span>
                <strong>{ai.aspectRatio}</strong>
              </div>
              <div className="metric-cell">
                <span>상태 / 누움</span>
                <strong style={{ color: ai.fallConfirmed ? '#f04452' : '#03b26c' }}>
                  {ai.fsmState} ({ai.lyingSec}s)
                </strong>
              </div>
            </div>
            <div className="prob-bar-box">
              <span>모델 판단 (ARFDNetLite):</span>
              <code>
                normal {(ai.probs[0] * 100).toFixed(0)}% · falling {(ai.probs[1] * 100).toFixed(0)}% · fallen{' '}
                {(ai.probs[2] * 100).toFixed(0)}%
              </code>
            </div>
          </div>

          <div className="section-block">
            <div className="section-label">코드</div>
            <code className="file-pill">{st.file}</code>
            <div className="io-box" style={{ marginTop: 8 }}>{st.func}</div>
            <pre className="code-block" style={{ marginTop: 8 }}>{st.codeSample}</pre>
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
            <span className="eyebrow" style={{ color: node.color }}>코드 파일</span>
            <h2>{node.label}</h2>
          </div>
          <button type="button" className="close-btn" onClick={onClose} aria-label="닫기">✕</button>
        </div>

        <div className="inspector-body">
          <div className="section-block">
            <div className="section-label">하는 일</div>
            <p className="summary-text">{node.summary}</p>
          </div>

          <div className="section-block">
            <div className="section-label">주요 이름 · 값</div>
            <ul className="mono-list">
              {node.exports.map((ex) => (
                <li key={ex}><code>{ex}</code></li>
              ))}
            </ul>
          </div>

          <div className="section-block">
            <div className="section-label">연결 ({edges.length}개)</div>
            <div className="pin-table">
              {edges.map((e) => (
                <div key={e.id} className="pin-row">
                  <code className="pin-name" style={{ color: e.color }}>{KIND_KO[e.kind] || e.kind}</code>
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

    return (
      <aside className="inspector-panel">
        <div className="inspector-header">
          <div>
            <span className="eyebrow" style={{ color: edge.color }}>연결 · {KIND_KO[edge.kind] || edge.kind}</span>
            <h2>{edge.label}</h2>
          </div>
          <button type="button" className="close-btn" onClick={onClose} aria-label="닫기">✕</button>
        </div>

        <div className="inspector-body">
          <div className="route-card">
            <div className="route-end">
              <span className="route-tag">출발</span>
              <strong>{edge.fromNode.label}</strong>
            </div>
            <div className="route-arrow">➜</div>
            <div className="route-end">
              <span className="route-tag">도착</span>
              <strong>{edge.toNode.label}</strong>
            </div>
          </div>

          <div className="section-block">
            <div className="section-label">출발 파일이 하는 일</div>
            <p className="summary-text">{edge.fromNode.summary}</p>
          </div>

          <div className="section-block">
            <div className="section-label">도착 파일이 하는 일</div>
            <p className="summary-text">{edge.toNode.summary}</p>
          </div>

        </div>
      </aside>
    );
  }

  return null;
}
