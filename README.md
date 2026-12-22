# oh, what if. lab

[![Portfolio](https://img.shields.io/badge/Portfolio-ohwhatif.fun-0284C7?style=flat-square)](https://ohwhatif.fun/)

**“매일 마주치는 평범한 것들을 조금 다르게 만들어 보면 어떨까?”**

일상에서 발견한 작은 아이디어를 실제로 사용할 수 있는 프로그램으로 만드는 개인 실험실입니다. 아이디어를 구현하는 데서 멈추지 않고, 직접 써 보며 사용성과 안정성을 개선합니다.

## 실험 목록

| 실험 | 작은 질문 | 환경 | 상태 |
| --- | --- | --- | --- |
| [#01 바다 오버레이 · Typing Physics Overlay](./typing-physics-overlay) | 평소처럼 타자를 치는 화면 아래에 나만의 작은 바다가 생긴다면? | macOS · Python | 1차 개발 완료 · 개인 실사용 검증 중 |
| [#02 하루유리병 · Day in a Jar](./day-in-a-jar) | 지나온 하루의 기록을 작은 반딧불이 불빛으로 유리병에 간직한다면? | macOS · Python | 1차 개발 완료 · 개인 실사용 검증 중 |

## #01 바다 오버레이

키보드 입력에 반응해 바다 또는 눈이 쌓이는 투명 데스크톱 오버레이입니다. Enter를 누르면 바다 생물이나 눈사람이 등장하고, 작업 중에도 화면 아래에 작은 풍경이 펼쳐집니다.

<table>
  <tr>
    <td width="50%" valign="top">
      <strong>🌊 바다 테마</strong><br />
      <img src="./typing-physics-overlay/assets/demo-ocean.gif" width="100%" alt="바다 오버레이 초기 버전 실행 데모" /><br />
      <img src="./typing-physics-overlay/assets/sea_turtle.png" width="38" alt="거북이" />
      <img src="./typing-physics-overlay/assets/sea_dolphin.png" width="38" alt="돌고래" />
      <img src="./typing-physics-overlay/assets/sea_jellyfish.png" width="38" alt="해파리" />
      <img src="./typing-physics-overlay/assets/sea_seahorse.png" width="38" alt="해마" />
      <img src="./typing-physics-overlay/assets/sea_coral.png" width="38" alt="산호" />
      <img src="./typing-physics-overlay/assets/sea_starfish.png" width="38" alt="불가사리" />
      <p>타자에 반응하는 빗방울과 물결, 6종의 바다 생물과 종별 움직임</p>
    </td>
    <td width="50%" valign="top">
      <strong>❄️ 겨울 눈 테마</strong><br />
      <img src="./typing-physics-overlay/assets/demo-snow.gif" width="100%" alt="겨울 눈 오버레이 초기 버전 실행 데모" /><br />
      <img src="./typing-physics-overlay/assets/snowman_special.png" width="38" alt="눈사람" />
      <img src="./typing-physics-overlay/assets/snowflake_1.png" width="38" alt="눈꽃" />
      <p>타자에 반응해 쌓이는 눈과 미니 눈사람</p>
    </td>
  </tr>
</table>

*GIF는 초기 버전의 동작 예시입니다. 현재 구현에는 생물 추가, 테마 통합, 사용자 설정 및 성능 개선 등이 반영되어 있습니다.*

### 무엇을 고민하고 개선했나요?

- **작업을 방해하지 않는 화면** — 투명 영역 클릭 통과, 최대 수위 제한, 집중 모드와 일시정지 기능을 적용했습니다.
- **매번 똑같지 않은 풍경** — 해양 생물 6종과 각 생물의 움직임을 설계하고, 사용자가 등장하는 생물 수를 조절하도록 개선했습니다.
- **오래 켜 두어도 부담이 적은 구조** — 활동 상태별 렌더링 주기 조절, 변경 영역만 다시 그리기, 잠자기·화면 잠금 대응을 구현했습니다.
- **설치부터 실제 사용까지** — 재시작 없는 테마 전환, 설정 저장, 원클릭 설치 스크립트를 추가했습니다.

[**프로젝트 상세 · 개선 과정 · 실행 방법 →**](./typing-physics-overlay/README.md)

> 현재 기능 개발 범위는 확정했습니다. 개인 Mac에서 장시간 사용하며 불편이나 오류를 기록하고, 필요할 때 유지보수하는 단계입니다. 성능 최적화는 구현했지만 장시간 사용에 따른 CPU·메모리·배터리 개선 수치는 아직 확정하지 않았습니다.

---

## #02 하루유리병 · Day in a Jar

일정이나 할 일 관리 앱이 아니라, 하루의 짧은 기록을 반딧불이 불빛으로 담아 바탕화면 유리병에 간직하는 디지털 오브제입니다. 외부 서버나 유료 API 없이 기기 내부에만 안전하게 저장됩니다.

### 무엇을 고민하고 개선했나요?

- **바탕화면 파일·폴더처럼 자연스러운 배치** — 평상시엔 숫자·버튼 없이 `50pt` 데스크탑 아이콘 크기로 앱 창 뒤에 머무르고, 한 번 클릭하면 `220pt` 감상 크기로 확대됩니다(바깥 클릭·`Esc`·앱 전환 시 자동 복귀).
- **코르크 감상 연출과 메뉴바 기록 분리** — 코르크를 클릭하면 병 안의 모든 반딧불이가 서로 다른 시점·경로로 나왔다가 지정석 없이 자유 유영으로 병 안에 돌아오며, 새 메모 작성과 과거 날짜 소급 기록은 상단 메뉴바·우클릭에서 간편하게 열 수 있습니다.
- **레이어 분리와 에셋 교체 구조** — 유리병(마끈 포함)·코르크·이끼·반딧불이(`core`/`halo`) 5겹 PNG 레이어와 `manifest.json`으로 구성해 디자인 에셋을 쉽게 교체할 수 있습니다.
- **배터리·안정성 배려** — 작은 아이콘 대기 시 `12fps`, 확대·연출 시 `24fps`, 가림·숨김·잠자기 시 `0fps`로 동작하며, 로그인 시 자동 실행 토글과 실제 데이터와 분리된 테스트 모드(`2/10/50/108마리·여러 병`)를 제공합니다.

[**프로젝트 상세 · 실행 방법 →**](./day-in-a-jar/README.md) · [**디자인 에셋 교체 가이드 →**](./day-in-a-jar/ASSETS_GUIDE.md)

---

[ohwhatif.fun](https://ohwhatif.fun/) · [GitHub @SoulJ-K](https://github.com/SoulJ-K)
