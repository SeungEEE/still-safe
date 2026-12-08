TWO_PERSON_SEC = 10   # 2인 1조: 1명이 이 시간(초) 이어지면 1단계(주의)
ONE_PERSON_SEC = 15   # 1명이 이 시간(초) 이어지면 3단계(one_person)로 멈춤. 주의(10초) 뒤 5초 안에 2명이 돌아오지 않으면
NO_PEOPLE_SEC = 5     # 0명: 바로 1단계(주의), 이 시간(초) 이어지면 3단계(no_people). 잠깐 화면 밖으로 나가도 멈추지 않게

def decide_level(hand, fall, all_ok, short_sec, empty_sec):
    """hand, fall: 마지막으로 받은 메시지 (딕셔너리)
    all_ok: 장치 두 개가 모두 정상이면 True
    short_sec: 인원 부족(2명 미만)이 이어진 시간, empty_sec: 0명이 이어진 시간
    돌려주는 값: (단계, 이유)"""

    # 3 위험
    if not all_ok:
        return 3, "device_error"

    if hand["signal"]["inner"]:
        return 3, "hand_inner"

    if fall["signal"]["fall"]:
        return 3, "fall"

    if fall["people"] == 0 and empty_sec >= NO_PEOPLE_SEC:   # 아무도 없음이 이어짐: 멈춤
        return 3, "no_people"

    if fall["people"] == 1 and short_sec >= ONE_PERSON_SEC:  # 1명뿐임이 이어짐: 멈춤
        return 3, "one_person"

    # 2 경고
    if hand["signal"]["middle"]:
        return 2, "hand_middle"

    # 1 주의 (0명은 바로, 1명은 TWO_PERSON_SEC 이어지면)
    if fall["people"] == 0 or short_sec >= TWO_PERSON_SEC:
        return 1, "two_people"

    # 0 안전
    return 0, "safe"


def active_reasons(hand, fall, all_ok, short_sec, empty_sec):
    """지금 걸려 있는 이유를 전부, decide_level 과 같은 순서(위험한 것부터)로 돌려준다. 기록용.
    첫 번째가 decide_level 의 이유와 같다. 장치 이상이면 다른 값은 믿을 수 없으므로 그것 하나만."""
    if not all_ok:
        return ["device_error"]
    found = []
    no_people = fall["people"] == 0 and empty_sec >= NO_PEOPLE_SEC
    one_person = fall["people"] == 1 and short_sec >= ONE_PERSON_SEC
    if hand["signal"]["inner"]:
        found.append("hand_inner")
    if fall["signal"]["fall"]:
        found.append("fall")
    if no_people:
        found.append("no_people")
    if one_person:
        found.append("one_person")
    if hand["signal"]["middle"]:
        found.append("hand_middle")
    if not (no_people or one_person) and (fall["people"] == 0 or short_sec >= TWO_PERSON_SEC):   # 멈춤 이유로 이미 남김
        found.append("two_people")
    return found or ["safe"]


def restart_block(level, all_ok, esp_ok, sent_level, people):
    """재가동 요청을 받았을 때 막아야 하면 이유를, 해도 되면 None 을 돌려준다.
    level: 지금 중앙이 정한 단계 (유지 규칙까지 적용한 값)
    sent_level: ESP32 에 마지막으로 보낸 단계 (ESP32 가 아는 단계)
    people: Pi B 가 센 지금 인원"""
    if not esp_ok:
        return "esp32_no_response"
    if not all_ok:
        return "device_error"
    if level != 0:
        return f"level_{level}"        # 주의·경고·위험이면 시작하지 않음 (0단계에서만)
    if people < 2:
        return "not_two_people"        # 2인 1조: 1명이 10초 안 됐으면 0단계지만, 시작은 2명이 있을 때만
    if sent_level != 0:
        return "esp32_not_level_0"     # ESP32 가 아직 0단계를 모름 (보내기 전/실패)
    return None


# ---------- 시험 ----------

def make_hand(inner=False, middle=False, zone=None):
    """Pi A 메시지 중 판단에 쓰는 부분만 만든다.
    zone을 안 주면 signal에 맞춰 정한다."""
    if zone is None:
        zone = "inner" if inner else "middle" if middle else "none"
    return {"zone": zone, "signal": {"inner": inner, "middle": middle}}


def make_fall(fall=False, people=2):
    """Pi B 메시지 중 판단에 쓰는 부분만 만든다."""
    return {"people": people, "signal": {"fall": fall}}


