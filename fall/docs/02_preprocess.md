 # core.preprocess

카메라 프레임 전처리와 YOLO 포즈 결과 디코딩·관절 기반 38차원 낙상 피처 추출을 담당하는 모듈

## get_joint_center

좌우 대칭인 두 관절(i1, i2)의 신뢰도(conf)를 검사해 유효한 중심 좌표와 성공 여부를 반환

### Argument

xy: np.ndarray

- YOLO에서 뽑아낸 (17, 2)형태의 좌표

conf: np.ndarray

- YOLO에서 뽑아낸 관절 각각의 신뢰도 (17, )

i1: int | i2: int

- 중심 좌표를 구할 관절의 인덱스

thr: float = CONF_THRESH

- conf의 최소 기준점, thr보다 낮으면 포기

### 코드 진행

v1, v2는 i1과 i2의 신뢰도가 thr보다 높은지에 대한 boolena값

둘 다 True인 경우 (둘의 중점, True) 반환

하나만 True인 경우 (True인 관절 좌표, True) 반환

둘 다 False인 경우 (None, False) 반환

## extract_math_features

시계열 관절 좌표를 ARFDNet 입력용 (T, 38)텐서로 변환

### Argument

kpts_seq: np.ndarray

- 시계열 관절 좌표 (T, 17, 3)

prev_head_y=None

- 이전 머리의 y좌표

return_state: bool = False

- prev_head_y를 반환할지 여부

### 코드 진행

``` python
    T = len(kpts_seq)
    feats = np.zeros((T, 38), dtype=np.float32)
```

ARFDNet에 입력할 텐서인 feats(T, 38) 선언


``` python
    for t in range(T):
        kpts = kpts_seq[t]
        xy, conf = kpts[:, :2], kpts[:, 2]
```

시계열 길이만큼 반복
현재 시계열에서 xy와 conf 가져오기

``` python
        if np.sum(conf > CONF_THRESH) < 4:
            prev_head_y = None
            continue
```

만약 17개의 conf중 CONF_THRESH를 넘는게 3개 이하면 prev_head_y=None으로 하고 continue

- 이건 임의 튜닝값임. 더 올리면 노이즈나 가림 많은 프레임 더 걸러내고 더 낮추면 이상한 값이 들어갈 가능성 높아짐

``` python
        shoulder, ok_s = get_joint_center(xy, conf, 5, 6, CONF_THRESH)
        hip, ok_h      = get_joint_center(xy, conf, 11, 12, CONF_THRESH)
        ankle, ok_a    = get_joint_center(xy, conf, 15, 16, CONF_THRESH)

```

shoulder(어깨 중점), hip(골반 중점), ankle(발목 중점)구함

``` python
        if not (ok_s and ok_h):
            prev_head_y = None
            continue
```

어꺠와 골반 중점이 제대로 안구해졌으면 prev_head_y=None으로 하고 continue

``` python
        torso_vec = shoulder - hip
```

골반에서 어깨로의 방향 벡터

``` python
        torso_len = float(np.linalg.norm(torso_vec))
```

골반에서 어깨까지의 길이 = 상체 길이

``` python
        if torso_len < 1e-3:
            prev_head_y = None
            continue
```

만약 골반에서 어깨까지의 길이가 1e-3보다 작다면 prev_head_y=None으로 하고 continue

- 1e-3보다 낮아지면 나중에 분모로 이용할때 inf가 될 수 있음

- 픽셀 하나가 1을 차지하기 때문에 1e-3보다 작다는 것은 어깨와 골반이 거의 맞닿아 있다는 의미

``` python
        norm_xy = (xy - hip) / torso_len
        norm_xy[conf <= CONF_THRESH] = 0.0
        feats[t, :34] = np.clip(norm_xy, -5.0, 5.0).flatten()
```

모든 xy를 골반과 상체 길이를 기준으로 정규화

conf가 CONF_THRESH보다 작은 xy는 0.0으로 덮어쓰기

정규화된 xy를 -5 ~ 5범위로 제한

- torso_len이 낮은 값으로 나왔을 때 값이 커지는걸 방지하기 위해 범위 제한

``` python
        dx, dy = float(torso_vec[0]), float(torso_vec[1])
        torso_angle = float(np.arctan2(abs(dx), max(-dy, 1e-3)))
```



``` python

```

``` python

```

``` python

```

``` python

```