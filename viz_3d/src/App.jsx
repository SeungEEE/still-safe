import React, { useEffect, useMemo, useState } from 'react';
import { Canvas } from '@react-three/fiber';
import { SCENARIOS } from './data/systemData';
import { CameraRig } from './components/three/CameraRig';
import { View1DigitalTwin } from './components/three/View1DigitalTwin';
import { View2AiPipelineXRay } from './components/three/View2AiPipelineXRay';
import { View3CodebaseGraph } from './components/three/View3CodebaseGraph';
import { TopBar } from './components/ui/TopBar';
import { InspectorPanel } from './components/ui/InspectorPanel';
import { ScenarioBar } from './components/ui/ScenarioBar';

export default function App() {
  const [activeView, setActiveView] = useState(1);
  const [activeScenarioId, setActiveScenarioId] = useState('normal');
  const [selectedItem, setSelectedItem] = useState(null);
  const [wireFilter, setWireFilter] = useState('all');
  const [resetNonce, setResetNonce] = useState(0);

  const scenario = useMemo(
    () => SCENARIOS.find((s) => s.id === activeScenarioId) || SCENARIOS[0],
    [activeScenarioId]
  );

  // 키보드 단축키: 1, 2, 3 (뷰 전환), R (카메라 초기화), Escape (인스펙터 닫기)
  useEffect(() => {
    const onKeyDown = (e) => {
      if (e.target.tagName === 'INPUT' || e.target.tagName === 'TEXTAREA') return;
      if (e.key === '1') {
        setActiveView(1);
        setSelectedItem(null);
      } else if (e.key === '2') {
        setActiveView(2);
        setSelectedItem(null);
      } else if (e.key === '3') {
        setActiveView(3);
        setSelectedItem(null);
      } else if (e.key === 'r' || e.key === 'R') {
        setResetNonce((n) => n + 1);
      } else if (e.key === 'Escape') {
        setSelectedItem(null);
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, []);

  const handleChangeView = (viewId) => {
    setActiveView(viewId);
    setSelectedItem(null);
  };

  return (
    <div className="app-shell">
      <TopBar
        activeView={activeView}
        onChangeView={handleChangeView}
        scenario={scenario}
        wireFilter={wireFilter}
        onChangeWireFilter={setWireFilter}
        onResetCamera={() => setResetNonce((n) => n + 1)}
      />

      <main className="viewport-area">
        <Canvas
          shadows
          dpr={[1, 2]}
          camera={{ position: [0.5, 11.2, 14.2], fov: 44, near: 0.1, far: 120 }}
          onPointerMissed={() => setSelectedItem(null)}
        >
          <color attach="background" args={['#f2f4f6']} />
          <fog attach="fog" args={['#f2f4f6', 28, 60]} />

          {/* 밝고 깨끗한 스튜디오 라이트 조명 (web/ #f2f4f6 배경과 자연스럽게 조화) */}
          <ambientLight intensity={0.95} />
          <hemisphereLight args={['#ffffff', '#dce2ea', 0.85]} />
          <directionalLight
            position={[10, 20, 14]}
            intensity={1.45}
            castShadow
            shadow-mapSize-width={1024}
            shadow-mapSize-height={1024}
          />
          <directionalLight position={[-12, 12, -10]} intensity={0.45} color="#e8f3ff" />

          <CameraRig activeView={activeView} resetNonce={resetNonce} />

          {activeView === 1 && (
            <View1DigitalTwin
              scenario={scenario}
              selectedItem={selectedItem}
              onSelect={setSelectedItem}
              wireFilter={wireFilter}
            />
          )}

          {activeView === 2 && (
            <View2AiPipelineXRay
              scenario={scenario}
              selectedItem={selectedItem}
              onSelect={setSelectedItem}
            />
          )}

          {activeView === 3 && (
            <View3CodebaseGraph
              selectedItem={selectedItem}
              onSelect={setSelectedItem}
            />
          )}
        </Canvas>

        {/* 좌측 하단 프로토콜 범례 (View 1, 3) */}
        <div className="legend-card">
          <div className="legend-title">
            {activeView === 1 && '실제 배선 · 프로토콜 범례 (클릭 가능)'}
            {activeView === 2 && 'Pi B ONNX 10 FPS 추론 예산 (93.84 ms)'}
            {activeView === 3 && '모듈 의존성 · 런타임 통신 범례'}
          </div>
          {activeView === 1 && (
            <div className="legend-items">
              <span><i style={{ background: '#03b26c' }} /> GPIO 3.3V 안전 / <i style={{ background: '#f04452' }} /> 0V 차단</span>
              <span><i style={{ background: '#3182f6' }} /> MQTT TCP :1883</span>
              <span><i style={{ background: '#d97706' }} /> USB Serial 115200</span>
              <span><i style={{ background: '#7c3aed' }} /> WebSocket :9001</span>
              <span><i style={{ background: '#0d9488' }} /> MJPEG :8000 / :8001</span>
              <span><i style={{ background: '#ea580c' }} /> L293D PWM 모터 구동</span>
            </div>
          )}
          {activeView === 2 && (
            <div className="legend-items">
              <span><i style={{ background: '#0d9488' }} /> letterbox 320×320 (~7.55 ms)</span>
              <span><i style={{ background: '#4f46e5' }} /> YOLOv11n-pose INT8 (~85.12 ms)</span>
              <span><i style={{ background: '#03b26c' }} /> 38D 피처 변환 (~0.43 ms)</span>
              <span><i style={{ background: '#ea580c' }} /> ARFDNetLite ONNX (~0.63 ms)</span>
              <span><i style={{ background: '#f04452' }} /> 3-State FSM + 5초 확정 (~0.10 ms)</span>
            </div>
          )}
          {activeView === 3 && (
            <div className="legend-items">
              <span><i style={{ background: '#0d9488' }} /> Python import (common/·core/)</span>
              <span><i style={{ background: '#3182f6' }} /> MQTT 토픽 발행/구독</span>
              <span><i style={{ background: '#d97706' }} /> USB Serial / 시뮬레이터</span>
              <span><i style={{ background: '#e11d48' }} /> GPIO 하드웨어 직통 백업</span>
              <span><i style={{ background: '#7c3aed' }} /> WebSocket :9001 관제</span>
            </div>
          )}
        </div>

        <InspectorPanel
          selectedItem={selectedItem}
          scenario={scenario}
          onSelect={setSelectedItem}
          onClose={() => setSelectedItem(null)}
        />
      </main>

      <ScenarioBar
        activeScenarioId={activeScenarioId}
        onSelectScenario={setActiveScenarioId}
      />
    </div>
  );
}