# (설명, hand, fall, all_ok, short_sec, empty_sec, 기대 단계, 기대 이유)
CASES = [
    # 기본: 하나씩만 걸릴 때
    ("안전",                    make_hand(),            make_fall(),                True,  0,   0,  0, "safe"),
    ("경고 구역",               make_hand(middle=True), make_fall(),                True,  0,   0,  2, "hand_middle"),
    ("위험 구역",               make_hand(inner=True),  make_fall(),                True,  0,   0,  3, "hand_inner"),
    ("쓰러짐",                  make_hand(),            make_fall(fall=True),       True,  0,   0,  3, "fall"),
    ("인원 부족 12초",          make_hand(),            make_fall(people=1),        True,  12,  0,  1, "two_people"),
    ("장치 이상",               make_hand(),            make_fall(),                False, 0,   0,  3, "device_error"),

    # 우선순위: 둘 이상 동시에 걸릴 때 (높은 단계, 같은 단계면 위에서 먼저 검사한 것)
    ("장치 이상 + 위험 구역",   make_hand(inner=True),  make_fall(),                False, 0,   0,  3, "device_error"),
    ("위험 구역 + 쓰러짐",      make_hand(inner=True),  make_fall(fall=True),       True,  0,   0,  3, "hand_inner"),
    ("위험 + 경고 신호 동시",   make_hand(inner=True, middle=True), make_fall(),    True,  0,   0,  3, "hand_inner"),
    ("쓰러짐 + 경고 구역",      make_hand(middle=True), make_fall(fall=True),       True,  0,   0,  3, "fall"),
    ("쓰러짐 + 사람 1명",       make_hand(),            make_fall(fall=True, people=1), True, 5, 0, 3, "fall"),
    ("경고 구역 + 인원 부족",   make_hand(middle=True), make_fall(people=1),        True,  5,   0,  2, "hand_middle"),

    # 경계값: TWO_PERSON_SEC = 10
    ("인원 부족 9.9초",         make_hand(),            make_fall(people=1),        True,  9.9, 0,  0, "safe"),
    ("인원 부족 정확히 10초",   make_hand(),            make_fall(people=1),        True,  10,  0,  1, "two_people"),
    ("인원 부족 5초는 아직 안전", make_hand(),          make_fall(people=1),        True,  5,   0,  0, "safe"),
    ("인원 부족 1초",           make_hand(),            make_fall(people=1),        True,  1,   0,  0, "safe"),

    # 1명: ONE_PERSON_SEC = 15 이어지면 3단계
    ("1명 14.9초는 아직 주의",  make_hand(),            make_fall(people=1),        True,  14.9, 0, 1, "two_people"),
    ("1명 정확히 15초면 위험",  make_hand(),            make_fall(people=1),        True,  15,  0,  3, "one_person"),
    ("1명 15초 + 경고 구역",    make_hand(middle=True), make_fall(people=1),        True,  15,  0,  3, "one_person"),
    ("1명 15초 + 위험 구역",    make_hand(inner=True),  make_fall(people=1),        True,  15,  0,  3, "hand_inner"),
    ("1명 15초 + 쓰러짐",       make_hand(),            make_fall(fall=True, people=1), True, 15, 0, 3, "fall"),
    ("1명 20초 뒤 0명 3초",     make_hand(),            make_fall(people=0),        True,  23,  3,  1, "two_people"),

    # 0명: 바로 1단계 주의, NO_PEOPLE_SEC(5) 이어지면 3단계
    ("0명 되자마자 주의",       make_hand(),            make_fall(people=0),        True,  0,   0,  1, "two_people"),
    ("0명 4.9초는 아직 주의",   make_hand(),            make_fall(people=0),        True,  4.9, 4.9, 1, "two_people"),
    ("0명 정확히 5초면 위험",   make_hand(),            make_fall(people=0),        True,  5,   5,  3, "no_people"),
    ("1명 10초 뒤 0명 3초",     make_hand(),            make_fall(people=0),        True,  13,  3,  1, "two_people"),
    ("0명 + 경고 구역 (기다리는 중)", make_hand(middle=True), make_fall(people=0),  True,  3,   3,  2, "hand_middle"),
    ("0명 + 경고 구역 5초",     make_hand(middle=True), make_fall(people=0),        True,  5,   5,  3, "no_people"),
    ("0명 + 위험 구역",         make_hand(inner=True),  make_fall(people=0),        True,  0,   0,  3, "hand_inner"),
    ("장치 이상 + 0명",         make_hand(),            make_fall(people=0),        False, 20,  20, 3, "device_error"),
    ("3명은 안전",              make_hand(),            make_fall(people=3),        True,  0,   0,  0, "safe"),

    # zone과 signal이 다를 때: 판단은 확정값(signal)으로만 한다
    ("위험 구역 첫 프레임 (확정 전)", make_hand(zone="inner"), make_fall(),         True,  0,   0,  0, "safe"),
    ("zone만 middle, signal 아직", make_hand(zone="middle"), make_fall(),           True,  0,   0,  0, "safe"),
    ("손 보임, 박스 밖",        make_hand(zone="visible"), make_fall(),             True,  0,   0,  0, "safe"),
]


