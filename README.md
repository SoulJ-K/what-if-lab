# oh, what if. lab

[![Portfolio](https://img.shields.io/badge/Portfolio-ohwhatif.fun-0284C7?style=flat-square)](https://ohwhatif.fun/)

**“매일 마주치는 평범한 것들을 조금 다르게 만들어 보면 어떨까?”**

일상에서 발견한 작은 아이디어를 실제로 사용할 수 있는 프로그램으로 만드는 개인 실험실입니다. 아이디어를 구현하는 데서 멈추지 않고, 직접 써 보며 사용성과 안정성을 개선합니다.

## 실험 목록

| 실험 | 작은 질문 | 환경 | 상태 |
| --- | --- | --- | --- |
| [#01 바다 오버레이 · Typing Physics Overlay](./typing-physics-overlay) | 평소처럼 타자를 치는 화면 아래에 나만의 작은 바다가 생긴다면? | macOS · Python | 1차 개발 완료 · 개인 실사용 검증 중 |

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

[ohwhatif.fun](https://ohwhatif.fun/) · [GitHub @SoulJ-K](https://github.com/SoulJ-K)
