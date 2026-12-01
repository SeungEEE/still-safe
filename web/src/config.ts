// 접속 주소 정하기
// 우선순위: 주소창 ?mqtt= / ?cam_a= / ?cam_b=  >  .env (VITE_MQTT_URL / VITE_CAM_A_URL / VITE_CAM_B_URL)  >  기본값
// 기본값: 이 페이지를 연 컴퓨터(Pi C)의 9001 웹소켓, 카메라는 주소가 없으면 꺼 둠

const params = new URLSearchParams(location.search);
const pageHost = location.hostname || "localhost";

export const MQTT_URL: string =
  params.get("mqtt") ?? import.meta.env.VITE_MQTT_URL ?? `ws://${pageHost}:9001`;

export interface CamConfig {
  id: string;          // index.html 의 요소 id 앞부분 (cam-a, cam-b)
  url: string | null;  // MJPEG 주소. 없으면 "주소가 설정되지 않았어요"
}

export const CAMS: CamConfig[] = [
  { id: "cam-a", url: params.get("cam_a") ?? import.meta.env.VITE_CAM_A_URL ?? null }, // Pi A 손
  { id: "cam-b", url: params.get("cam_b") ?? import.meta.env.VITE_CAM_B_URL ?? null }, // Pi B 쓰러짐
];

export const STATE_TOPIC = "stillsafe/central/state";
// 현장 정보(인원, 손 위치, 누운 시간)를 보여 주려고 Pi A·B 메시지도 직접 받는다. 판단은 중앙 상태만 따른다.
export const HAND_TOPIC = "stillsafe/hand";
export const FALL_TOPIC = "stillsafe/fall";

// 중앙은 1초마다 상태를 보낸다. 이 시간 넘게 없으면 "중앙 응답 없음"
export const STALE_MS = 3000;

// 카메라가 끊기면 이 간격으로 다시 시도
export const CAM_RETRY_MS = 3000;

// 화면 모드: ?view=screen 이면 한 화면 모드(스크롤 없음), ?view=full 이면 항상 보통 화면.
// 없으면 화면이 낮고 넓을 때(7인치 800x480 등) 자동으로 한 화면 모드.
export const VIEW: string | null = params.get("view");

// 재가동 버튼: ?control=1 일 때만 보인다 (7인치 화면 키오스크 주소에만 붙인다).
// 기계 옆에서 현장을 보며 누르게 하려는 것. 버튼은 요청만 보내고, 할지 말지는 중앙이 정한다.
export const CONTROL: boolean = params.get("control") === "1";
export const CMD_TOPIC = "stillsafe/central/cmd";
export const RESULT_TOPIC = "stillsafe/central/cmd_result";
export const CONFIRM_MS = 3000;   // 한 번 누르면 이 시간 안에 한 번 더 눌러야 보낸다
export const RESULT_WAIT_MS = 3000; // 이 시간 안에 중앙 답이 없으면 "응답 없음"
export const SCREEN_AUTO_QUERY = "(min-width: 700px) and (max-height: 560px)";
