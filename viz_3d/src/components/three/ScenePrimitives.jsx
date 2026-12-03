import React, { useEffect, useMemo, useRef, useState } from 'react';
import * as THREE from 'three';
import { useFrame } from '@react-three/fiber';
import {
  createEsp32PcbTexture,
  createLabelTexture,
  createPiPcbTexture,
  drawControlMonitorCanvas,
} from '../../utils/canvasTextures';
import { LEVEL_META } from '../../data/systemData';

/**
 * 3D 공간용 CanvasTexture 빌보드 라벨 (외부 폰트 CDN 0개)
 */
export function CanvasLabel({
  position = [0, 0, 0],
  title,
  subtitle = '',
  badge = '',
  accent = '#38bdf8',
  scale = [2.6, 0.76],
  onClick,
}) {
  const tex = useMemo(
    () => createLabelTexture({ title, subtitle, badge, accent }),
    [title, subtitle, badge, accent]
  );

  useEffect(() => () => tex.dispose(), [tex]);

  return (
    <sprite
      position={position}
      scale={[scale[0], scale[1], 1]}
      onClick={
        onClick
          ? (e) => {
              e.stopPropagation();
              onClick();
            }
          : undefined
      }
    >
      <spriteMaterial map={tex} transparent depthWrite={false} />
    </sprite>
  );
}

/**
 * 호버/선택 테두리 글로우 베이스 패드
 */
function SelectionPad({ width, depth, color, selected, hovered }) {
  if (!selected && !hovered) return null;
  return (
    <mesh position={[0, 0.02, 0]} rotation={[-Math.PI / 2, 0, 0]}>
      <ringGeometry args={[Math.max(width, depth) * 0.56, Math.max(width, depth) * 0.62, 40]} />
      <meshBasicMaterial
        color={selected ? '#3182f6' : color}
        transparent
        opacity={selected ? 0.85 : 0.5}
        side={THREE.DoubleSide}
      />
    </mesh>
  );
}

/**
 * Raspberry Pi 4 Model B 입체 PCB 모델 (Pi A / Pi B / Pi C 공용)
 */
