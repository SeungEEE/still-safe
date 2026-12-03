import React, { useEffect, useRef } from 'react';
import * as THREE from 'three';
import { useFrame, useThree } from '@react-three/fiber';
import { OrbitControls } from '@react-three/drei';

// 3가지 뷰별 최적 카메라 프리셋
export const VIEW_PRESETS = {
  // 시야각(fov 32)을 좁히고 멀리서 봐서 앞뒤 이름표 크기 차이를 줄임
  1: { position: [0.4, 20.4, 14.6], target: [0.4, 0.4, 0.6] },
  2: { position: [-1.6, 13.1, 17.2], target: [-1.8, 1.1, 0.2] },
  3: { position: [0.6, 12.6, 21.0], target: [0.2, 0.7, 0.0] },
};

export function CameraRig({ activeView, resetNonce }) {
  const controlsRef = useRef();
  const { camera } = useThree();
  const animatingRef = useRef(false);
  const desiredPos = useRef(new THREE.Vector3(...VIEW_PRESETS[1].position));
  const desiredTarget = useRef(new THREE.Vector3(...VIEW_PRESETS[1].target));

  useEffect(() => {
    const preset = VIEW_PRESETS[activeView] || VIEW_PRESETS[1];
    desiredPos.current.set(...preset.position);
    desiredTarget.current.set(...preset.target);
    animatingRef.current = true;
  }, [activeView, resetNonce]);

  useFrame((_, delta) => {
    if (!animatingRef.current || !controlsRef.current) return;
    const t = Math.min(1, delta * 5.0);
    camera.position.lerp(desiredPos.current, t);
    controlsRef.current.target.lerp(desiredTarget.current, t);
    controlsRef.current.update();

    if (
      camera.position.distanceTo(desiredPos.current) < 0.06 &&
      controlsRef.current.target.distanceTo(desiredTarget.current) < 0.06
    ) {
      animatingRef.current = false;
    }
  });

  return (
    <OrbitControls
      ref={controlsRef}
      makeDefault
      enableDamping
      dampingFactor={0.07}
      maxPolarAngle={Math.PI * 0.48}
      minDistance={4.5}
      maxDistance={45}
      onStart={() => {
        // 사용자가 직접 마우스로 조작하면 즉시 프리셋 보간 중단
        animatingRef.current = false;
      }}
    />
  );
}
