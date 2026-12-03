import React, { useEffect, useMemo, useRef, useState } from 'react';
import * as THREE from 'three';
import { useFrame } from '@react-three/fiber';
import { AI_PIPELINE_STAGES, LEVEL_META } from '../../data/systemData';
import { createPipelineCardTexture } from '../../utils/canvasTextures';
import { CanvasLabel } from './ScenePrimitives';

/**
 * 17관절 미니 3D 스켈레톤 (정상 기립 vs 쓰러짐 확정 자세 동적 전환)
 */
function MiniPoseSkeleton({ fallen, peopleCount }) {
  const groupRef = useRef();

  // COCO 17 관절 간략 3D 좌표 (기립 vs 누움)
  const jointsStanding = useMemo(
    () => [
      [0, 1.05, 0], // 0 nose
      [-0.22, 0.82, 0], // 5 L-shoulder
      [0.22, 0.82, 0], // 6 R-shoulder
      [-0.32, 0.56, 0.06], // 7 L-elbow
      [0.32, 0.56, 0.06], // 8 R-elbow
      [-0.36, 0.34, 0.1], // 9 L-wrist
      [0.36, 0.34, 0.1], // 10 R-wrist
      [-0.14, 0.46, 0], // 11 L-hip
      [0.14, 0.46, 0], // 12 R-hip
      [-0.16, 0.22, 0.02], // 13 L-knee
      [0.16, 0.22, 0.02], // 14 R-knee
      [-0.17, 0.0, 0], // 15 L-ankle
      [0.17, 0.0, 0], // 16 R-ankle
    ],
    []
  );

  useFrame(({ clock }) => {
    if (!groupRef.current) return;
    const t = clock.getElapsedTime();
    const targetRotZ = fallen ? Math.PI / 2.15 : 0;
    const targetY = fallen ? 0.16 : 0.05;
    groupRef.current.rotation.z = THREE.MathUtils.lerp(groupRef.current.rotation.z, targetRotZ, 0.08);
    groupRef.current.position.y = THREE.MathUtils.lerp(groupRef.current.position.y, targetY, 0.08);
    if (!fallen) {
      groupRef.current.rotation.y = Math.sin(t * 1.4) * 0.35;
    }
  });

  const color = fallen ? '#ef4444' : '#38bdf8';

  return (
    <group position={[0, 0.42, 0]}>
      <group ref={groupRef} scale={0.78}>
        {jointsStanding.map((p, i) => (
          <mesh key={i} position={p}>
            <sphereGeometry args={[i === 0 ? 0.095 : 0.05, 10, 10]} />
            <meshStandardMaterial color={color} emissive={color} emissiveIntensity={1.6} />
          </mesh>
        ))}
        {/* 몸통 척추 봉 */}
        <mesh position={[0, 0.64, 0]}>
          <cylinderGeometry args={[0.028, 0.028, 0.38, 8]} />
          <meshStandardMaterial color="#f8fafc" emissive={color} emissiveIntensity={0.6} />
        </mesh>
        {/* 양다리 */}
        <mesh position={[-0.15, 0.23, 0]}>
          <cylinderGeometry args={[0.024, 0.024, 0.46, 8]} />
          <meshStandardMaterial color="#f8fafc" />
        </mesh>
        <mesh position={[0.15, 0.23, 0]}>
          <cylinderGeometry args={[0.024, 0.024, 0.46, 8]} />
          <meshStandardMaterial color="#f8fafc" />
        </mesh>
      </group>
      {/* 2인 1조일 때 보조 작업자 실루엣 */}
      {peopleCount >= 2 && (
        <group position={[0.56, 0.08, -0.22]} scale={0.55}>
          <mesh position={[0, 0.95, 0]}>
            <sphereGeometry args={[0.11, 10, 10]} />
            <meshStandardMaterial color="#22c55e" emissive="#22c55e" emissiveIntensity={1.2} />
          </mesh>
          <mesh position={[0, 0.48, 0]}>
            <cylinderGeometry args={[0.07, 0.09, 0.72, 8]} />
            <meshStandardMaterial color="#22c55e" transparent opacity={0.7} />
          </mesh>
        </group>
      )}
    </group>
  );
}