export function RaspberryPiBoard({
  position,
  rotation = [0, 0, 0],
  name,
  role,
  badge,
  pinsText,
  accent = '#38bdf8',
  hasCamera = false,
  isBroker = false,
  statusOk = true,
  alertColor = null,
  selected = false,
  onSelect,
}) {
  const [hovered, setHovered] = useState(false);
  const ledRef = useRef();
  const brokerRingRef = useRef();

  const pcbTex = useMemo(
    () => createPiPcbTexture({ name, role, accent, pinsText }),
    [name, role, accent, pinsText]
  );
  useEffect(() => () => pcbTex.dispose(), [pcbTex]);

  useFrame(({ clock }) => {
    const t = clock.getElapsedTime();
    if (ledRef.current) {
      const pulse = statusOk ? 0.7 + 0.3 * Math.sin(t * 4.5) : (Math.floor(t * 8) % 2 ? 1.0 : 0.1);
      ledRef.current.material.emissiveIntensity = pulse * 2.2;
    }
    if (brokerRingRef.current) {
      brokerRingRef.current.rotation.z = t * 0.6;
    }
  });

  const pinRows = useMemo(() => {
    const arr = [];
    for (let i = 0; i < 20; i++) {
      arr.push(-0.92 + i * 0.088);
    }
    return arr;
  }, []);

  const borderGlow = alertColor || (selected ? '#3182f6' : hovered ? accent : null);

  return (
    <group
      position={position}
      rotation={rotation}
      onPointerOver={(e) => {
        e.stopPropagation();
        setHovered(true);
        document.body.style.cursor = 'pointer';
      }}
      onPointerOut={() => {
        setHovered(false);
        document.body.style.cursor = 'auto';
      }}
      onClick={(e) => {
        e.stopPropagation();
        onSelect();
      }}
    >
      {/* 알루미늄 스탠드오프 마운트 베이스 */}
      <mesh position={[0, 0.08, 0]} castShadow receiveShadow>
        <boxGeometry args={[2.9, 0.12, 2.0]} />
        <meshStandardMaterial color="#d5dce4" roughness={0.45} metalness={0.3} />
      </mesh>

      {/* PCB 기판 */}
      <mesh position={[0, 0.22, 0]} castShadow receiveShadow>
        <boxGeometry args={[2.75, 0.1, 1.85]} />
        <meshStandardMaterial
          map={pcbTex}
          roughness={0.38}
          metalness={0.22}
          emissive={borderGlow ? borderGlow : '#000000'}
          emissiveIntensity={borderGlow ? (selected ? 0.25 : 0.14) : 0}
        />
      </mesh>

      {/* Broadcom SoC 히트싱크 */}
      <mesh position={[-0.25, 0.35, 0.08]} castShadow>
        <boxGeometry args={[0.56, 0.16, 0.56]} />
        <meshStandardMaterial color="#cbd5e1" metalness={0.85} roughness={0.25} />
      </mesh>
      {/* LPDDR4 RAM 칩 */}
      <mesh position={[0.35, 0.31, 0.1]} castShadow>
        <boxGeometry args={[0.38, 0.08, 0.26]} />
        <meshStandardMaterial color="#1e293b" roughness={0.5} metalness={0.3} />
      </mesh>

      {/* RJ45 이더넷 + 듀얼 USB-A 스택 (우측 엣지) */}
      <mesh position={[1.18, 0.44, -0.42]} castShadow>
        <boxGeometry args={[0.48, 0.34, 0.44]} />
        <meshStandardMaterial color="#94a3b8" metalness={0.82} roughness={0.25} />
      </mesh>
      <mesh position={[1.18, 0.44, 0.12]} castShadow>
        <boxGeometry args={[0.46, 0.34, 0.36]} />
        <meshStandardMaterial color="#60a5fa" metalness={0.65} roughness={0.3} />
      </mesh>
      <mesh position={[1.18, 0.44, 0.56]} castShadow>
        <boxGeometry args={[0.46, 0.34, 0.36]} />
        <meshStandardMaterial color="#94a3b8" metalness={0.8} roughness={0.28} />
      </mesh>

      {/* USB-C 전원 & Micro-HDMI 포트 (하단 엣지) */}
      <mesh position={[-0.9, 0.31, 0.88]}>
        <boxGeometry args={[0.26, 0.12, 0.16]} />
        <meshStandardMaterial color="#cbd5e1" metalness={0.85} roughness={0.2} />
      </mesh>
      <mesh position={[-0.4, 0.31, 0.88]}>
        <boxGeometry args={[0.22, 0.1, 0.16]} />
        <meshStandardMaterial color="#cbd5e1" metalness={0.85} roughness={0.2} />
      </mesh>

      {/* 40-Pin (2×20) 골드 GPIO 헤더 */}
      <group position={[-0.1, 0.3, -0.74]}>
        <mesh>
          <boxGeometry args={[1.82, 0.08, 0.2]} />
          <meshStandardMaterial color="#0f172a" roughness={0.7} />
        </mesh>
        {pinRows.map((px, i) => (
          <React.Fragment key={i}>
            <mesh position={[px, 0.1, -0.04]}>
              <cylinderGeometry args={[0.015, 0.015, 0.18, 6]} />
              <meshStandardMaterial
                color={i === 5 || i === 6 || i === 7 ? accent : '#facc15'}
                metalness={0.9}
                roughness={0.2}
                emissive={i === 5 || i === 6 ? accent : '#000000'}
                emissiveIntensity={i === 5 || i === 6 ? 1.0 : 0}
              />
            </mesh>
            <mesh position={[px, 0.1, 0.04]}>
              <cylinderGeometry args={[0.015, 0.015, 0.18, 6]} />
              <meshStandardMaterial color="#facc15" metalness={0.9} roughness={0.2} />
            </mesh>
          </React.Fragment>
        ))}
      </group>

      {/* 상태 LED */}
      <mesh ref={ledRef} position={[-1.18, 0.31, 0.55]}>
        <sphereGeometry args={[0.06, 12, 12]} />
        <meshStandardMaterial
          color={statusOk ? '#22c55e' : '#ef4444'}
          emissive={statusOk ? '#22c55e' : '#ef4444'}
          emissiveIntensity={1.8}
        />
      </mesh>

      {/* AI 카메라 모듈 (Pi A / Pi B) */}
      {hasCamera && (
        <group position={[-1.2, 0.62, -0.05]}>
          {/* 카메라 스탠드 */}
          <mesh position={[0, -0.22, 0]}>
            <cylinderGeometry args={[0.05, 0.07, 0.45, 10]} />
            <meshStandardMaterial color="#334155" metalness={0.6} roughness={0.4} />
          </mesh>
          {/* 카메라 PCB + 렌즈 배럴 */}
          <mesh castShadow>
            <boxGeometry args={[0.42, 0.42, 0.14]} />
            <meshStandardMaterial color="#0f172a" roughness={0.4} metalness={0.4} />
          </mesh>
          <mesh position={[0, 0, 0.12]} rotation={[Math.PI / 2, 0, 0]}>
            <cylinderGeometry args={[0.13, 0.15, 0.16, 18]} />
            <meshStandardMaterial color="#1e293b" metalness={0.7} roughness={0.2} />
          </mesh>
          <mesh position={[0, 0, 0.21]} rotation={[Math.PI / 2, 0, 0]}>
            <cylinderGeometry args={[0.09, 0.09, 0.03, 18]} />
            <meshStandardMaterial
              color="#38bdf8"
              emissive={accent}
              emissiveIntensity={0.9}
              metalness={0.9}
              roughness={0.1}
            />
          </mesh>
        </group>
      )}

      {/* Mosquitto Broker 홀로그램 링 (Pi C) */}
      {isBroker && (
        <mesh ref={brokerRingRef} position={[0, 0.65, 0]} rotation={[Math.PI / 2, 0, 0]}>
          <torusGeometry args={[1.15, 0.025, 10, 48]} />
          <meshBasicMaterial color="#a855f7" transparent opacity={0.55} />
        </mesh>
      )}

      <SelectionPad width={2.9} depth={2.0} color={accent} selected={selected} hovered={hovered} />

      <CanvasLabel
        position={[0, 1.48, 0]}
        title={name}
        subtitle={role}
        badge={badge}
        accent={alertColor || accent}
        scale={[2.9, 0.84]}
        onClick={onSelect}
      />
    </group>
  );
}

