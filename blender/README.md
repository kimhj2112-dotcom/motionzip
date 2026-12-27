# Blender 애니메이션

## 캐릭터 걷기 사이클 — `walk_cycle.py`

**프롬프트 (다시 만들 때 그대로 쓰기)**

> blender-skills 스킬(animation)을 써서 Blender에서 캐릭터 걷는 애니메이션 키프레임 잡아 줘.
> Contact → Down → Pass → Up × 2, 32프레임 @ 30fps 루프, 액션 이름 AN_Hero_Walk_Basic,
> stepped 블로킹 후 Bezier, 팔은 다리와 반대로 흔들고 골반·가슴은 반대로 비틀기,
> 루트 모션(앞으로 걸어감), 체크무늬 바닥, 3/4 측면 카메라가 따라감, 1280×720 mp4.

- 결과 영상: `videos/캐릭터_걷기_사이클.mp4` (PC마다 따로 있다. git에는 안 올라감), MotionZip 라이브러리에 같은 프롬프트로 등록됨
- Blender 파일: `blender/walk_cycle.blend`. 열면 키프레임(Graph Editor / Dope Sheet)을 바로 고칠 수 있다
- 리그: root · pelvis · spine · chest · neck · head · thigh/shin/foot · upper_arm/forearm (.L/.R), 몸 파츠는 뼈에 붙임(rigid)
- 키 포즈 각도는 스크립트의 `POSES` 표에서 고친다 (앞다리 F / 뒷다리 B: 허벅지 · 정강이 · 발, 팔 흔들기, 비틀기)
- 골반 높이는 프레임마다 발이 땅에 닿게 자동 계산되고, 앞으로 가는 속도는 보폭을 재서 맞춘다 (디딤발이 미끄러지지 않게)

**다시 렌더하기** (Blender 위치는 PC마다 다르다. 윈도우 노트북은 `C:\Users\T470\Apps\blender-5.3.1-windows-x64\blender.exe`)

```
blender -b --factory-startup -P blender/walk_cycle.py -- --out videos/캐릭터_걷기_사이클.mp4 --blend blender/walk_cycle.blend
```

옵션: `--loops 4` (사이클 수), `--engine workbench` (빠른 미리보기), `--res 1920x1080`, `--still 1` (한 프레임만 PNG로).
T470 기준 EEVEE는 첫 프레임에 셰이더 준비로 몇 분이 걸린다.