/**
 * 20프레임 × 38D 슬라이딩 윈도우 3D 텐서 블록 (deque(maxlen=20) -> 1×38×20)
 */
function SlidingWindowTensor({ fallen }) {
  const barsRef = useRef([]);

  useFrame(({ clock }) => {
    const t = clock.getElapsedTime();
    barsRef.current.forEach((bar, idx) => {
      if (!bar) return;
      const wave = fallen
        ? 0.22 + 0.1 * Math.sin(t * 2 + idx * 0.4)
        : 0.45 + 0.38 * Math.abs(Math.sin(t * 2.6 + idx * 0.35));
      bar.scale.y = wave;
      bar.position.y = 0.26 + wave * 0.28;
    });
  });

  return (
    <group position={[0, 0.22, 0]}>
      {Array.from({ length: 10 }).map((_, i) => (
        <mesh
          key={i}
          ref={(el) => {
            barsRef.current[i] = el;
          }}
          position={[-0.72 + i * 0.16, 0.42, 0]}
        >
          <boxGeometry args={[0.11, 0.56, 0.62]} />
          <meshStandardMaterial
            color={fallen ? '#ef4444' : '#fbbf24'}
            emissive={fallen ? '#ef4444' : '#f59e0b'}
            emissiveIntensity={0.8}
            transparent
            opacity={0.85}
          />
        </mesh>
      ))}
    </group>
  );
}

/**
 * ARFDNetLite 3D 레이어 스택 (Conv1d → GRU → Avg+Max Pool → Softmax 3-Class 바)
 */
function ArfdNetVisual({ probs }) {
  const labels = ['#22c55e', '#f59e0b', '#ef4444'];
  return (
    <group position={[0, 0.3, 0]}>
      {/* Conv1d + MaxPool */}
      <mesh position={[-0.78, 0.35, 0]}>
        <boxGeometry args={[0.34, 0.7, 0.82]} />
        <meshStandardMaterial color="#f97316" emissive="#f97316" emissiveIntensity={0.45} transparent opacity={0.82} />
      </mesh>
      {/* GRU (64 -> 32) */}
      <mesh position={[-0.28, 0.35, 0]}>
        <boxGeometry args={[0.34, 0.56, 0.68]} />
        <meshStandardMaterial color="#fb923c" emissive="#ea580c" emissiveIntensity={0.5} transparent opacity={0.86} />
      </mesh>
      {/* Latent Avg+Max Pool (64D) */}
      <mesh position={[0.2, 0.35, 0]}>
        <boxGeometry args={[0.28, 0.44, 0.54]} />
        <meshStandardMaterial color="#facc15" emissive="#ca8a04" emissiveIntensity={0.55} />
      </mesh>
      {/* 3-Class Softmax 확률 막대 [normal, falling, fallen] */}
      {probs.map((p, i) => {
        const h = Math.max(0.08, p * 0.85);
        return (
          <mesh key={i} position={[0.68, h * 0.5 + 0.05, -0.24 + i * 0.24]}>
            <boxGeometry args={[0.18, h, 0.16]} />
            <meshStandardMaterial color={labels[i]} emissive={labels[i]} emissiveIntensity={p > 0.5 ? 1.8 : 0.35} />
          </mesh>
        );
      })}
    </group>
  );
}

/**
 * 3-State FSM (NORMAL / FALLING / FALLEN) + 5.0초 확정 타이머
 */