/**
 * ESP32 DevKitC 입체 모델 (최종 안전 인터록 MCU)
 */
export function Esp32Board({ position, scenario, selected = false, onSelect }) {
  const [hovered, setHovered] = useState(false);
  const ledRef = useRef();
  const pcbTex = useMemo(() => createEsp32PcbTexture(), []);
  useEffect(() => () => pcbTex.dispose(), [pcbTex]);

  useFrame(({ clock }) => {
    if (!ledRef.current) return;
    const t = clock.getElapsedTime();
    const fast = scenario.latched || scenario.level === 3;
    const on = fast ? Math.floor(t * 10) % 2 === 0 : true;
    ledRef.current.material.emissiveIntensity = on ? 2.5 : 0.15;
  });

  const pinXs = useMemo(() => {
    const arr = [];
    for (let i = 0; i < 15; i++) arr.push(-0.98 + i * 0.14);
    return arr;
  }, []);

  const accent = scenario.latched ? '#ef4444' : '#f59e0b';

  return (
    <group
      position={position}
      onPointerOver={(e) => {
        e.stopPropagation();
        setHovered(true);
        document.body.style.cursor = 'pointer';
      }}
      onPointerOut={() => {
        setHovered(false);
        document.body.style.cursor = 'auto';
      }}
      onClick={(e) => {
        e.stopPropagation();
        onSelect();
      }}
    >
      {/* 마운트 베이스 */}
      <mesh position={[0, 0.08, 0]} castShadow receiveShadow>
        <boxGeometry args={[2.5, 0.12, 1.45]} />
        <meshStandardMaterial color="#d5dce4" roughness={0.45} metalness={0.3} />
      </mesh>

      {/* ESP32 다크 PCB */}
      <mesh position={[0, 0.22, 0]} castShadow receiveShadow>
        <boxGeometry args={[2.35, 0.1, 1.25]} />
        <meshStandardMaterial
          map={pcbTex}
          roughness={0.4}
          metalness={0.3}
          emissive={selected || hovered ? accent : '#000000'}
          emissiveIntensity={selected ? 0.25 : hovered ? 0.15 : 0}
        />
      </mesh>

      {/* ESP-WROOM-32 메탈 실드 캔 */}
      <mesh position={[-0.36, 0.35, 0]} castShadow>
        <boxGeometry args={[0.78, 0.16, 0.72]} />
        <meshStandardMaterial color="#cbd5e1" metalness={0.9} roughness={0.2} />
      </mesh>

      {/* Micro-USB 포트 (우측) */}
      <mesh position={[1.1, 0.32, 0]}>
        <boxGeometry args={[0.26, 0.12, 0.32]} />
        <meshStandardMaterial color="#e2e8f0" metalness={0.85} roughness={0.2} />
      </mesh>

      {/* EN / BOOT 버튼 */}
      <mesh position={[0.72, 0.31, -0.25]}>
        <boxGeometry args={[0.14, 0.08, 0.14]} />
        <meshStandardMaterial color="#475569" />
      </mesh>
      <mesh position={[0.72, 0.31, 0.25]}>
        <boxGeometry args={[0.14, 0.08, 0.14]} />
        <meshStandardMaterial color="#475569" />
      </mesh>

      {/* 양측 2×15 핀 헤더 */}
      {pinXs.map((px, i) => (
        <React.Fragment key={i}>
          <mesh position={[px, 0.32, -0.54]}>
            <cylinderGeometry args={[0.018, 0.018, 0.18, 6]} />
            <meshStandardMaterial
              color={i === 7 || i === 8 ? '#fb7185' : '#facc15'}
              metalness={0.9}
              roughness={0.2}
            />
          </mesh>
          <mesh position={[px, 0.32, 0.54]}>
            <cylinderGeometry args={[0.018, 0.018, 0.18, 6]} />
            <meshStandardMaterial color="#facc15" metalness={0.9} roughness={0.2} />
          </mesh>
        </React.Fragment>
      ))}

      {/* 온보드 인터록 상태 LED */}
      <mesh ref={ledRef} position={[0.45, 0.32, 0]}>
        <sphereGeometry args={[0.065, 12, 12]} />
        <meshStandardMaterial
          color={scenario.latched ? '#ef4444' : '#22c55e'}
          emissive={scenario.latched ? '#ef4444' : '#22c55e'}
          emissiveIntensity={2.0}
        />
      </mesh>

      <SelectionPad width={2.5} depth={1.45} color={accent} selected={selected} hovered={hovered} />

      <CanvasLabel
        position={[0, 1.38, 0]}
        title="ESP32 안전 인터록 MCU"
        subtitle={
          scenario.latched
            ? `LATCH:1 (${scenario.watchdogAlive ? 'BACKUP/DANGER' : 'WDG 0.5s'})`
            : `MOTOR:1 · WDG OK (PING 0.2s)`
        }
        badge="GPIO25/26 FAIL-SAFE"
        accent={accent}
        scale={[2.9, 0.84]}
        onClick={onSelect}
      />
    </group>
  );
}

