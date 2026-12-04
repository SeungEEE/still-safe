// 접속 주소 정하기
// 우선순위: 주소창 ?mqtt= / ?cam_a= / ?cam_a_view= ...  >  .env (VITE_MQTT_URL / VITE_CAM_A_LAN / VITE_CAM_A_WIFI ...)  >  기본값
// 기본값: 이 페이지를 연 컴퓨터(Pi C)의 9001 웹소켓, 카메라는 주소가 없으면 꺼 둠

const params = new URLSearchParams(location.search);
const pageHost = location.hostname || "localhost";

export const MQTT_URL: string =
  params.get("mqtt") ?? import.meta.env.VITE_MQTT_URL ?? `ws://${pageHost}:9001`;

// 카메라마다 영상이 두 개: 원본(8000), 표시 영상(8001, 마스크·구역·박스를 그린 것)
// 둘 다 있으면 카메라 왼쪽 아래 버튼으로 바꿔 본다. 한 번에 하나만 받는다.
export interface CamConfig {
  id: string;           // index.html 의 요소 id 앞부분 (cam-a, cam-b)
  raw: string | null;   // 원본 MJPEG 주소
  view: string | null;  // 표시 영상 MJPEG 주소. 원본, 표시 둘 다 없으면 "주소가 설정되지 않았어요"
}

// 영상은 페이지를 연 브라우저가 Pi A·B 에 직접 받으러 간다. 그래서 어디서 열었는지에 따라 닿는 주소가 다르다.
//   7인치 화면 (Pi C 안, localhost)  -> 랜선 주소
//   랜선 주소로 연 페이지 (같은 /24)  -> 랜선 주소
//   그 밖 (휴대폰, 노트북 와이파이)   -> 와이파이 주소 (없으면 랜선 주소)
const CAM_PORT = { raw: 8000, view: 8001 };
const LOCAL = ["", "localhost", "127.0.0.1", "[::1]"];
const net24 = (host: string) => host.split(".").slice(0, 3).join(".");

function pickHost(lan: string | undefined, wifi: string | undefined): string | null {
  if (!lan || !wifi) return lan || wifi || null;
  const page = location.hostname;
  return LOCAL.includes(page) || net24(page) === net24(lan) ? lan : wifi;
}

const env = import.meta.env;
function cam(id: string, key: "a" | "b", lan: string | undefined, wifi: string | undefined): CamConfig {
  // 주소창에 이 카메라 주소를 하나라도 주면 .env 는 쓰지 않는다 (섞이지 않게)
  const raw = params.get(`cam_${key}`);
  const view = params.get(`cam_${key}_view`);
  if (raw || view) return { id, raw, view };

  const host = pickHost(lan, wifi);
  const url = (port: number) => (host ? `http://${host}:${port}/stream.mjpg` : null);
  return { id, raw: url(CAM_PORT.raw), view: url(CAM_PORT.view) };
}

export const CAMS: CamConfig[] = [
  cam("cam-a", "a", env.VITE_CAM_A_LAN, env.VITE_CAM_A_WIFI), // Pi A 손
  cam("cam-b", "b", env.VITE_CAM_B_LAN, env.VITE_CAM_B_WIFI), // Pi B 쓰러짐
];

export const STATE_TOPIC = "stillsafe/central/state";
// 중앙이 남긴 최근 기록 + 오늘 요약 (retain, central/eventlog.py). 화면을 새로 열어도 바로 보인다
export const LOG_TOPIC = "stillsafe/central/log";
// 기록 CSV: 이 페이지를 준 Pi C 웹 서버(deploy/web_server.py)의 /logs/. "오늘"은 Pi C 날짜로 서버가 알려 준다
export const LOG_FILES_URL = "/logs/";
export const LOG_FILES_REFRESH_MS = 30000;
// 블랙박스(위험 순간 앞뒤 녹화) (recorder/ 가 저장, 웹 서버의 /recordings/). 3단계 기록 줄의 [▶ 영상] 으로 재생
export const REC_URL = "/recordings/";   // 오늘 파일이 새로 생겼는지 다시 확인하는 간격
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
// 손 감지 카메라 방향 버튼: ?admin=1 일 때만 보인다 (관리자 노트북, 7인치 화면 키오스크 주소에 붙인다).
// 청중·휴대폰이 카메라를 돌려 손 구역 판단이 흔들리지 않게. 재가동 버튼(?control=1)과는 따로 정한다.
// 화면에서 숨기는 것일 뿐 막는 것은 아니다 (주소를 알면 누구나 붙일 수 있다). Pi A hand/camera_tilt.py 가 받는다.
export const ADMIN: boolean = params.get("admin") === "1";
// 누르는 동안 MOUNT_REPEAT_MS 마다 지금 방향을 보낸다. Pi A 는 0.5초 넘게 안 오면 스스로 멈춘다.
export const MOUNT_TOPIC = "stillsafe/mount/cmd";
export const MOUNT_REPEAT_MS = 150;
export const SCREEN_AUTO_QUERY = "(min-width: 700px) and (max-height: 560px)";