# 재가동: (설명, level, all_ok, esp_ok, sent_level, people, 기대 결과)
RESTART_CASES = [
    ("모두 정상, 0단계",        0, True,  True,  0,    2, None),
    ("3명도 시작",              0, True,  True,  0,    3, None),
    ("주의 (인원 부족)",        1, True,  True,  1,    1, "level_1"),
    ("경고 구역",               2, True,  True,  2,    2, "level_2"),
    ("위험",                    3, True,  True,  3,    2, "level_3"),
    ("장치 이상",               3, False, True,  3,    2, "device_error"),
    ("ESP32 응답 없음",         0, True,  False, 0,    2, "esp32_no_response"),
    ("ESP32 응답 모름 (시작 직후)", 0, True, None, 0,  2, "esp32_no_response"),
    ("ESP32 가 아직 0단계 모름", 0, True,  True,  None, 2, "esp32_not_level_0"),
    ("방금 3 -> 0, 아직 못 보냄", 0, True, True,  3,    2, "esp32_not_level_0"),
    ("1명 (10초 전이라 0단계)", 0, True,  True,  0,    1, "not_two_people"),
    ("0명은 1단계라 level_1",   1, True,  True,  1,    0, "level_1"),
    ("1명 + ESP32 아직 모름",   0, True,  True,  None, 1, "not_two_people"),
]


# 기록용 겹친 이유: (설명, hand, fall, all_ok, short_sec, empty_sec, 기대 목록)
ACTIVE_CASES = [
    ("안전",                    make_hand(),            make_fall(),                True,  0,  0,  ["safe"]),
    ("위험 구역 + 쓰러짐",      make_hand(inner=True),  make_fall(fall=True),       True,  0,  0,  ["hand_inner", "fall"]),
    ("쓰러짐 + 경고 + 인원 부족", make_hand(middle=True), make_fall(fall=True, people=1), True, 12, 0, ["fall", "hand_middle", "two_people"]),
    ("경고 구역 + 인원 부족",   make_hand(middle=True), make_fall(people=1),        True,  12, 0,  ["hand_middle", "two_people"]),
    ("장치 이상이면 그것만",    make_hand(inner=True),  make_fall(fall=True),       False, 0,  0,  ["device_error"]),
    ("0명 기다리는 중 + 경고",  make_hand(middle=True), make_fall(people=0),        True,  3,  3,  ["hand_middle", "two_people"]),
    ("0명 5초 + 경고 (인원 부족은 따로 안 남김)", make_hand(middle=True), make_fall(people=0), True, 5, 5, ["no_people", "hand_middle"]),
    ("1명 15초 + 경고 (인원 부족은 따로 안 남김)", make_hand(middle=True), make_fall(people=1), True, 15, 0, ["one_person", "hand_middle"]),
    ("1명 15초 + 쓰러짐",       make_hand(),            make_fall(fall=True, people=1), True, 15, 0, ["fall", "one_person"]),
]


if __name__ == "__main__":
    passed = 0
    total = len(CASES) + len(RESTART_CASES) + len(ACTIVE_CASES) + len(CASES)
    for desc, hand, fall, all_ok, short_sec, empty_sec, want_level, want_reason in CASES:
        got = decide_level(hand, fall, all_ok, short_sec, empty_sec)
        if got == (want_level, want_reason):
            passed += 1
        else:
            print(f"실패: {desc}")
            print(f"  기대 {(want_level, want_reason)}, 결과 {got}")

    for desc, level, all_ok, esp_ok, sent_level, people, want in RESTART_CASES:
        got = restart_block(level, all_ok, esp_ok, sent_level, people)
        if got == want:
            passed += 1
        else:
            print(f"실패 (재가동): {desc}")
            print(f"  기대 {want}, 결과 {got}")

    for desc, hand, fall, all_ok, short_sec, empty_sec, want in ACTIVE_CASES:
        got = active_reasons(hand, fall, all_ok, short_sec, empty_sec)
        if got == want:
            passed += 1
        else:
            print(f"실패 (겹친 이유): {desc}")
            print(f"  기대 {want}, 결과 {got}")

    # 모든 판단 시험에서 active_reasons 의 첫 번째가 decide_level 의 이유와 같아야 한다
    for desc, hand, fall, all_ok, short_sec, empty_sec, _, want_reason in CASES:
        got = active_reasons(hand, fall, all_ok, short_sec, empty_sec)[0]
        if got == want_reason:
            passed += 1
        else:
            print(f"실패 (첫 이유 불일치): {desc}")
            print(f"  기대 {want_reason}, 결과 {got}")

    print(f"통과 {passed} / 전체 {total}")
