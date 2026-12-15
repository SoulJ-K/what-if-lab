<div align="center">

<sub><strong>oh, what if. 실험실</strong></sub>

# what-if-lab

"이거 이렇게 바꿔 보면 어떨까?"에서 시작한 작은 실험실입니다.<br />
일상의 아이디어를 직접 만들고, 동작과 사용성까지 검증해 모읍니다.

<p>
  <a href="https://ohwhatif.fun/"><img src="https://img.shields.io/badge/Portfolio-ohwhatif.fun-0284C7?style=flat-square&labelColor=1E293B" alt="Portfolio" /></a>
  <img src="https://img.shields.io/badge/Experiments-01%20active-10B981?style=flat-square&labelColor=1E293B" alt="Experiments" />
  <img src="https://img.shields.io/badge/Platform-macOS%20%C2%B7%20Python-475569?style=flat-square&labelColor=1E293B" alt="Platform" />
  <img src="https://img.shields.io/badge/Status-Ongoing-EA580C?style=flat-square&labelColor=1E293B" alt="Status" />
</p>

<p>
  <a href="#실험실-소개">실험실 소개</a> ·
  <a href="#실험-목록">실험 목록</a> ·
  <a href="#대표-실험">대표 실험</a> ·
  <a href="https://ohwhatif.fun/">포트폴리오 ↗</a>
</p>

</div>

---

## 실험실 소개

업무 시스템을 운영·개선할 때처럼 일상에서도 작은 불편과 호기심을 그냥 넘기지 않습니다. 거창한 서비스가 아니더라도 직접 만들어 써 보며 실행력을 쌓아 가는 공간입니다.

<table>
  <tr>
    <td width="33%" valign="top">
      <strong>01. 작은 질문</strong><br />
      일상과 업무 사이에서 떠오른 "만약에?"를 바로 꺼내 봅니다.
    </td>
    <td width="33%" valign="top">
      <strong>02. 빠른 구현</strong><br />
      생각에 머물지 않고, 실제로 손에 잡히는 동작 앱으로 만듭니다.
    </td>
    <td width="33%" valign="top">
      <strong>03. 실사용 검증</strong><br />
      작업 흐름을 방해하지 않고 쉽게 쓸 수 있는지 확인합니다.
    </td>
  </tr>
</table>

---

## 실험 목록

| No. | 실험 | 한 줄 소개 | 환경 | 상태 |
| :---: | :--- | :--- | :--- | :---: |
| `#01` | [`typing-physics-overlay`](./typing-physics-overlay) | 타자 칠 때마다 맥북 화면 아래에 바다와 눈이 쌓이는 투명 2D 물리 오버레이 | macOS · Python | 실행 가능 |
| `#02` | *Coming Soon* | 일상과 업무의 작은 호기심을 담은 다음 실험을 준비하고 있습니다. | — | 구상 중 |

---

## 대표 실험

### `#01` typing-physics-overlay — [상세 안내 보기 →](./typing-physics-overlay/README.md)

평소처럼 타자를 치면 화면 아래에 잔잔한 바다나 눈더미가 쌓이는 macOS 투명 오버레이입니다. 빈 영역은 뒤쪽 앱으로 클릭이 통과되어 작업을 방해하지 않습니다.

