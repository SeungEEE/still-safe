TWO_PERSON_SEC = 3

def decide_level(hand, fall, all_ok, short_sec):
    """hand, fall: 마지막으로 받은 메시지 (딕셔너리)
    all_ok: 장치 두 개가 모두 정상이면 True
    돌려주는 값: (단계, 이유)"""

    # 3 위험
    if not all_ok:
        return 3, "device_error"

    if hand["signal"]["inner"]:
        return 3, "hand_inner"

    if fall["signal"]["fall"]:
        return 3, "fall"

    # 2 경고
    if hand["signal"]["middle"]:
        return 2, "hand_middle"

    # 1 주의
    if short_sec >= TWO_PERSON_SEC:
        return 1, "two_people"

    # 0 안전
    return 0, "safe"


def restart_block(level, all_ok, esp_ok, sent_level):
    """재가동 요청을 받았을 때 막아야 하면 이유를, 해도 되면 None 을 돌려준다.
    level: 지금 중앙이 정한 단계 (유지 규칙까지 적용한 값)
    sent_level: ESP32 에 마지막으로 보낸 단계 (ESP32 가 아는 단계)"""
    if not esp_ok:
        return "esp32_no_response"
    if not all_ok:
        return "device_error"
    if level != 0:
        return f"level_{level}"        # 주의·경고·위험이면 시작하지 않음 (0단계에서만)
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


# (설명, hand, fall, all_ok, short_sec, 기대 단계, 기대 이유)
CASES = [
    # 기본: 하나씩만 걸릴 때
    ("안전",                    make_hand(),            make_fall(),                True,  0,   0, "safe"),
    ("경고 구역",               make_hand(middle=True), make_fall(),                True,  0,   2, "hand_middle"),
    ("위험 구역",               make_hand(inner=True),  make_fall(),                True,  0,   3, "hand_inner"),
    ("쓰러짐",                  make_hand(),            make_fall(fall=True),       True,  0,   3, "fall"),
    ("인원 부족 5초",           make_hand(),            make_fall(people=1),        True,  5,   1, "two_people"),
    ("장치 이상",               make_hand(),            make_fall(),                False, 0,   3, "device_error"),

    # 우선순위: 둘 이상 동시에 걸릴 때 (높은 단계, 같은 단계면 위에서 먼저 검사한 것)
    ("장치 이상 + 위험 구역",   make_hand(inner=True),  make_fall(),                False, 0,   3, "device_error"),
    ("위험 구역 + 쓰러짐",      make_hand(inner=True),  make_fall(fall=True),       True,  0,   3, "hand_inner"),
    ("위험 + 경고 신호 동시",   make_hand(inner=True, middle=True), make_fall(),    True,  0,   3, "hand_inner"),
    ("쓰러짐 + 경고 구역",      make_hand(middle=True), make_fall(fall=True),       True,  0,   3, "fall"),
    ("쓰러짐 + 사람 1명",       make_hand(),            make_fall(fall=True, people=1), True, 5, 3, "fall"),
    ("경고 구역 + 인원 부족",   make_hand(middle=True), make_fall(people=1),        True,  5,   2, "hand_middle"),

    # 경계값: TWO_PERSON_SEC = 3
    ("인원 부족 2.9초",         make_hand(),            make_fall(people=1),        True,  2.9, 0, "safe"),
    ("인원 부족 정확히 3초",    make_hand(),            make_fall(people=1),        True,  3,   1, "two_people"),
    ("인원 부족 1초",           make_hand(),            make_fall(people=1),        True,  1,   0, "safe"),

    # zone과 signal이 다를 때: 판단은 확정값(signal)으로만 한다
    ("위험 구역 첫 프레임 (확정 전)", make_hand(zone="inner"), make_fall(),         True,  0,   0, "safe"),
    ("zone만 middle, signal 아직", make_hand(zone="middle"), make_fall(),           True,  0,   0, "safe"),
    ("손 보임, 박스 밖",        make_hand(zone="visible"), make_fall(),             True,  0,   0, "safe"),
]


# 재가동: (설명, level, all_ok, esp_ok, sent_level, 기대 결과)
RESTART_CASES = [
    ("모두 정상, 0단계",        0, True,  True,  0,    None),
    ("주의 (인원 부족)",        1, True,  True,  1,    "level_1"),
    ("경고 구역",               2, True,  True,  2,    "level_2"),
    ("위험",                    3, True,  True,  3,    "level_3"),
    ("장치 이상",               3, False, True,  3,    "device_error"),
    ("ESP32 응답 없음",         0, True,  False, 0,    "esp32_no_response"),
    ("ESP32 응답 모름 (시작 직후)", 0, True, None, 0,  "esp32_no_response"),
    ("ESP32 가 아직 0단계 모름", 0, True,  True,  None, "esp32_not_level_0"),
    ("방금 3 -> 0, 아직 못 보냄", 0, True, True,  3,    "esp32_not_level_0"),
]


if __name__ == "__main__":
    passed = 0
    for desc, hand, fall, all_ok, short_sec, want_level, want_reason in CASES:
        got = decide_level(hand, fall, all_ok, short_sec)
        if got == (want_level, want_reason):
            passed += 1
        else:
            print(f"실패: {desc}")
            print(f"  기대 {(want_level, want_reason)}, 결과 {got}")

    for desc, level, all_ok, esp_ok, sent_level, want in RESTART_CASES:
        got = restart_block(level, all_ok, esp_ok, sent_level)
        if got == want:
            passed += 1
        else:
            print(f"실패 (재가동): {desc}")
            print(f"  기대 {want}, 결과 {got}")

    print(f"통과 {passed} / 전체 {len(CASES) + len(RESTART_CASES)}")