/**
 * L293D 드라이버 + TT 롤러 모터 ×2 (실시간 회전 / 300ms 브레이크 정지 애니메이션)
 */
export function L293dAndMotors({ position, motorRunning, latched, selected = false, onSelect }) {
  const [hovered, setHovered] = useState(false);
  const wheel1Ref = useRef();
  const wheel2Ref = useRef();
  const rollerRef = useRef();
  const speedRef = useRef(motorRunning ? 1 : 0);

  useFrame((_, delta) => {
    // Active Brake(300ms) 느낌의 빠른 감속 및 정상 회전
    const target = motorRunning ? 1 : 0;
    const rate = motorRunning ? 4.0 : 12.0; // 정지 시 전기 브레이크로 급제동
    speedRef.current = THREE.MathUtils.lerp(speedRef.current, target, Math.min(1, delta * rate));
    const step = delta * 8.5 * speedRef.current;
    if (wheel1Ref.current) wheel1Ref.current.rotation.x += step;
    if (wheel2Ref.current) wheel2Ref.current.rotation.x += step;
    if (rollerRef.current) rollerRef.current.rotation.x += step;
  });

  const accent = motorRunning ? '#f97316' : '#ef4444';

  return (
    <group
      position={position}
      onPointerOver={(e) => {
        e.stopPropagation();
        setHovered(true);
        document.body.style.cursor = 'pointer';
      }}
      onPointerOut={() => {
        setHovered(false);
        document.body.style.cursor = 'auto';
      }}
      onClick={(e) => {
        e.stopPropagation();
        onSelect();
      }}
    >
      {/* 브레드보드 / 드라이버 베이스 */}
      <mesh position={[0, 0.08, 0]} castShadow receiveShadow>
        <boxGeometry args={[3.1, 0.14, 2.2]} />
        <meshStandardMaterial color="#e2e8f0" roughness={0.45} metalness={0.18} />
      </mesh>

      {/* L293D DIP-16 IC 칩 */}
      <group position={[-0.95, 0.24, 0]}>
        <mesh castShadow>
          <boxGeometry args={[0.52, 0.16, 0.96]} />
          <meshStandardMaterial color="#090d14" roughness={0.45} metalness={0.25} />
        </mesh>
        {/* 16개 DIP 다리 */}
        {Array.from({ length: 8 }).map((_, i) => {
          const pz = -0.38 + i * 0.11;
          return (
            <React.Fragment key={i}>
              <mesh position={[-0.29, -0.02, pz]}>
                <boxGeometry args={[0.08, 0.12, 0.035]} />
                <meshStandardMaterial color="#cbd5e1" metalness={0.9} roughness={0.2} />
              </mesh>
              <mesh position={[0.29, -0.02, pz]}>
                <boxGeometry args={[0.08, 0.12, 0.035]} />
                <meshStandardMaterial color="#cbd5e1" metalness={0.9} roughness={0.2} />
              </mesh>
            </React.Fragment>
          );
        })}
      </group>

      {/* TT 기어 모터 ×2 + 회전 롤러 바퀴 */}
      {[-0.58, 0.58].map((mz, idx) => (
        <group key={idx} position={[0.55, 0.42, mz]}>
          {/* 노란색 TT 기어박스 하우징 */}
          <mesh castShadow>
            <boxGeometry args={[0.92, 0.36, 0.36]} />
            <meshStandardMaterial color="#eab308" roughness={0.35} metalness={0.15} />
          </mesh>
          {/* 후면 DC 모터 캔 */}
          <mesh position={[-0.56, 0, 0]} rotation={[0, 0, Math.PI / 2]}>
            <cylinderGeometry args={[0.15, 0.15, 0.28, 16]} />
            <meshStandardMaterial color="#cbd5e1" metalness={0.85} roughness={0.25} />
          </mesh>
          {/* 회전 휠 + 줄무늬 스포크 */}
          <group ref={idx === 0 ? wheel1Ref : wheel2Ref} position={[0.52, 0, 0]}>
            <mesh rotation={[0, 0, Math.PI / 2]} castShadow>
              <cylinderGeometry args={[0.38, 0.38, 0.18, 24]} />
              <meshStandardMaterial color="#0f172a" roughness={0.8} />
            </mesh>
            <mesh rotation={[0, 0, Math.PI / 2]}>
              <cylinderGeometry args={[0.26, 0.26, 0.2, 16]} />
              <meshStandardMaterial color={motorRunning ? '#facc15' : '#ef4444'} roughness={0.4} />
            </mesh>
            {/* 회전이 명확히 보이도록 십자 스포크 마커 */}
            <mesh>
              <boxGeometry args={[0.22, 0.62, 0.08]} />
              <meshStandardMaterial color="#ffffff" />
            </mesh>
            <mesh>
              <boxGeometry args={[0.22, 0.08, 0.62]} />
              <meshStandardMaterial color="#38bdf8" />
            </mesh>
          </group>
        </group>
      ))}

      {/* 두 모터를 연결하는 롤러 축 */}
      <mesh ref={rollerRef} position={[1.07, 0.42, 0]} rotation={[Math.PI / 2, 0, 0]}>
        <cylinderGeometry args={[0.14, 0.14, 1.2, 16]} />
        <meshStandardMaterial
          color={motorRunning ? '#fb923c' : '#991b1b'}
          metalness={0.7}
          roughness={0.25}
        />
      </mesh>

      <SelectionPad width={3.1} depth={2.2} color={accent} selected={selected} hovered={hovered} />

      <CanvasLabel
        position={[0.1, 1.5, 0]}
        title="L293D + TT 롤러 모터 ×2"
        subtitle={motorRunning ? 'PWM=255 회전 중 (GPIO 23/22/21)' : '300ms 브레이크 정지 · LATCH:1'}
        badge={motorRunning ? 'RUNNING' : 'STOPPED'}
        accent={accent}
        scale={[3.0, 0.84]}
        onClick={onSelect}
      />
    </group>
  );
}