<table>
  <tr>
    <td width="50%" valign="top">
      <div align="center">
        <img src="./typing-physics-overlay/assets/sea_turtle.png" width="52" alt="아기 거북이" />
        <img src="./typing-physics-overlay/assets/sea_whale.png" width="52" alt="아기 고래" />
        <h4>🌊 바다 오버레이 (<code>ocean_app.py</code>)</h4>
        <img src="./typing-physics-overlay/assets/demo-ocean.gif" width="100%" alt="바다 오버레이 실행 화면" />
      </div>
      <ul>
        <li><kbd>타자</kbd> 빗방울이 떨어져 파도 치는 바다가 차오름</li>
        <li><kbd>Enter</kbd> 아기 거북이·고래가 퐁당 빠져 헤엄침</li>
        <li><kbd>마우스</kbd> 수면을 스치면 파도, 생물은 드래그·던지기</li>
        <li><kbd>10분 쉼</kbd> 입력이 없으면 썰물처럼 천천히 비워짐</li>
      </ul>
    </td>
    <td width="50%" valign="top">
      <div align="center">
        <img src="./typing-physics-overlay/assets/snowman_special.png" width="52" alt="미니 눈사람" />
        <img src="./typing-physics-overlay/assets/snowflake_1.png" width="52" alt="눈꽃" />
        <h4>❄️ 겨울 눈 오버레이 (<code>overlay_app.py</code>)</h4>
        <img src="./typing-physics-overlay/assets/demo-snow.gif" width="100%" alt="겨울 눈 오버레이 실행 화면" />
      </div>
      <ul>
        <li><kbd>타자</kbd> 함박눈과 눈꽃이 부드러운 눈더미로 쌓임</li>
        <li><kbd>Enter</kbd> 빨간 목도리 미니 눈사람이 눈더미에 안착</li>
        <li><kbd>마우스</kbd> 눈더미를 스치면 눈가루, 눈사람 던지기</li>
        <li><kbd>우클릭</kbd> 버튼 우클릭으로 눈보라처럼 깔끔히 비움</li>
      </ul>
    </td>
  </tr>
</table>

> [!NOTE]
> **작업 방해 없는 사용성 디테일 & 환경**
> - **작업 방해 방지**: 빈 영역 클릭 통과 + Dock 위 최대 높이 제한으로 문서 작업·코딩을 방해하지 않습니다.
> - **원클릭 실행**: 바다 오버레이는 파일 더블클릭만으로 라이브러리 설치와 `바다오버레이.app` 실행을 끝냅니다.
> - **쉬운 그래픽 교체**: `assets/` 폴더의 투명 PNG만 바꾸면 코드 수정 없이 캐릭터를 교체할 수 있습니다.
> - **환경 및 기술**: `macOS 전용` (Windows 미지원) · `Python 3` · `pymunk`(2D 물리 엔진) · `PyObjC`(macOS 투명 창·입력 제어)

<details>
  <summary><strong>바다 오버레이 원클릭 실행 방법 (가장 쉬움)</strong></summary>
  <br />

  1. 이 페이지 오른쪽 위 **`<> Code`** → **`Download ZIP`** 클릭 후 압축을 풉니다.
  2. `typing-physics-overlay` 폴더의 **`설치하고_실행하기.command`**를 더블클릭합니다. *(macOS 보안 경고 시 우클릭 → 열기)*
  3. 필요한 도구 설치와 **`바다오버레이.app`** 실행이 자동으로 완료됩니다. *(종료·비우기: 오른쪽 아래 거북이 버튼 우클릭)*
</details>

<details>
  <summary><strong>터미널 실행 및 최초 1회 권한 안내 (개발자용)</strong></summary>
  <br />

  ```bash
  git clone https://github.com/SoulJ-K/what-if-lab.git
  cd what-if-lab/typing-physics-overlay
  python3 -m venv .venv
  .venv/bin/pip install -r requirements.txt

  # 🌊 바다 오버레이
  .venv/bin/python ocean_app.py

  # ❄️ 겨울 눈 오버레이
  .venv/bin/python overlay_app.py
  ```

  - **최초 1회 타자 감지 권한**: 다른 앱에서 치는 타자까지 반응하게 하려면 macOS `시스템 설정 > 개인정보 보호 및 보안 > 손쉬운 사용`에서 **`바다오버레이`**와 **`Python`**을 허용한 뒤 앱을 다시 실행해 주세요.
</details>

---

<div align="center">
  <sub>
    더 많은 프로젝트와 업무 개선 기록은 <a href="https://ohwhatif.fun/"><strong>oh, what if. (ohwhatif.fun)</strong></a>에서 확인해 보세요. ·
    <a href="https://github.com/SoulJ-K">GitHub (@SoulJ-K)</a>
  </sub>
</div>
