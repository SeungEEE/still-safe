import React from 'react';
import {
  COMM_WIRES,
  HARDWARE_NODES,
  LEVEL_META,
} from '../../data/systemData';
import {
  CommWire,
  CommonGndRail,
  ControlMonitor,
  Esp32Board,
  L293dAndMotors,
  RaspberryPiBoard,
  SafetyIoBoard,
  UsbSpeaker,
} from './ScenePrimitives';

/**
 * View 1: 전체 시스템 디지털 트윈 (Pi A · Pi B · Pi C · ESP32 · 관제 모니터 · 롤러 모터)
 */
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
      <mesh position={[-6.4, 0.012, -0.3]} rotation={[-Math.PI / 2, 0, 0]}>
        <planeGeometry args={[4.6, 10.2]} />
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
        name="Pi A · 손 끼임 AI"
        role="hand/ · GPIO27(위험)/17(경고) · :8000"
        badge={scenario.mqttAlive.hand ? `ZONE: ${scenario.handMsg.zone.toUpperCase()}` : 'MQTT TIMEOUT'}
        pinsText="GPIO27→ESP25(BK) · GPIO17→PiC(WARN)"
        accent="#3182f6"
        hasCamera
        statusOk={scenario.mqttAlive.hand}
        alertColor={
          !scenario.gpio.handDangerHigh
            ? '#f04452'
            : !scenario.gpio.handWarnHigh
              ? '#fe9800'
              : !scenario.mqttAlive.hand
                ? '#f04452'
                : null
        }
        selected={isSel('node', 'pi_a')}
        onSelect={() => onSelect({ type: 'node', id: 'pi_a', data: HARDWARE_NODES.pi_a })}
      />

      {/* 2) Pi B: 쓰러짐 + 2인 1조 AI 노드 */}
      <RaspberryPiBoard
        position={[-6.4, 0.02, 2.6]}
        name="Pi B · 쓰러짐 AI"
        role={`fall/ · people=${scenario.fallMsg.people} · GPIO17`}
        badge={
          scenario.fallMsg.signal.fall
            ? `FALL ${scenario.fallMsg.lying_sec}s!`
            : scenario.fallMsg.people < 2
              ? 'PEOPLE < 2'
              : '10 FPS ONNX'
        }
        pinsText="GPIO17→PiC22 & ESP26 · MJPEG 8000/8001"
        accent="#03b26c"
        hasCamera
        statusOk={scenario.mqttAlive.fall}
        alertColor={
          !scenario.gpio.fallDangerHigh
            ? '#f04452'
            : scenario.fallMsg.people < 2
              ? '#fe9800'
              : !scenario.mqttAlive.fall
                ? '#f04452'
                : null
        }
        selected={isSel('node', 'pi_b')}
        onSelect={() => onSelect({ type: 'node', id: 'pi_b', data: HARDWARE_NODES.pi_b })}
      />

      {/* 3) Pi C: 중앙 판단 & 관제 노드 */}
      <RaspberryPiBoard
        position={[0.7, 0.02, -3.4]}
        name="Pi C · 중앙 관제"
        role={`Mosquitto 1883/9001 · LEVEL:${scenario.level}`}
        badge={scenario.gpioMismatch ? 'GPIO MISMATCH!' : `RULES: ${scenario.reason.toUpperCase()}`}
        pinsText="IN: GPIO17/27/22 · USB /dev/ttyUSB0"
        accent="#7c3aed"
        isBroker
        statusOk={scenario.mqttAlive.central && !scenario.gpioMismatch}
        alertColor={scenario.level >= 2 ? LEVEL_META[scenario.level].color : null}
        selected={isSel('node', 'pi_c')}
        onSelect={() => onSelect({ type: 'node', id: 'pi_c', data: HARDWARE_NODES.pi_c })}
      />

      {/* 4) HDMI 관제 모니터 (web/ & display/) */}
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

      {/* 7) L293D 드라이버 & TT 롤러 모터 ×2 */}
      <L293dAndMotors
        position={[7.2, 0.02, 2.7]}
        motorRunning={scenario.motor}
        latched={scenario.latched}
        selected={isSel('node', 'motors')}
        onSelect={() => onSelect({ type: 'node', id: 'motors', data: HARDWARE_NODES.motors })}
      />

      {/* 8) LED ×3 · 부저 · 시작 토글 스위치 A/B 패널 */}
      <SafetyIoBoard
        position={[3.4, 0.02, 5.5]}
        scenario={scenario}
        selected={isSel('node', 'safety_io')}
        onSelect={() => onSelect({ type: 'node', id: 'safety_io', data: HARDWARE_NODES.safety_io })}
      />

      {/* 9) 공통 GND 구리 레일 */}
      <CommonGndRail
        selected={isSel('node', 'gnd_rail')}
        onSelect={() => onSelect({ type: 'node', id: 'gnd_rail', data: HARDWARE_NODES.gnd_rail })}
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
            radius={wire.category === 'gpio' || wire.category === 'serial' ? 0.05 : 0.038}
            packetCount={wire.category === 'gpio' ? 4 : 3}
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
