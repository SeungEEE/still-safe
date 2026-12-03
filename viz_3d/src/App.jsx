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
  const [helpOpen, setHelpOpen] = useState(false);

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
        setHelpOpen(false);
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
          camera={{ position: [0.5, 15.5, 19.6], fov: 32, near: 0.1, far: 160 }}
          onPointerMissed={() => setSelectedItem(null)}
        >
          <color attach="background" args={['#f2f4f6']} />
          <fog attach="fog" args={['#f2f4f6', 40, 90]} />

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
            {activeView === 1 && '선 색 (선을 누르면 설명)'}
            {activeView === 2 && 'Pi B 한 번 판단에 걸리는 시간 (약 94ms, 초당 10번)'}
            {activeView === 3 && '연결 색'}
          </div>
          {activeView === 1 && (
            <div className="legend-items">
              <span><i style={{ background: '#3182f6' }} /> MQTT (랜선, :1883)</span>
              <span><i style={{ background: '#d97706' }} /> USB 시리얼 (ESP32)</span>
              <span><i style={{ background: '#7c3aed' }} /> 웹소켓 :9001 · 스피커</span>
              <span><i style={{ background: '#0d9488' }} /> 카메라 영상 :8000/:8001</span>
              <span><i style={{ background: '#ea580c' }} /> 모터</span>
              <span><i style={{ background: '#fe9800' }} /> 경고 / <i style={{ background: '#f04452' }} /> 위험·끊김</span>
            </div>
          )}
          {activeView === 2 && (
            <div className="legend-items">
              <span><i style={{ background: '#0d9488' }} /> 크기 맞추기 (~7.6ms)</span>
              <span><i style={{ background: '#4f46e5' }} /> 관절 찾기 YOLO (~85ms)</span>
              <span><i style={{ background: '#03b26c' }} /> 자세 숫자 38개 (~0.3ms)</span>
              <span><i style={{ background: '#ea580c' }} /> 2초 흐름 분류 (~0.6ms)</span>
              <span><i style={{ background: '#f04452' }} /> 누움 5초 확정 (~0.1ms)</span>
            </div>
          )}
          {activeView === 3 && (
            <div className="legend-items">
              <span><i style={{ background: '#2dd4bf' }} /> 파이썬 import · 영상</span>
              <span><i style={{ background: '#38bdf8' }} /> MQTT</span>
              <span><i style={{ background: '#fbbf24' }} /> USB 시리얼</span>
              <span><i style={{ background: '#a855f7' }} /> 웹소켓 :9001</span>
              <span><i style={{ background: '#94a3b8' }} /> 시험 도구</span>
            </div>
          )}
        </div>

        <InspectorPanel
          selectedItem={selectedItem}
          scenario={scenario}
          onSelect={setSelectedItem}
          onClose={() => setSelectedItem(null)}
          helpOpen={helpOpen}
          onToggleHelp={() => setHelpOpen((v) => !v)}
        />
      </main>

      <ScenarioBar
        activeScenarioId={activeScenarioId}
        onSelectScenario={setActiveScenarioId}
      />
    </div>
  );
}