/**
 * 현장 경보 패널: LED ×3 (GPIO 4/17/16) + 능동 부저 (GPIO 18) + 시작 토글 스위치 ×2 (GPIO 32/33)
 */
export function SafetyIoBoard({ position, scenario, selected = false, onSelect }) {
  const [hovered, setHovered] = useState(false);
  const ledGRef = useRef();
  const ledYRef = useRef();
  const ledRRef = useRef();
  const wave1Ref = useRef();
  const wave2Ref = useRef();

  // 실제 esp32_controller.ino updateOutputs() 타이밍 재현
  useFrame(({ clock }) => {
    const ms = clock.getElapsedTime() * 1000;
    let g = false;
    let y = false;
    let r = false;
    let bz = false;

    if (scenario.ledMode === 'red_fast') {
      r = Math.floor(ms / 100) % 2 === 0;
      bz = scenario.buzzerMode === 'continuous';
    } else if (scenario.ledMode === 'yellow_blink') {
      y = Math.floor(ms / 500) % 2 === 0;
      bz = y;
    } else if (scenario.ledMode === 'yellow_solid') {
      y = true;
      bz = (ms % 3200) < 500; // 1회 비프 주기적 시연
    } else {
      g = true;
    }

    if (ledGRef.current) ledGRef.current.material.emissiveIntensity = g ? 3.2 : 0.08;
    if (ledYRef.current) ledYRef.current.material.emissiveIntensity = y ? 3.2 : 0.08;
    if (ledRRef.current) ledRRef.current.material.emissiveIntensity = r ? 3.6 : 0.08;

    // 부저 음파 링 애니메이션
    [wave1Ref.current, wave2Ref.current].forEach((ring, idx) => {
      if (!ring) return;
      ring.visible = bz;
      if (bz) {
        const phase = ((ms / 600) + idx * 0.5) % 1;
        const s = 0.4 + phase * 1.9;
        ring.scale.set(s, s, 1);
        ring.position.y = 0.52 + phase * 0.55;
        ring.material.opacity = (1 - phase) * 0.85;
      }
    });
  });

  const accent = LEVEL_META[scenario.level].color;

  return (
    <group
      position={position}
      onPointerOver={(e) => {
        e.stopPropagation();
        setHovered(true);
        document.body.style.cursor = 'pointer';
      }}
      onPointerOut={() => {
        setHovered(false);
        document.body.style.cursor = 'auto';
      }}
      onClick={(e) => {
        e.stopPropagation();
        onSelect();
      }}
    >
      {/* 패널 하우징 */}
      <mesh position={[0, 0.1, 0]} castShadow receiveShadow>
        <boxGeometry args={[3.6, 0.2, 1.3]} />
        <meshStandardMaterial color="#dce3ec" roughness={0.45} metalness={0.22} />
      </mesh>

      {/* LED ×3 (초록 GPIO4 / 노랑 GPIO17 / 빨강 GPIO16) */}
      {[
        { x: -1.3, color: '#03b26c', ref: ledGRef },
        { x: -0.82, color: '#fe9800', ref: ledYRef },
        { x: -0.34, color: '#f04452', ref: ledRRef },
      ].map((led, i) => (
        <group key={i} position={[led.x, 0.28, 0]}>
          <mesh position={[0, -0.06, 0]}>
            <cylinderGeometry args={[0.14, 0.16, 0.1, 16]} />
            <meshStandardMaterial color="#334155" metalness={0.7} roughness={0.3} />
          </mesh>
          <mesh ref={led.ref} position={[0, 0.08, 0]}>
            <sphereGeometry args={[0.14, 16, 16]} />
            <meshStandardMaterial
              color={led.color}
              emissive={led.color}
              emissiveIntensity={0.2}
              roughness={0.2}
            />
          </mesh>
        </group>
      ))}

      {/* 능동 부저 (GPIO 18) + 음파 링 */}
      <group position={[0.38, 0.28, 0]}>
        <mesh castShadow>
          <cylinderGeometry args={[0.24, 0.24, 0.26, 20]} />
          <meshStandardMaterial color="#0f172a" roughness={0.4} metalness={0.3} />
        </mesh>
        <mesh position={[0, 0.135, 0]}>
          <cylinderGeometry args={[0.08, 0.08, 0.02, 16]} />
          <meshStandardMaterial color="#e2e8f0" metalness={0.9} roughness={0.2} />
        </mesh>
        <mesh ref={wave1Ref} position={[0, 0.52, 0]} rotation={[Math.PI / 2, 0, 0]} visible={false}>
          <ringGeometry args={[0.22, 0.28, 28]} />
          <meshBasicMaterial color="#ef4444" transparent opacity={0.8} side={THREE.DoubleSide} />
        </mesh>
        <mesh ref={wave2Ref} position={[0, 0.52, 0]} rotation={[Math.PI / 2, 0, 0]} visible={false}>
          <ringGeometry args={[0.22, 0.28, 28]} />
          <meshBasicMaterial color="#fb923c" transparent opacity={0.8} side={THREE.DoubleSide} />
        </mesh>
      </group>

      {/* 2인 동시 시작 토글 스위치 A(GPIO32), B(GPIO33) */}
      {[1.05, 1.48].map((sx, idx) => (
        <group key={idx} position={[sx, 0.24, 0]}>
          <mesh>
            <boxGeometry args={[0.28, 0.14, 0.44]} />
            <meshStandardMaterial color="#1e293b" metalness={0.4} roughness={0.5} />
          </mesh>
          <mesh position={[0, 0.15, 0]} rotation={[scenario.motor ? -0.35 : 0.35, 0, 0]}>
            <cylinderGeometry args={[0.035, 0.045, 0.28, 10]} />
            <meshStandardMaterial color="#e2e8f0" metalness={0.9} roughness={0.15} />
          </mesh>
        </group>
      ))}

      <SelectionPad width={3.6} depth={1.3} color={accent} selected={selected} hovered={hovered} />

      <CanvasLabel
        position={[0, 1.15, 0]}
        title="LED×3 · 부저 · 스위치 A/B"
        subtitle="GPIO 4/17/16 · BZ 18 · SW 32/33"
        badge={scenario.buzzerMode === 'off' ? 'BUZZER OFF' : `BUZZER ${scenario.buzzerMode.toUpperCase()}`}
        accent={accent}
        scale={[2.95, 0.8]}
        onClick={onSelect}
      />
    </group>
  );
}

