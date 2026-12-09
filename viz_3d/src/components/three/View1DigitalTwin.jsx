import React from 'react';
import {
  COMM_WIRES,
  HARDWARE_NODES,
  LEVEL_META,
} from '../../data/systemData';
import {
  CommWire,
  ControlMonitor,
  Esp32Board,
  L293dAndMotors,
  RaspberryPiBoard,
  SafetyIoBoard,
  UsbSpeaker,
} from './ScenePrimitives';

/**
 * 화면 1: 전체 장치 (Pi A · Pi B · Pi D · Pi C · ESP32 · 7인치 화면 · 스피커 · 모터)
 */
const ZONE_KO = { inner: '위험 구역', middle: '경고 구역', visible: '안전 (보임)', none: '없음' };

export function View1DigitalTwin({ scenario, selectedItem, onSelect, wireFilter }) {
  const isSel = (type, id) => selectedItem?.type === type && selectedItem?.id === id;

  const filteredWires = COMM_WIRES.filter((w) => {
    if (wireFilter === 'all') return true;
    return w.category === wireFilter;
  });

  return (
    <group>
      {/* 라이트 스튜디오 워크벤치 바닥 플레이트 & 은은한 그리드 */}
      <mesh position={[0, -0.04, 0.3]} receiveShadow>
        <boxGeometry args={[21, 0.08, 13.8]} />
        <meshStandardMaterial color="#ffffff" roughness={0.78} metalness={0.05} />
      </mesh>
      <gridHelper args={[21, 28, '#d1d6db', '#e5e8eb']} position={[0, 0.005, 0.3]} />

      {/* 3개 기능 구역 바닥 언더레이 (Edge AI / Central / Fail-Safe Actuators) */}
      <mesh position={[-6.4, 0.012, 0.7]} rotation={[-Math.PI / 2, 0, 0]}>
        <planeGeometry args={[4.6, 12.2]} />
        <meshBasicMaterial color="#e8f3ff" transparent opacity={0.75} />
      </mesh>
      <mesh position={[1.5, 0.012, -3.5]} rotation={[-Math.PI / 2, 0, 0]}>
        <planeGeometry args={[10.5, 4.6]} />
        <meshBasicMaterial color="#f3ebff" transparent opacity={0.65} />
      </mesh>
      <mesh position={[5.1, 0.012, 3.6]} rotation={[-Math.PI / 2, 0, 0]}>
        <planeGeometry args={[8.4, 5.4]} />
        <meshBasicMaterial
          color={scenario.latched ? '#ffeeee' : '#fff8e6'}
          transparent
          opacity={0.85}
        />
      </mesh>

      {/* 1) Pi A: 손 끼임 AI 노드 */}
      <RaspberryPiBoard
        position={[-6.4, 0.02, -3.5]}
        name="Pi A · 손 감지"
        role={scenario.mqttAlive.hand ? `손 구역: ${ZONE_KO[scenario.handMsg.zone]}` : '연결 끊김 (offline)'}
        badge={scenario.mqttAlive.hand ? `zone ${scenario.handMsg.zone}` : '끊김'}
        pinsText="AI 카메라 · MQTT · :8000/:8001"
        accent="#3182f6"
        hasCamera
        statusOk={scenario.mqttAlive.hand}
        alertColor={
          !scenario.mqttAlive.hand || scenario.handMsg.signal.inner
            ? '#f04452'
            : scenario.handMsg.signal.middle
              ? '#fe9800'
              : null
        }
        selected={isSel('node', 'pi_a')}
        onSelect={() => onSelect({ type: 'node', id: 'pi_a', data: HARDWARE_NODES.pi_a })}
      />

      {/* 2) Pi B: 쓰러짐 + 2인 1조 AI 노드 */}
      <RaspberryPiBoard
        position={[-6.4, 0.02, 2.6]}
        name="Pi B · 쓰러짐 감지"
        role={`작업자 ${scenario.fallMsg.people}명 · 누움 ${scenario.fallMsg.lying_sec}초`}
        badge={
          scenario.fallMsg.signal.fall
            ? '쓰러짐 확정'
            : scenario.fallMsg.people === 0
              ? '0명'
              : scenario.fallMsg.people < 2
                ? '1명'
                : '정상'
        }
        pinsText="카메라 · MQTT · :8000/:8001"
        accent="#03b26c"
        hasCamera
        statusOk={scenario.mqttAlive.fall}
        alertColor={
          !scenario.mqttAlive.fall || scenario.fallMsg.signal.fall || scenario.fallMsg.people === 0
            ? '#f04452'
            : scenario.fallMsg.people < 2
              ? '#fe9800'
              : null
        }
        selected={isSel('node', 'pi_b')}
        onSelect={() => onSelect({ type: 'node', id: 'pi_b', data: HARDWARE_NODES.pi_b })}
      />

      {/* 2-1) Pi D: 보조 쓰러짐 카메라 (결과는 Pi B로) */}
      <RaspberryPiBoard
        position={[-6.4, 0.02, 5.9]}
        name="Pi D · 보조 카메라"
        role={`쓰러짐 보조 · 누움 ${scenario.fallMsg.lying_sec}초`}
        badge={scenario.fallMsg.signal.fall ? '쓰러짐 봄' : '→ Pi B'}
        pinsText="카메라 · MQTT → Pi B"
        accent="#0d9488"
        hasCamera
        statusOk={scenario.mqttAlive.fall}
        alertColor={scenario.fallMsg.signal.fall ? '#f04452' : null}
        selected={isSel('node', 'pi_d')}
        onSelect={() => onSelect({ type: 'node', id: 'pi_d', data: HARDWARE_NODES.pi_d })}
      />

      {/* 3) Pi C: 중앙 판단 & 관제 노드 */}
      <RaspberryPiBoard
        position={[0.7, 0.02, -3.4]}
        name="Pi C · 중앙 판단"
        role={`${scenario.level}단계 · ${scenario.reason}`}
        badge={LEVEL_META[scenario.level].name}
        pinsText="브로커 1883/9001 · USB → ESP32"
        accent="#7c3aed"
        isBroker
        statusOk={scenario.mqttAlive.central}
        alertColor={scenario.level >= 2 ? LEVEL_META[scenario.level].color : null}
        selected={isSel('node', 'pi_c')}
        onSelect={() => onSelect({ type: 'node', id: 'pi_c', data: HARDWARE_NODES.pi_c })}
      />

      {/* 4) 7인치 화면 · 모니터링 웹 */}
      <ControlMonitor
        position={[6.2, 0.02, -3.4]}
        scenario={scenario}
        selected={isSel('node', 'monitor')}
        onSelect={() => onSelect({ type: 'node', id: 'monitor', data: HARDWARE_NODES.monitor })}
      />

      {/* 5) USB 음성 스피커 */}
      <UsbSpeaker
        position={[3.8, 0.02, -5.2]}
        scenario={scenario}
        selected={isSel('node', 'speaker')}
        onSelect={() => onSelect({ type: 'node', id: 'speaker', data: HARDWARE_NODES.speaker })}
      />

      {/* 6) ESP32 최종 안전 인터록 MCU */}
      <Esp32Board
        position={[3.2, 0.02, 2.7]}
        scenario={scenario}
        selected={isSel('node', 'esp32')}
        onSelect={() => onSelect({ type: 'node', id: 'esp32', data: HARDWARE_NODES.esp32 })}
      />

      {/* 7) L293D 드라이버 & TT 모터 1개 */}
      <L293dAndMotors
        position={[7.2, 0.02, 2.7]}
        motorRunning={scenario.motor}
        latched={scenario.latched}
        selected={isSel('node', 'motors')}
        onSelect={() => onSelect({ type: 'node', id: 'motors', data: HARDWARE_NODES.motors })}
      />

      {/* 8) RGB LED · 부저 패널 */}
      <SafetyIoBoard
        position={[3.4, 0.02, 5.5]}
        scenario={scenario}
        selected={isSel('node', 'safety_io')}
        onSelect={() => onSelect({ type: 'node', id: 'safety_io', data: HARDWARE_NODES.safety_io })}
      />

      {/* 10) 모든 실제 통신선 & 배선 (클릭 시 우측 인스펙터 연동) */}
      {filteredWires.map((wire) => {
        const dyn = wire.getDynamicState(scenario);
        return (
          <CommWire
            key={wire.id}
            wire={wire}
            dynamicState={dyn}
            selected={isSel('wire', wire.id)}
            radius={wire.category === 'serial' || wire.category === 'mqtt' ? 0.05 : 0.04}
            packetCount={3}
            onSelect={() =>
              onSelect({
                type: 'wire',
                id: wire.id,
                data: wire,
                dynamicState: dyn,
              })
            }
          />
        );
      })}
    </group>
  );
}
