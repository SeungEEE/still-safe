# multi_tracker

화면에 잡힌 여러 사람에게 고유 ID를 부여해 개별적으로 추적하고, 각자 낙상 추론과 상태 판정을 수행한 뒤 가장 위험한 사람 1명의 상태를 최종 요약해서 반환하는 다중 인원 낙상 관리 모듈

## _compute_iou

두 박스의 iou반환

## _match_score

prev_box와 curr_box의 iou와 중점 거리를 통해 같은 사람인지 유사도 반환

## get_foot_point

발목 관절(15, 16)이 둘다 유효하면 발목 중앙 위치, 
하나만 유효하면 유효한 발목의 위치
아니면 박스 하단 중앙 반환

## is_in_work_zone

get_foot_point로 얻은 발목 중앙 위치를 0~1로 정규화 하고
roi안에 들어와 있는지 여부 반환

## PersonTrack

화면에 잡힌 사람 한명당 부여되는 데이터 클래스

## MultiPersonFallManager

다중 인원 낙상 판정, 가장 위험한 상태 1개 반환