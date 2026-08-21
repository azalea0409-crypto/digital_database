# 실내 환경 진단 - 기밀성능 데이터베이스 웹앱

건물 기밀성능(ACH50) 실측·문헌 데이터를 계속 누적하고, 자가진단·그래프로 분석하는 웹앱입니다.
상단 메뉴는 "실내생활 온습도(준비중) · 기밀성능(신축) · 기밀성능(리모델링)" 3개 탭으로 구성됩니다.

- **기밀성능 (신축)**: CODE, 준공연도, 측정연도, 연면적, 부피, A/V, WWR, ACH50, 구조, 창종류 등을 직접 입력하거나 엑셀로 업로드해 계속 쌓습니다.
  - **진단하기**: 참고 사이트(indoorenvironment.netlify.app/airtight)의 UX를 반영한 자가진단 도구. 준공연도 구간 선택 + 기밀성능 값 입력 → 해당 구간 데이터의 박스플롯(준공연도별 ACH50 분포) 위에 내 값의 위치를 표시하고, 상위 몇 %인지·등급(매우우수/우수/보통/개선필요)을 계산해 보여줍니다.
  - 히스토그램·구조별 평균·준공연도/WWR/A·V 대비 ACH50 산점도도 함께 제공합니다.
- **기밀성능 (리모델링)**: 같은 건물의 리모델링 전/후 ACH를 기록하고, 건물별 전후 비교 막대그래프와 개선율(%)을 자동 계산합니다.
- **실내생활 온습도**: 추후 제작 예정 (현재는 안내 문구만 표시).

처음 대화에서 주신 두 엑셀 파일(`DB기밀성능 데이터베이스.240911.xlsx`, `리모델링_기밀성능개선_V3.xlsx`)의 실제 컬럼 구조를 그대로 반영해서 만들었습니다.

Chart.js와 boxplot 확장(`@sgratzl/chartjs-chart-boxplot`)은 `static/js/`에 직접 내려받아 포함했습니다 — 외부 CDN 없이 완전히 오프라인으로 동작합니다.

---

## 1. 로컬에서 실행해보기

```bash
cd airtightness-tracker
python3 -m venv .venv        # (선택) 가상환경
source .venv/bin/activate    # Windows는 .venv\Scripts\activate
pip install -r requirements.txt

python seed.py               # seed_excel/ 안의 기존 엑셀 데이터를 최초 1회 적재
python app.py                # http://localhost:5000 접속
```

첫 실행 시 `data/app.db`가 자동으로 만들어지고, `seed.py`를 실행하면 기존에 갖고 계시던
기밀성능 데이터베이스(1,002건)와 리모델링 전후비교(21건) 데이터가 그대로 들어갑니다.
이후에는 웹 화면에서 직접 입력하거나 엑셀을 업로드해서 계속 데이터를 쌓으면 됩니다.

> `seed_excel/` 폴더의 원본 엑셀은 `.gitignore`에 포함되어 있어 GitHub에는 올라가지
> 않습니다. 기밀 데이터이므로 저장소·배포 코드와는 완전히 분리됩니다.

---

## 2. GitHub Desktop → Render 배포 (선호하시는 방식)

1. **GitHub 저장소 1개 생성**: GitHub Desktop에서 이 `airtightness-tracker` 폴더를
   새 저장소로 추가(Add Local Repository) → 최초 Commit → Publish repository.
2. **Render 서비스 1개 생성**: [render.com](https://render.com) → New → Web Service →
   방금 만든 GitHub 저장소 선택. 이 프로젝트에는 `render.yaml`이 포함되어 있어
   Render가 빌드 명령/실행 명령/영구 디스크 설정을 자동으로 인식합니다(Blueprint).
   - 영구 디스크가 `/var/data`에 1GB로 자동 마운트되고, 환경변수 `DATA_DIR=/var/data`가
     설정되어 **데이터가 코드 배포와 완전히 분리**됩니다. 재배포해도 데이터는 유지됩니다.
3. **바탕화면 바로가기**: Render 서비스가 배포되면 주어지는 URL(예:
   `https://airtightness-tracker.onrender.com`)로 `.url` 바로가기 파일을 만들어
   바탕화면에 두시면 됩니다.
4. **이후 업데이트 방법**: 로컬 폴더 수정 → GitHub Desktop에서 Commit → Push →
   Render가 자동으로 재배포합니다. Render Shell에 들어가서 명령어를 칠 필요는
   없습니다 — 서버가 시작할 때 `migrate.py`가 스키마 변경(새 컬럼 추가 등)을
   자동으로 반영합니다.

배포 후 Render 대시보드에서 **처음 한 번만** 기존 데이터를 넣고 싶다면, 로컬에서
`seed.py`로 만든 `data/app.db` 파일을 Render Shell 또는 로컬 앱에서 내보내기
(엑셀로 내보내기 버튼) → 배포된 사이트의 엑셀 업로드 기능으로 올리는 방식을
추천합니다(Render 무료 플랜은 Shell 접근이 제한적일 수 있습니다).

---

## 3. 화면 구성

| 경로 | 설명 |
|---|---|
| `/` | 대시보드 — 전체 현황 요약, 핵심 그래프 |
| `/measurements` | 신축·실측 DB — 목록, 필터, 직접 입력, 엑셀 업로드, 엑셀 내보내기, 그래프 4종 |
| `/remodeling` | 리모델링 전후비교 — 목록, 직접 입력, 엑셀 업로드, 엑셀 내보내기, 그래프 2종 |

### 엑셀 업로드 형식
업로드하는 엑셀의 첫 줄(헤더)에 원래 쓰시던 컬럼명이 그대로 있으면 자동으로 인식합니다.
- 신축·실측 DB: `CODE, 실측주소, 준공연도, 측정연도, 연면적, 층고, 부피, A/V, WWR, 기밀성능(ACH50), 구조, 창종류`
- 리모델링: `건물번호, 주소, 연면적, 부피, 외피면적, 리모델링전 기밀성능(ACH), 리모델링후 기밀성능(ACH), 리모델링 부위, 비고`
  - 같은 건물을 여러 행(단계별 재측정)에 걸쳐 기록한 원본 양식도 그대로 인식합니다
    (건물번호/주소가 빈 칸이면 바로 위 행 값을 이어받음). `AVG`/`평균` 요약 행은
    자동으로 걸러집니다.

---

## 4. 기술 구성

- Flask + SQLAlchemy + SQLite (`models.py`, `app.py`)
- 자동 마이그레이션(`migrate.py`): 서버 시작 시 없는 테이블/컬럼을 자동 생성 —
  스키마가 바뀌어도 Shell 명령이 필요 없습니다.
- Chart.js로 그래프 렌더링 (`templates/*.html`)
- openpyxl로 엑셀 업로드/다운로드 처리 (`importer.py`)

## 5. 폴더 구조

```
airtightness-tracker/
  app.py              # 라우트, API
  models.py           # DB 테이블 정의
  migrate.py          # 자동 마이그레이션
  importer.py         # 엑셀 업로드 파싱
  seed.py             # 최초 1회 기존 엑셀 데이터 적재
  render.yaml          # Render 배포 설정(영구 디스크 포함)
  requirements.txt
  templates/
  static/
  seed_excel/         # 원본 엑셀 보관(코드 저장소에는 미포함)
  data/               # SQLite DB 저장 위치(코드 저장소에는 미포함)
```