/**
 * Pi C HDMI 관제 모니터 (실시간 CanvasTexture 업데이트)
 */
export function ControlMonitor({ position, scenario, selected = false, onSelect }) {
  const [hovered, setHovered] = useState(false);

  const { canvas, texture } = useMemo(() => {
    const c = document.createElement('canvas');
    c.width = 800;
    c.height = 580;
    const t = new THREE.CanvasTexture(c);
    t.colorSpace = THREE.SRGBColorSpace;
    t.anisotropy = 4;
    return { canvas: c, texture: t };
  }, []);

  useEffect(() => {
    drawControlMonitorCanvas(canvas, scenario);
    texture.needsUpdate = true;
  }, [canvas, texture, scenario]);

  useEffect(() => () => texture.dispose(), [texture]);

  const accent = LEVEL_META[scenario.level].color;

  return (
    <group
      position={position}
      rotation={[0, -0.38, 0]}
      onPointerOver={(e) => {
        e.stopPropagation();
        setHovered(true);
        document.body.style.cursor = 'pointer';
      }}
      onPointerOut={() => {
        setHovered(false);
        document.body.style.cursor = 'auto';
      }}
      onClick={(e) => {
        e.stopPropagation();
        onSelect();
      }}
    >
      {/* 스탠드 받침대 */}
      <mesh position={[0, 0.06, 0]} castShadow>
        <boxGeometry args={[1.6, 0.1, 1.1]} />
        <meshStandardMaterial color="#cbd5e1" metalness={0.5} roughness={0.35} />
      </mesh>
      <mesh position={[0, 0.55, -0.15]}>
        <boxGeometry args={[0.22, 0.95, 0.16]} />
        <meshStandardMaterial color="#94a3b8" metalness={0.55} roughness={0.35} />
      </mesh>

      {/* 모니터 베젤 */}
      <mesh position={[0, 1.65, 0]} castShadow>
        <boxGeometry args={[3.5, 2.55, 0.18]} />
        <meshStandardMaterial
          color="#242c38"
          roughness={0.35}
          metalness={0.35}
          emissive={selected || hovered ? accent : '#000000'}
          emissiveIntensity={selected ? 0.22 : hovered ? 0.12 : 0}
        />
      </mesh>

      {/* 실시간 대시보드 스크린 */}
      <mesh position={[0, 1.65, 0.1]}>
        <planeGeometry args={[3.28, 2.36]} />
        <meshBasicMaterial map={texture} />
      </mesh>

      <CanvasLabel
        position={[0, 3.35, 0]}
        title="HDMI 관제 모니터"
        subtitle="web/ (WS :9001) & display/index.html"
        badge="HMI DASHBOARD"
        accent={accent}
        scale={[2.9, 0.8]}
        onClick={onSelect}
      />
    </group>
  );
}

