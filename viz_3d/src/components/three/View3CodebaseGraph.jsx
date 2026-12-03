import React, { useEffect, useMemo, useRef, useState } from 'react';
import * as THREE from 'three';
import { useFrame } from '@react-three/fiber';
import {
  CODEBASE_CLUSTERS,
  CODEBASE_EDGES,
  CODEBASE_NODES,
} from '../../data/systemData';
import { CanvasLabel } from './ScenePrimitives';

/**
 * 개별 코드 모듈 3D 노드
 */
function ModuleNode({ node, selected, onSelect }) {
  const [hovered, setHovered] = useState(false);
  const meshRef = useRef();

  useFrame(({ clock }) => {
    if (!meshRef.current) return;
    meshRef.current.rotation.y = clock.getElapsedTime() * 0.45;
  });

  return (
    <group
      position={node.pos}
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
      <mesh ref={meshRef} castShadow>
        <boxGeometry args={[0.72, 0.46, 0.72]} />
        <meshStandardMaterial
          color={selected ? '#191f28' : node.color}
          emissive={selected ? '#3182f6' : node.color}
          emissiveIntensity={selected ? 0.65 : hovered ? 0.4 : 0.15}
          roughness={0.25}
          metalness={0.2}
        />
      </mesh>
      <CanvasLabel
        position={[0, 0.68, 0]}
        title={node.short}
        accent={selected ? '#3182f6' : node.color}
        scale={[1.85, 0.48]}
        onClick={onSelect}
      />
    </group>
  );
}

/**
 * 코드베이스 모듈 간 3D 의존성 아크 (import / MQTT / Serial / GPIO / WS / MJPEG)
 */
function DependencyEdge({ edge, fromNode, toNode, selected, onSelect }) {
  const [hovered, setHovered] = useState(false);
  const dotRef = useRef();

  const { geo, curve } = useMemo(() => {
    const a = new THREE.Vector3(...fromNode.pos);
    const b = new THREE.Vector3(...toNode.pos);
    const mid = a.clone().lerp(b, 0.5);
    mid.y += edge.kind === 'import' ? 0.55 : 1.15;
    const c = new THREE.CatmullRomCurve3([a, mid, b]);
    const r = edge.kind === 'import' ? 0.022 : 0.036;
    return { geo: new THREE.TubeGeometry(c, 28, r, 7, false), curve: c };
  }, [fromNode, toNode, edge.kind]);

  useEffect(() => () => geo.dispose(), [geo]);

  useFrame(({ clock }) => {
    if (!dotRef.current) return;
    const speed = edge.kind === 'import' ? 0.16 : 0.34;
    const u = (clock.getElapsedTime() * speed) % 1;
    dotRef.current.position.copy(curve.getPointAt(u));
  });

  return (
    <group>
      <mesh
        geometry={geo}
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
          color={selected ? '#191f28' : edge.color}
          emissive={selected ? '#3182f6' : edge.color}
          emissiveIntensity={selected ? 0.75 : hovered ? 0.45 : 0.18}
          transparent
          opacity={edge.kind === 'import' ? 0.65 : 0.92}
        />
      </mesh>
      <mesh ref={dotRef}>
        <sphereGeometry args={[edge.kind === 'import' ? 0.065 : 0.095, 8, 8]} />
        <meshBasicMaterial color="#191f28" />
      </mesh>
    </group>
  );
}

/**
 * View 3: 전체 코드베이스 모듈 의존성 3D 네트워크
 */
export function View3CodebaseGraph({ selectedItem, onSelect }) {
  const nodeMap = useMemo(() => {
    const m = {};
    CODEBASE_NODES.forEach((n) => {
      m[n.id] = n;
    });
    return m;
  }, []);

  return (
    <group>
      <gridHelper args={[24, 30, '#d1d6db', '#e5e8eb']} position={[0, -2.55, 0]} />

      {/* 7개 폴더 클러스터 플랫폼 (화이트 건축 플랫폼) */}
      {CODEBASE_CLUSTERS.map((cl) => (
        <group key={cl.id} position={cl.center}>
          <mesh receiveShadow>
            <boxGeometry args={cl.size} />
            <meshStandardMaterial
              color="#ffffff"
              roughness={0.6}
              metalness={0.05}
              transparent
              opacity={0.94}
            />
          </mesh>
          <mesh position={[0, cl.size[1] * 0.55, 0]}>
            <boxGeometry args={[cl.size[0] + 0.06, 0.035, cl.size[2] + 0.06]} />
            <meshBasicMaterial color={cl.color} transparent opacity={0.75} />
          </mesh>
          <CanvasLabel
            position={[0, -0.45, cl.size[2] * 0.52]}
            title={cl.label}
            accent={cl.color}
            scale={[2.6, 0.58]}
          />
        </group>
      ))}

      {/* 실제 코드 파일 노드들 */}
      {CODEBASE_NODES.map((node) => (
        <ModuleNode
          key={node.id}
          node={node}
          selected={selectedItem?.type === 'code_node' && selectedItem?.id === node.id}
          onSelect={() =>
            onSelect({
              type: 'code_node',
              id: node.id,
              data: node,
              edges: CODEBASE_EDGES.filter((e) => e.from === node.id || e.to === node.id).map((e) => ({
                ...e,
                fromLabel: nodeMap[e.from]?.label,
                toLabel: nodeMap[e.to]?.label,
              })),
            })
          }
        />
      ))}

      {/* 실제 모듈 간 의존성 / 토픽 / 시리얼 / GPIO 엣지 */}
      {CODEBASE_EDGES.map((edge) => {
        const fromNode = nodeMap[edge.from];
        const toNode = nodeMap[edge.to];
        if (!fromNode || !toNode) return null;
        return (
          <DependencyEdge
            key={edge.id}
            edge={edge}
            fromNode={fromNode}
            toNode={toNode}
            selected={selectedItem?.type === 'code_edge' && selectedItem?.id === edge.id}
            onSelect={() =>
              onSelect({
                type: 'code_edge',
                id: edge.id,
                data: {
                  ...edge,
                  fromNode,
                  toNode,
                },
              })
            }
          />
        );
      })}
    </group>
  );
}