function FsmVisual({ fsmState, lyingSec }) {
  const states = [
    { key: 'NORMAL', x: -0.58, color: '#22c55e' },
    { key: 'FALLING', x: 0.0, color: '#f59e0b' },
    { key: 'FALLEN', x: 0.58, color: '#ef4444' },
  ];
  const progress = Math.min(1, lyingSec / 5.0);

  return (
    <group position={[0, 0.36, 0]}>
      {states.map((st) => {
        const active = fsmState === st.key;
        return (
          <mesh key={st.key} position={[st.x, 0.35, 0]}>
            <sphereGeometry args={[active ? 0.22 : 0.14, 18, 18]} />
            <meshStandardMaterial
              color={st.color}
              emissive={st.color}
              emissiveIntensity={active ? 2.4 : 0.2}
            />
          </mesh>
        );
      })}
      {/* 5.0초 확정 진행 바 */}
      <mesh position={[0, 0.04, 0.45]}>
        <boxGeometry args={[1.4, 0.1, 0.14]} />
        <meshStandardMaterial color="#1e293b" />
      </mesh>
      <mesh position={[-0.7 + progress * 0.7, 0.04, 0.46]}>
        <boxGeometry args={[Math.max(0.04, progress * 1.4), 0.12, 0.15]} />
        <meshStandardMaterial
          color={progress >= 1 ? '#ef4444' : '#38bdf8'}
          emissive={progress >= 1 ? '#ef4444' : '#38bdf8'}
          emissiveIntensity={1.5}
        />
      </mesh>
    </group>
  );
}

/**
 * 파이프라인 단계 노드 카드 + 클릭 인터랙션
 */
function PipelineStageNode({ stage, ai, selected, onSelect }) {
  const [hovered, setHovered] = useState(false);
  const cardTex = useMemo(() => createPipelineCardTexture(stage), [stage]);
  useEffect(() => () => cardTex.dispose(), [cardTex]);

  const isAlert =
    (stage.id === 'ai_fsm' && ai.fallConfirmed) ||
    (stage.id === 'ai_outputs' && (ai.fallConfirmed || ai.commBroken));
  const color = isAlert ? '#ef4444' : stage.color;

  return (
    <group
      position={stage.position}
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
      {/* 반투명 라이트 X-Ray 모듈 블록 베이스 */}
      <mesh position={[0, 0.12, 0]} castShadow receiveShadow>
        <boxGeometry args={[2.15, 0.24, 1.55]} />
        <meshStandardMaterial
          color="#ffffff"
          roughness={0.4}
          metalness={0.1}
          emissive={selected || hovered || isAlert ? color : '#000000'}
          emissiveIntensity={selected ? 0.35 : hovered ? 0.2 : isAlert ? 0.22 : 0}
        />
      </mesh>

      {/* 상단 액센트 테두리 프레임 */}
      <mesh position={[0, 0.25, 0]}>
        <boxGeometry args={[2.18, 0.04, 1.58]} />
        <meshStandardMaterial color={color} emissive={color} emissiveIntensity={0.35} />
      </mesh>

      {/* 단계별 특화 3D 내부 시각화 */}
      {stage.id === 'ai_yolo' && (
        <MiniPoseSkeleton fallen={ai.fallConfirmed} peopleCount={ai.people} />
      )}
      {stage.id === 'ai_deque' && <SlidingWindowTensor fallen={ai.fallConfirmed} />}
      {stage.id === 'ai_arfdnet' && <ArfdNetVisual probs={ai.probs} />}
      {stage.id === 'ai_fsm' && <FsmVisual fsmState={ai.fsmState} lyingSec={ai.lyingSec} />}
      {stage.id === 'ai_cam' && (
        <mesh position={[0, 0.55, 0]}>
          <boxGeometry args={[0.9, 0.62, 0.28]} />
          <meshStandardMaterial color="#0ea5e9" emissive="#0284c7" emissiveIntensity={0.55} />
        </mesh>
      )}
      {stage.id === 'ai_letterbox' && (
        <mesh position={[0, 0.58, 0]}>
          <boxGeometry args={[0.68, 0.68, 0.16]} />
          <meshStandardMaterial color="#2dd4bf" emissive="#0d9488" emissiveIntensity={0.6} wireframe />
        </mesh>
      )}
      {stage.id === 'ai_tracker' && (
        <group position={[0, 0.52, 0]}>
          {Array.from({ length: ai.people }).map((_, idx) => (
            <mesh key={idx} position={[-0.35 + idx * 0.7, 0, 0]}>
              <boxGeometry args={[0.45, 0.7, 0.45]} />
              <meshStandardMaterial
                color={ai.people < 2 ? '#eab308' : '#c084fc'}
                emissive={ai.people < 2 ? '#eab308' : '#a855f7'}
                emissiveIntensity={0.7}
                wireframe
              />
            </mesh>
          ))}
        </group>
      )}
      {stage.id === 'ai_feat38' && (
        <group position={[0, 0.5, 0]}>
          {[ai.torsoDeg / 90, Math.min(1, ai.aspectRatio / 3), Math.abs(ai.vy) * 2 + 0.2, Math.min(1, ai.relHeight / 2.2)].map(
            (v, i) => (
              <mesh key={i} position={[-0.45 + i * 0.3, v * 0.35, 0]}>
                <cylinderGeometry args={[0.08, 0.08, Math.max(0.12, v * 0.7), 12]} />
                <meshStandardMaterial color="#34d399" emissive="#10b981" emissiveIntensity={0.9} />
              </mesh>
            )
          )}
        </group>
      )}
      {stage.id === 'ai_outputs' && (
        <group position={[0, 0.52, 0]}>
          {[
            { x: -0.58, color: ai.fallConfirmed || ai.commBroken ? '#ef4444' : '#22c55e' }, // GPIO17
            { x: 0.0, color: ai.commBroken ? '#ef4444' : '#38bdf8' }, // MQTT
            { x: 0.58, color: ai.commBroken ? '#ef4444' : '#2dd4bf' }, // MJPEG
          ].map((o, i) => (
            <mesh key={i} position={[o.x, 0, 0]}>
              <octahedronGeometry args={[0.2, 0]} />
              <meshStandardMaterial color={o.color} emissive={o.color} emissiveIntensity={1.6} />
            </mesh>
          ))}
        </group>
      )}

      {/* 상단 스테이지 카드 스프라이트 */}
      <sprite position={[0, 1.55, 0]} scale={[2.45, 0.92, 1]}>
        <spriteMaterial map={cardTex} transparent depthWrite={false} />
      </sprite>
    </group>
  );
}