/**
 * USB 관제 스피커
 */
export function UsbSpeaker({ position, scenario, selected = false, onSelect }) {
  const [hovered, setHovered] = useState(false);
  const pulseRef = useRef();
  const active = scenario.level >= 1;
  const accent = active ? LEVEL_META[scenario.level].color : '#818cf8';

  useFrame(({ clock }) => {
    if (!pulseRef.current) return;
    pulseRef.current.visible = active;
    if (active) {
      const p = (clock.getElapsedTime() * 1.8) % 1;
      const s = 0.6 + p * 1.6;
      pulseRef.current.scale.set(s, s, 1);
      pulseRef.current.position.z = 0.36 + p * 0.45;
      pulseRef.current.material.opacity = (1 - p) * 0.85;
    }
  });

  return (
    <group
      position={position}
      onPointerOver={(e) => {
        e.stopPropagation();
        setHovered(true);
        document.body.style.cursor = 'pointer';
      }}
      onPointerOut={() => {
        setHovered(false);
        document.body.style.cursor = 'auto';
      }}
      onClick={(e) => {
        e.stopPropagation();
        onSelect();
      }}
    >
      <mesh position={[0, 0.42, 0]} castShadow>
        <boxGeometry args={[0.72, 0.82, 0.64]} />
        <meshStandardMaterial
          color="#1e293b"
          roughness={0.45}
          metalness={0.4}
          emissive={selected || hovered ? accent : '#000000'}
          emissiveIntensity={selected ? 0.3 : hovered ? 0.15 : 0}
        />
      </mesh>
      {/* 스피커 콘 */}
      <mesh position={[0, 0.44, 0.33]} rotation={[Math.PI / 2, 0, 0]}>
        <cylinderGeometry args={[0.24, 0.15, 0.06, 20]} />
        <meshStandardMaterial color="#090d14" roughness={0.6} />
      </mesh>
      <mesh position={[0, 0.44, 0.35]}>
        <sphereGeometry args={[0.08, 12, 12]} />
        <meshStandardMaterial color={accent} emissive={accent} emissiveIntensity={active ? 1.8 : 0.2} />
      </mesh>
      <mesh ref={pulseRef} position={[0, 0.44, 0.45]} visible={false}>
        <ringGeometry args={[0.2, 0.26, 24]} />
        <meshBasicMaterial color={accent} transparent opacity={0.7} side={THREE.DoubleSide} />
      </mesh>

      <CanvasLabel
        position={[0, 1.32, 0]}
        title="USB 음성 스피커"
        subtitle={active ? `LEVEL ${scenario.level} 음성 경보` : 'Pi C USB Audio'}
        accent={accent}
        scale={[2.2, 0.68]}
        onClick={onSelect}
      />
    </group>
  );
}

/**
 * 공통 GND 구리 버스바 레일
 */
export function CommonGndRail({ selected = false, onSelect }) {
  const [hovered, setHovered] = useState(false);

  return (
    <group
      position={[-0.2, 0.08, 5.4]}
      onPointerOver={(e) => {
        e.stopPropagation();
        setHovered(true);
        document.body.style.cursor = 'pointer';
      }}
      onPointerOut={() => {
        setHovered(false);
        document.body.style.cursor = 'auto';
      }}
      onClick={(e) => {
        e.stopPropagation();
        onSelect();
      }}
    >
      {/* 절연 받침 */}
      <mesh position={[0, 0, 0]}>
        <boxGeometry args={[13.2, 0.1, 0.34]} />
        <meshStandardMaterial color="#cbd5e1" roughness={0.55} />
      </mesh>
      {/* 구리 버스바 */}
      <mesh position={[0, 0.08, 0]}>
        <boxGeometry args={[12.8, 0.07, 0.14]} />
        <meshStandardMaterial
          color="#b45309"
          metalness={0.88}
          roughness={0.22}
          emissive={selected || hovered ? '#f59e0b' : '#000000'}
          emissiveIntensity={selected ? 0.5 : hovered ? 0.25 : 0}
        />
      </mesh>
      {/* 터미널 나사 5개 */}
      {[-5.6, -2.8, 0.0, 2.8, 5.6].map((tx, i) => (
        <mesh key={i} position={[tx, 0.14, 0]}>
          <cylinderGeometry args={[0.07, 0.07, 0.08, 12]} />
          <meshStandardMaterial color="#e2e8f0" metalness={0.9} roughness={0.2} />
        </mesh>
      ))}

      <CanvasLabel
        position={[-4.5, 0.72, 0.2]}
        title="공통 GND 버스바 (0V 기준 전위)"
        subtitle="Pi A · Pi B · Pi C · ESP32 · L293D · SW A/B 결합"
        accent="#94a3b8"
        scale={[3.4, 0.72]}
        onClick={onSelect}
      />
    </group>
  );
}

