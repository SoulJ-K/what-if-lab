# 하루유리병 (Day in a Jar) 에셋 교체 가이드 (v0.3)

하루유리병은 유리병과 반딧불이 그래픽을 레이어로 나누어 합성합니다. `assets/jar-skins/default/` 폴더의 5개 투명 PNG 파일만 교체하면 **코드 수정 없이** 바로 스킨을 바꿀 수 있습니다.

---

## 1. v0.3 레이어 구성 (뒤 → 앞 렌더링 순서)

| 순서 | 레이어 | 파일명 | 설명 |
| :---: | :--- | :--- | :--- |
| 1 | 바닥 접촉 그림자 | *(자동 렌더링)* | 병 바닥 아래 은은한 그림자 |
| 2 | 유리병 뒷면 / 스모크 틴트 | *(옵션 `jar_back.png`)* | v0.3은 투명 유리(`clear`)에서 비워 두고, `smoked` 톤일 때만 미세 틴트 적용 |
| 3 | 바닥 이끼 | `moss.png` | 자연스러운 질감의 바닥 이끼·나무껍질·조약돌 |
| 4 | 병 안 반딧불이 (헤일로 + 코어) | `firefly_halo.png`, `firefly_core.png` | 병 안쪽을 유영하는 반딧불이 빛 번짐 + 중심 코어 |
| 5 | 코르크 마개 | `cork.png` | `jar_front.png` **뒤에** 그려져 유리 입구 테두리가 코르크를 자연스럽게 감쌈 |
| 6 | 유리병 앞면 + 마끈 | `jar_front.png` | 반딧불이와 코르크 **앞에** 겹쳐지는 유리 반사광·테두리·마끈 리본 |
| 7 | 방출된 반딧불이 | `firefly_halo.png`, `firefly_core.png` | 코르크를 열어 병 밖으로 나온 반딧불이는 `jar_front.png` **앞에** 그려짐 |

---

## 2. PNG 교체 규칙 (가장 중요!)

1. **폴더 위치**: `day-in-a-jar/assets/jar-skins/default/`
2. **유리병 3종 동일 캔버스**: `jar_front.png`, `cork.png`, `moss.png`는 **모두 같은 픽셀 크기(`900 × 1500px`, RGBA)**의 투명 배경 PNG로 맞춥니다.
   - 각 부위를 잘라내지 말고 `900 × 1500px` 캔버스 안에서 원래 위치 그대로 투명 여백을 포함해 저장하면 좌표 어긋남 없이 정확히 겹쳐집니다.
   - 코르크가 클릭 시 위로 들려 올라갈 수 있도록 캔버스 상단에 여유 여백(약 10%)을 확보합니다.
3. **반딧불이 스프라이트 2종**:
   - `firefly_core.png` (`64 × 64px` RGBA): 중심 발광 코어
   - `firefly_halo.png` (`128 × 128px` RGBA): 부드러운 원형 빛 번짐(외곽 알파 `0`)
4. **부분 교체 가능**: 파일이 없는 레이어는 자동으로 기본 프로시저럴 렌더링으로 자연스럽게 대체됩니다.

---

## 3. `manifest.json` 좌표 조정 (필요 시)

새로 만든 병의 모양이 v0.3 기본 병과 다르다면 `assets/jar-skins/default/manifest.json`의 정규화 좌표(`0.0 ~ 1.0`, 좌상단 원점 기준)만 조정하면 됩니다.

- `canvasSize`: PNG 원본 캔버스 크기 (`{"width": 900, "height": 1500}`)
- `defaultDisplayWidth`: 바탕화면 기본 표시 너비(pt, 기본 `50` → `50 × 83.3pt`, 클릭 확대 시 `4.4x` ≈ `220 × 367pt`)
- `layers`: 각 레이어 PNG 파일명 (`jarFront`, `cork`, `moss`, `fireflyCore`, `fireflyHalo`)
- `anchors.corkHitRect`: 코르크 클릭 영역 (`{"x", "y", "w", "h"}`)
- `anchors.corkLiftOffset`: 코르크가 열릴 때 이동량·기울기 (`{"dx": 0.0, "dy": -0.084, "rotateDeg": -5.5}`)
- `anchors.mouthEntryPoint`: 방출·귀환 및 메모 빛 응축이 통과하는 병 입구 좌표 (`{"x", "y"}`)
- `anchors.statusAnchor`: 병 본체 클릭 시 상태 알약이 뜨는 기준 좌표 (`{"x", "y"}`)
- `interiorBounds.normalizedPoints`: 반딧불이가 유영하는 병 내부 다각형 꼭짓점 목록 (하단은 이끼 곡선을 따라감)
- `interiorBounds.mossTopY`: 반딧불이가 이끼 아래로 내려가지 않도록 하는 하한 높이 (`0.845`)
- `jarBodyBounds.normalizedPoints`: 유리병 본체 클릭·드래그 인식 다각형 꼭짓점 목록