/**
 * 파이프라인 단계 간 흐르는 텐서 데이터 스트림 튜브
 */
function TensorFlowPipe({ from, to, color, speed = 1.2 }) {
  const dotRef = useRef();
  const { geo, curve } = useMemo(() => {
    const p1 = new THREE.Vector3(from[0], from[1] + 0.25, from[2]);
    const p2 = new THREE.Vector3(to[0], to[1] + 0.25, to[2]);
    const mid = p1.clone().lerp(p2, 0.5);
    mid.y += 0.35;
    const c = new THREE.CatmullRomCurve3([p1, mid, p2]);
    return { geo: new THREE.TubeGeometry(c, 24, 0.042, 8, false), curve: c };
  }, [from, to]);

  useEffect(() => () => geo.dispose(), [geo]);

  useFrame(({ clock }) => {
    if (!dotRef.current) return;
    const u = (clock.getElapsedTime() * speed * 0.45) % 1;
    dotRef.current.position.copy(curve.getPointAt(u));
  });

  return (
    <group>
      <mesh geometry={geo}>
        <meshStandardMaterial color={color} emissive={color} emissiveIntensity={0.25} transparent opacity={0.85} />
      </mesh>
      <mesh ref={dotRef}>
        <sphereGeometry args={[0.11, 10, 10]} />
        <meshBasicMaterial color="#191f28" />
      </mesh>
    </group>
  );
}

/**
 * View 2: Pi B 내부 AI 파이프라인 X-Ray
 */