/**
 * 3D 통신선(TubeGeometry) + 실시간 이동 패킷 애니메이션 + 클릭 선택
 */
export function CommWire({
  wire,
  dynamicState,
  selected = false,
  onSelect,
  radius = 0.042,
  packetCount = 3,
}) {
  const [hovered, setHovered] = useState(false);
  const packetRefs = useRef([]);

  const { mainGeo, branchGeo, curve, branchCurve } = useMemo(() => {
    const pts = wire.points.map((p) => new THREE.Vector3(...p));
    const c = new THREE.CatmullRomCurve3(pts);
    const g = new THREE.TubeGeometry(c, 44, radius, 10, false);

    let bc = null;
    let bg = null;
    if (wire.branchPoints) {
      const bpts = wire.branchPoints.map((p) => new THREE.Vector3(...p));
      bc = new THREE.CatmullRomCurve3(bpts);
      bg = new THREE.TubeGeometry(bc, 28, radius * 0.85, 8, false);
    }
    return { mainGeo: g, branchGeo: bg, curve: c, branchCurve: bc };
  }, [wire, radius]);

  useEffect(() => {
    return () => {
      mainGeo.dispose();
      if (branchGeo) branchGeo.dispose();
    };
  }, [mainGeo, branchGeo]);

  useFrame(({ clock }) => {
    const t = clock.getElapsedTime();
    const speed = dynamicState.packetSpeed ?? 0;
    packetRefs.current.forEach((mesh, idx) => {
      if (!mesh) return;
      if (speed <= 0.01) {
        mesh.visible = false;
        return;
      }
      mesh.visible = true;
      const u = (t * speed * 0.28 + idx / packetCount) % 1;
      const pos = curve.getPointAt(u);
      mesh.position.copy(pos);
    });
  });

  const color = dynamicState.color;
  const emissiveIntensity = selected ? 0.75 : hovered ? 0.55 : dynamicState.danger ? 0.55 : 0.18;

  return (
    <group>
      {/* 메인 케이블 */}
      <mesh
        geometry={mainGeo}
        onPointerOver={(e) => {
          e.stopPropagation();
          setHovered(true);
          document.body.style.cursor = 'pointer';
        }}
        onPointerOut={() => {
          setHovered(false);
          document.body.style.cursor = 'auto';
        }}
        onClick={(e) => {
          e.stopPropagation();
          onSelect();
        }}
      >
        <meshStandardMaterial
          color={selected ? '#191f28' : color}
          emissive={selected ? '#3182f6' : color}
          emissiveIntensity={emissiveIntensity}
          roughness={0.28}
          metalness={0.18}
          transparent={dynamicState.fault}
          opacity={dynamicState.fault ? 0.65 : 0.98}
        />
      </mesh>

      {/* 분기 케이블 (백업선 Pi C 분기 / MJPEG Pi A 합류 등) */}
      {branchGeo && (
        <mesh
          geometry={branchGeo}
          onPointerOver={(e) => {
            e.stopPropagation();
            setHovered(true);
            document.body.style.cursor = 'pointer';
          }}
          onPointerOut={() => {
            setHovered(false);
            document.body.style.cursor = 'auto';
          }}
          onClick={(e) => {
            e.stopPropagation();
            onSelect();
          }}
        >
          <meshStandardMaterial
            color={selected ? '#191f28' : color}
            emissive={selected ? '#3182f6' : color}
            emissiveIntensity={emissiveIntensity}
            roughness={0.28}
            metalness={0.18}
            transparent={dynamicState.fault}
            opacity={dynamicState.fault ? 0.65 : 0.94}
          />
        </mesh>
      )}

      {/* 실시간 패킷 구체 (밝은 스튜디오 배경 위 고대비 다크/위험 구체) */}
      {Array.from({ length: packetCount }).map((_, i) => (
        <mesh
          key={i}
          ref={(el) => {
            packetRefs.current[i] = el;
          }}
          visible={false}
        >
          <sphereGeometry args={[radius * 2.35, 12, 12]} />
          <meshBasicMaterial color={dynamicState.danger ? '#f04452' : '#191f28'} />
        </mesh>
      ))}
    </group>
  );
}