export function View2AiPipelineXRay({ scenario, selectedItem, onSelect }) {
  const ai = scenario.aiPipeline;
  const accent = LEVEL_META[scenario.level].color;

  return (
    <group>
      {/* 확장된 라이트 민트 Pi B X-Ray 섀시 베이스 */}
      <mesh position={[-2.2, 0.0, 0.1]} receiveShadow>
        <boxGeometry args={[16.2, 0.14, 7.6]} />
        <meshStandardMaterial color="#eaf7f1" roughness={0.7} metalness={0.05} />
      </mesh>
      {/* X-Ray 와이어프레임 외곽 돔 */}
      <mesh position={[-2.2, 1.5, 0.1]}>
        <boxGeometry args={[16.3, 3.0, 7.7]} />
        <meshBasicMaterial color="#03b26c" wireframe transparent opacity={0.2} />
      </mesh>
      <gridHelper args={[18, 24, '#c4e3d4', '#dcebe4']} position={[-2.2, 0.08, 0.1]} />

      {/* 상단 X-Ray 타이틀 헤더 */}
      <CanvasLabel
        position={[-2.2, 3.65, -2.5]}
        title="Pi B 내부 AI 파이프라인 X-Ray (10 FPS · 93.84 ms)"
        subtitle={`people=${ai.people} | torso=${ai.torsoDeg}° | AR=${ai.aspectRatio} | FSM=${ai.fsmState} (${ai.lyingSec}s)`}
        badge={ai.fallConfirmed ? 'GPIO17 LOW · FALL CONFIRMED' : 'ONNX RUNTIME INT8 + ARFDNetLite'}
        accent={ai.fallConfirmed ? '#ef4444' : '#2dd4bf'}
        scale={[7.4, 1.15]}
      />

      {/* 9개 실제 파이프라인 블록 */}
      {AI_PIPELINE_STAGES.map((stage) => (
        <PipelineStageNode
          key={stage.id}
          stage={stage}
          ai={ai}
          selected={selectedItem?.type === 'ai_stage' && selectedItem?.id === stage.id}
          onSelect={() =>
            onSelect({
              type: 'ai_stage',
              id: stage.id,
              data: stage,
              liveAi: ai,
            })
          }
        />
      ))}

      {/* 단계별 데이터 흐름 연결 파이프 (01 → 02 → ... → 09) */}
      {AI_PIPELINE_STAGES.slice(0, -1).map((stage, idx) => {
        const next = AI_PIPELINE_STAGES[idx + 1];
        return (
          <TensorFlowPipe
            key={stage.id}
            from={stage.position}
            to={next.position}
            color={ai.fallConfirmed && idx >= 6 ? '#ef4444' : stage.color}
            speed={ai.fallConfirmed && idx >= 6 ? 2.2 : 1.25}
          />
        );
      })}

      {/* 최종 3중 출력 종단 배지 (GPIO17 / MQTT / MJPEG) */}
      <CanvasLabel
        position={[-9.9, 1.0, 0.8]}
        title="GPIO 17 백업 직통"
        subtitle={ai.fallConfirmed || ai.commBroken ? '0V LOW → ESP32 GPIO26 차단!' : '3.3V HIGH (안전 유지)'}
        accent={ai.fallConfirmed || ai.commBroken ? '#ef4444' : '#22c55e'}
        scale={[2.6, 0.74]}
      />
      <CanvasLabel
        position={[-9.9, 1.0, 2.2]}
        title="MQTT stillsafe/fall"
        subtitle={ai.commBroken ? 'TIMEOUT / LWT offline' : `10 FPS · people=${ai.people}`}
        accent={ai.commBroken ? '#ef4444' : accent}
        scale={[2.6, 0.74]}
      />
      <CanvasLabel
        position={[-9.9, 1.0, 3.6]}
        title="MJPEG :8000 / :8001"
        subtitle="Raw + draw_control_hud()"
        accent="#2dd4bf"
        scale={[2.6, 0.74]}
      />
    </group>
  );
}
