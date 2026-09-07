"""
기밀성능 데이터베이스 & 리모델링 전후비교 분석 웹앱

- 신축/기존 실측 데이터: 직접 입력 + 엑셀 업로드로 계속 누적, 그래프로 분석
- 리모델링 전후비교 데이터: 건물별 리모델링 전/후 기밀성능을 기록하고 개선효과 분석

실행: python app.py  (기본 http://localhost:5000)
데이터 위치: 환경변수 DATA_DIR (기본값 ./data) 안의 app.db
  -> Render 배포 시 DATA_DIR=/var/data 로 설정하면 영구 디스크에 저장되어
     코드 재배포와 완전히 분리됩니다.
"""
import io
import os
import uuid
from datetime import datetime

from flask import Flask, render_template, request, redirect, url_for, jsonify, send_file, send_from_directory, flash
from werkzeug.utils import secure_filename

from models import (db, Measurement, RemodelingCase, derive_data_source,
                    DATA_SOURCE_LITERATURE, DATA_SOURCE_FIELD)
from migrate import run_auto_migrate
import importer
from pdf_parser import parse_result_pdf

DATA_DIR = os.environ.get("DATA_DIR", os.path.join(os.path.dirname(__file__), "data"))
os.makedirs(DATA_DIR, exist_ok=True)
DB_PATH = os.path.join(DATA_DIR, "app.db")

# 기밀테스트 결과지(PDF/이미지) 업로드 저장 위치 - DATA_DIR 아래(=Render 영구 디스크)에 저장되어
# 코드 배포와 완전히 분리됨. DB에는 이 폴더 기준 상대경로만 저장.
UPLOAD_ROOT = os.path.join(DATA_DIR, "uploads")
UPLOAD_SUBDIRS = {"measurements": "measurements", "remodeling": "remodeling"}
for _sub in UPLOAD_SUBDIRS.values():
    os.makedirs(os.path.join(UPLOAD_ROOT, _sub), exist_ok=True)

ALLOWED_RESULT_EXTENSIONS = {"pdf", "jpg", "jpeg", "png"}


def _allowed_result_file(filename):
    return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED_RESULT_EXTENSIONS


def _save_result_file(file_storage, subdir):
    """업로드된 결과지 파일을 저장하고, DB에 저장할 상대경로를 반환. 파일이 없으면 None."""
    if not file_storage or not file_storage.filename:
        return None
    if not _allowed_result_file(file_storage.filename):
        raise ValueError("결과지는 PDF 또는 이미지(JPG/PNG) 파일만 첨부할 수 있습니다.")
    safe_name = secure_filename(file_storage.filename)
    stored_name = f"{uuid.uuid4().hex}_{safe_name}"
    file_storage.save(os.path.join(UPLOAD_ROOT, subdir, stored_name))
    return f"{subdir}/{stored_name}"

# 준공연도 구간 (참고 사이트 기준) - 진단하기 기능에서 사용
YEAR_BUCKETS = [
    {"code": "pre1987", "label": "1987년 이전", "min": None, "max": 1987},
    {"code": "1988-2000", "label": "1988 ~ 2000", "min": 1988, "max": 2000},
    {"code": "2001-2010", "label": "2001 ~ 2010", "min": 2001, "max": 2010},
    {"code": "2011-2017", "label": "2011 ~ 2017", "min": 2011, "max": 2017},
    {"code": "2018-2030", "label": "2018 ~ 2030", "min": 2018, "max": 2030},
]


def _bucket_by_code(code):
    for b in YEAR_BUCKETS:
        if b["code"] == code:
            return b
    return None


def _apply_data_source(q, data_source):
    """data_source: '문헌' / '실측' / None·'all' (구분 없음)"""
    if data_source and data_source != "all":
        q = q.filter(Measurement.data_source == data_source)
    return q


def _rows_in_bucket(bucket, data_source=None):
    q = Measurement.query.filter(Measurement.ach50.isnot(None), Measurement.built_year.isnot(None))
    q = _apply_data_source(q, data_source)
    if bucket["min"] is not None:
        q = q.filter(Measurement.built_year >= bucket["min"])
    if bucket["max"] is not None:
        q = q.filter(Measurement.built_year <= bucket["max"])
    return q.all()


def _apply_year_filter(q, year_filter):
    """year_filter: 준공연도 구간 코드 또는 None/'all' (필터 없음)"""
    if not year_filter or year_filter == "all":
        return q
    bucket = _bucket_by_code(year_filter)
    if bucket is None:
        return q
    if bucket["min"] is not None:
        q = q.filter(Measurement.built_year >= bucket["min"])
    if bucket["max"] is not None:
        q = q.filter(Measurement.built_year <= bucket["max"])
    return q


SMALL_SAMPLE_N = 5          # 이 미만이면 통계로 쓰기엔 표본이 부족하다고 표시
DATA_SOURCE_OPTIONS = [DATA_SOURCE_LITERATURE, DATA_SOURCE_FIELD]


def _median(values):
    if not values:
        return None
    s = sorted(values)
    n = len(s)
    mid = n // 2
    return s[mid] if n % 2 else (s[mid - 1] + s[mid]) / 2


def _quantile(sorted_values, p):
    """선형보간 분위수 (numpy 없이)"""
    if not sorted_values:
        return None
    if len(sorted_values) == 1:
        return sorted_values[0]
    pos = (len(sorted_values) - 1) * p
    lo = int(pos)
    hi = min(lo + 1, len(sorted_values) - 1)
    frac = pos - lo
    return sorted_values[lo] * (1 - frac) + sorted_values[hi] * frac


def _box_stats(values):
    """박스플롯용 요약통계.

    위스커는 1.5×IQR 안쪽의 마지막 실제 값까지만 그린다. 최솟값·최댓값을 그대로
    쓰면 ACH50 81.8 같은 극단값 하나가 y축을 통째로 늘려서 상자가 납작해진다.
    범위를 벗어난 값은 outliers 로 따로 넘긴다.
    """
    s = sorted(v for v in values if v is not None)
    if not s:
        return None
    q1 = _quantile(s, 0.25)
    q3 = _quantile(s, 0.75)
    iqr = q3 - q1
    lo_fence, hi_fence = q1 - 1.5 * iqr, q3 + 1.5 * iqr
    inside = [v for v in s if lo_fence <= v <= hi_fence] or s
    outliers = [v for v in s if v < lo_fence or v > hi_fence]
    return {
        "n": len(s),
        "min": round(inside[0], 2),
        "q1": round(q1, 2),
        "median": round(_quantile(s, 0.5), 2),
        "q3": round(q3, 2),
        "max": round(inside[-1], 2),
        "mean": round(sum(s) / len(s), 2),
        "abs_min": round(s[0], 2),
        "abs_max": round(s[-1], 2),
        "outliers": [round(v, 2) for v in outliers[:200]],
        "outlier_count": len(outliers),
        "small": len(s) < SMALL_SAMPLE_N,
    }


# --------------------------------------------------- 신축 조회 필터 ----
# 목록·차트가 같은 필터를 공유하도록 한 곳에서 만들고 한 곳에서 적용한다.
def _read_filters(args):
    return {
        "structure": (args.get("structure") or "").strip(),
        "data_source": (args.get("data_source") or "").strip(),
        "bucket": (args.get("bucket") or "").strip(),          # 준공연도 구간 코드
        "built_from": args.get("built_from", type=int),
        "built_to": args.get("built_to", type=int),
        "year_from": args.get("year_from", type=int),          # 측정연도 ≥
        "ach_min": args.get("ach_min", type=float),
        "ach_max": args.get("ach_max", type=float),
        "q": (args.get("q") or "").strip(),                    # CODE·출처·주소 검색
    }


def _apply_filters(query, f):
    if f["structure"]:
        if f["structure"] == "__empty__":
            query = query.filter((Measurement.structure.is_(None)) | (Measurement.structure == ""))
        else:
            query = query.filter(Measurement.structure == f["structure"])
    if f["data_source"]:
        if f["data_source"] == "__empty__":
            query = query.filter(Measurement.data_source.is_(None))
        else:
            query = query.filter(Measurement.data_source == f["data_source"])
    if f["bucket"] and f["bucket"] != "all":
        b = _bucket_by_code(f["bucket"])
        if b:
            query = query.filter(Measurement.built_year.isnot(None))
            if b["min"] is not None:
                query = query.filter(Measurement.built_year >= b["min"])
            if b["max"] is not None:
                query = query.filter(Measurement.built_year <= b["max"])
    if f["built_from"] is not None:
        query = query.filter(Measurement.built_year >= f["built_from"])
    if f["built_to"] is not None:
        query = query.filter(Measurement.built_year <= f["built_to"])
    if f["year_from"] is not None:
        query = query.filter(Measurement.measured_year >= f["year_from"])
    if f["ach_min"] is not None:
        query = query.filter(Measurement.ach50 >= f["ach_min"])
    if f["ach_max"] is not None:
        query = query.filter(Measurement.ach50 <= f["ach_max"])
    if f["q"]:
        like = f"%{f['q']}%"
        query = query.filter((Measurement.code.ilike(like)) | (Measurement.source.ilike(like)))
    return query


def _filter_summary(f):
    """현재 걸린 조건을 사람이 읽는 문장으로 (화면 상단 표시용)"""
    parts = []
    if f["structure"]:
        parts.append("구조 미상" if f["structure"] == "__empty__" else f"구조 {f['structure']}")
    if f["data_source"]:
        parts.append("자료구분 미분류" if f["data_source"] == "__empty__" else f"{f['data_source']}값만")
    if f["bucket"] and f["bucket"] != "all":
        b = _bucket_by_code(f["bucket"])
        if b:
            parts.append(f"준공 {b['label']}")
    if f["built_from"] is not None or f["built_to"] is not None:
        parts.append(f"준공 {f['built_from'] or ''}~{f['built_to'] or ''}")
    if f["year_from"] is not None:
        parts.append(f"측정연도 {f['year_from']}년 이후")
    if f["ach_min"] is not None or f["ach_max"] is not None:
        parts.append(f"ACH50 {f['ach_min'] if f['ach_min'] is not None else ''}~{f['ach_max'] if f['ach_max'] is not None else ''}")
    if f["q"]:
        parts.append(f'"{f["q"]}" 검색')
    return " · ".join(parts)


def _grouped_categories(field_name, year_filter=None, top_n=6, other_label="기타", empty_label="미상",
                        data_source=None):
    """구조/용도 등 필드 값으로 그룹핑 - 상위 top_n개 + 나머지는 '기타'로 묶음"""
    q = Measurement.query.filter(Measurement.ach50.isnot(None))
    q = _apply_year_filter(q, year_filter)
    q = _apply_data_source(q, data_source)
    rows = q.all()

    groups = {}
    for r in rows:
        val = getattr(r, field_name)
        key = val.strip() if val else ""
        if not key:
            key = empty_label
        groups.setdefault(key, []).append(r.ach50)

    sorted_keys = sorted(groups.keys(), key=lambda k: -len(groups[k]))
    top_keys = sorted_keys[:top_n]
    rest_keys = sorted_keys[top_n:]

    result = [{"key": k, "label": k, "n": len(groups[k]), "values": groups[k]} for k in top_keys]
    if rest_keys:
        rest_values = []
        for k in rest_keys:
            rest_values.extend(groups[k])
        if rest_values:
            result.append({"key": "__other__", "label": other_label, "n": len(rest_values), "values": rest_values})
    return result


def _categories_for_mode(mode, year_filter=None, data_source=None):
    """진단하기 모드(전체/구조별/용도별)에 따른 카테고리 목록 반환"""
    if mode == "structure":
        return _grouped_categories("structure", year_filter=year_filter,
                                   empty_label="미상", data_source=data_source)
    if mode == "usage":
        return _grouped_categories("building_use", year_filter=year_filter,
                                   empty_label="미분류", data_source=data_source)
    # mode == "year" (기본값/전체)
    result = []
    for b in YEAR_BUCKETS:
        rows = _rows_in_bucket(b, data_source=data_source)
        values = [r.ach50 for r in rows]
        result.append({"key": b["code"], "label": b["label"], "n": len(values), "values": values})
    return result


app = Flask(__name__)
app.config["SQLALCHEMY_DATABASE_URI"] = f"sqlite:///{DB_PATH}"
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
app.config["MAX_CONTENT_LENGTH"] = 20 * 1024 * 1024  # 결과지 첨부 등 업로드 용량 상한 20MB
app.secret_key = os.environ.get("SECRET_KEY", "dev-secret-change-in-production")

db.init_app(app)
run_auto_migrate(app, db)


def _backfill_data_source():
    """자료구분이 비어 있는 기존 행을 CODE 접두로 채운다 (한 번만 실제로 동작, 이후엔 0건)."""
    with app.app_context():
        rows = Measurement.query.filter(
            Measurement.data_source.is_(None), Measurement.code.isnot(None)
        ).all()
        filled = 0
        for m in rows:
            ds = derive_data_source(m.code)
            if ds:
                m.data_source = ds
                filled += 1
        if filled:
            db.session.commit()
            print(f"[backfill] data_source 채움: {filled}건")


_backfill_data_source()


@app.errorhandler(413)
def _too_large(_e):
    flash("파일 용량이 너무 큽니다 (최대 20MB).", "error")
    return redirect(request.referrer or url_for("db_admin"))


# ---------------------------------------------------------------- 공통 ----
@app.route("/")
def index():
    return redirect(url_for("measurements_list"))


@app.route("/api/parse-result-file", methods=["POST"])
def api_parse_result_file():
    """결과지 PDF를 업로드 폼에서 선택하는 즉시 호출 - 인식 가능한 항목만 뽑아 반환.
    DB에 저장하지는 않고, 프론트에서 빈 칸만 채우는 용도. PDF가 아니거나 인식 실패해도 에러 없이 빈 값 반환."""
    file = request.files.get("file")
    if not file or not file.filename.lower().endswith(".pdf"):
        return jsonify({"fields": {}})
    try:
        fields = parse_result_pdf(file.stream)
    except Exception:  # noqa: BLE001
        fields = {}
    return jsonify({"fields": fields})


@app.route("/indoor")
def indoor_placeholder():
    return render_template("indoor.html")


@app.route("/db")
def db_admin():
    """DB 관리 허브 - 신축/리모델링 데이터 관리 페이지로 연결 (추후 접근 보안 예정)"""
    return render_template(
        "db_admin.html",
        m_count=Measurement.query.count(),
        r_count=RemodelingCase.query.count(),
    )


# ------------------------------------------------------- 신축 실측 DB ----
@app.route("/measurements")
def measurements_list():
    """공개 진단하기 페이지 (전체/구조별/용도별 진단)"""
    return render_template("measurements.html", year_buckets=YEAR_BUCKETS)


@app.route("/measurements/db")
def measurements_db():
    """신축 DB 관리 - 목록/입력/업로드/내보내기 (추후 접근 보안 예정)

    목록과 상단 4개 차트가 같은 필터를 공유한다. 필터 상태는 URL 쿼리로 남으므로
    "목구조 · 실측값만" 같은 조회 조건을 그대로 링크로 공유할 수 있다.
    """
    f = _read_filters(request.args)
    filtered = _apply_filters(Measurement.query, f)
    matched = filtered.count()
    rows = filtered.order_by(Measurement.id.desc()).limit(500).all()

    structures = sorted(s[0] for s in db.session.query(Measurement.structure).distinct() if s[0])
    return render_template(
        "measurements_db.html",
        rows=rows,
        structures=structures,
        data_sources=DATA_SOURCE_OPTIONS,
        year_buckets=YEAR_BUCKETS,
        filters=f,
        filter_summary=_filter_summary(f),
        matched=matched,
        total=Measurement.query.count(),
        small_sample_n=SMALL_SAMPLE_N,
    )


@app.route("/measurements/add", methods=["POST"])
def measurements_add():
    from models import to_float, to_int, to_str

    try:
        result_file = _save_result_file(request.files.get("result_file"), UPLOAD_SUBDIRS["measurements"])
    except ValueError as e:
        flash(str(e), "error")
        return redirect(url_for("measurements_db"))

    code = to_str(request.form.get("code"))
    m = Measurement(
        code=code,
        data_source=to_str(request.form.get("data_source")) or derive_data_source(code),
        source=to_str(request.form.get("source")),
        built_year=to_int(request.form.get("built_year")),
        measured_year=to_int(request.form.get("measured_year")),
        floor_area=to_float(request.form.get("floor_area")),
        floor_height=to_float(request.form.get("floor_height")),
        volume=to_float(request.form.get("volume")),
        av_ratio=to_float(request.form.get("av_ratio")),
        wwr=to_float(request.form.get("wwr")),
        ach50=to_float(request.form.get("ach50")),
        structure=to_str(request.form.get("structure")),
        window_type=to_str(request.form.get("window_type")),
        building_use=to_str(request.form.get("building_use")),
        test_date=to_str(request.form.get("test_date")),
        test_method=to_str(request.form.get("test_method")),
        test_standard=to_str(request.form.get("test_standard")),
        technician=to_str(request.form.get("technician")),
        note=to_str(request.form.get("note")),
        result_file=result_file,
    )
    db.session.add(m)
    db.session.commit()
    flash("측정 데이터가 추가되었습니다.", "success")
    return redirect(url_for("measurements_db"))


@app.route("/measurements/<int:mid>/result-file")
def measurements_result_file(mid):
    """DB 관리에서만 링크되는 결과지 파일 열람 (접근 보안은 추후 적용 예정)"""
    m = Measurement.query.get_or_404(mid)
    if not m.result_file:
        flash("첨부된 결과지가 없습니다.", "error")
        return redirect(url_for("measurements_db"))
    return send_from_directory(UPLOAD_ROOT, m.result_file)


@app.route("/measurements/<int:mid>/delete", methods=["POST"])
def measurements_delete(mid):
    m = Measurement.query.get_or_404(mid)
    if m.result_file:
        try:
            os.remove(os.path.join(UPLOAD_ROOT, m.result_file))
        except OSError:
            pass
    db.session.delete(m)
    db.session.commit()
    flash("삭제되었습니다.", "success")
    return redirect(url_for("measurements_db"))


@app.route("/measurements/upload", methods=["POST"])
def measurements_upload():
    file = request.files.get("file")
    if not file or file.filename == "":
        flash("엑셀 파일을 선택해 주세요.", "error")
        return redirect(url_for("measurements_db"))
    try:
        added, skipped, errors = importer.import_measurements(file)
        msg = f"{added}건 추가, {skipped}건 건너뜀"
        if errors:
            msg += f" (오류 {len(errors)}건)"
        flash(msg, "success" if not errors else "warning")
    except Exception as e:  # noqa: BLE001
        flash(f"업로드 실패: {e}", "error")
    return redirect(url_for("measurements_db"))


@app.route("/measurements/export.xlsx")
def measurements_export():
    import openpyxl

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["CODE", "자료구분", "실측주소/출처", "준공연도", "측정연도", "연면적", "층고", "부피",
               "A/V", "WWR", "기밀성능(ACH50)", "구조", "창종류", "용도",
               "시험일자", "시험방법", "시험기준", "측정자", "비고"])
    # 화면에 걸린 필터를 그대로 반영해서 내보낸다 (보고 있는 것 = 받는 것)
    q = _apply_filters(Measurement.query, _read_filters(request.args))
    for m in q.order_by(Measurement.id).all():
        ws.append([m.code, m.data_source, m.source, m.built_year, m.measured_year, m.floor_area,
                   m.floor_height, m.volume, m.av_ratio, m.wwr, m.ach50,
                   m.structure, m.window_type, m.building_use,
                   m.test_date, m.test_method, m.test_standard, m.technician, m.note])
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return send_file(buf, as_attachment=True, download_name="기밀성능_측정DB.xlsx",
                      mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


@app.route("/api/measurements/chart-data")
def api_measurements_chart_data():
    """목록과 동일한 필터를 받아 4개 차트 데이터를 만든다.

    준공연도 추이는 자료구분(문헌/실측)별로 계열을 나눈다. 두 계열을 합쳐 하나의
    평균으로 보여주면, 실제로는 자료 출처가 바뀐 것을 성능이 좋아진 것으로 잘못
    읽게 되기 때문이다.
    """
    f = _read_filters(request.args)
    rows = _apply_filters(Measurement.query, f).all()

    # 1) 구조별 ACH50 분포 (박스플롯) - 표본 수 많은 순 상위 10개
    by_structure = {}
    for m in rows:
        if m.ach50 is None:
            continue
        by_structure.setdefault(m.structure or "미상", []).append(m.ach50)
    structure_labels = sorted(by_structure, key=lambda k: -len(by_structure[k]))[:10]
    structure_stats = [_box_stats(by_structure[k]) for k in structure_labels]

    # 2) 준공연도 구간 × 자료구분 추이
    trend_labels = [b["label"] for b in YEAR_BUCKETS]
    trend_series = []
    for label, matcher in (
        (DATA_SOURCE_LITERATURE, lambda m: m.data_source == DATA_SOURCE_LITERATURE),
        (DATA_SOURCE_FIELD, lambda m: m.data_source == DATA_SOURCE_FIELD),
        ("전체", lambda m: True),
    ):
        medians, counts = [], []
        for b in YEAR_BUCKETS:
            vals = [
                m.ach50 for m in rows
                if m.ach50 is not None and m.built_year is not None and matcher(m)
                and (b["min"] is None or m.built_year >= b["min"])
                and (b["max"] is None or m.built_year <= b["max"])
            ]
            med = _median(vals)
            medians.append(round(med, 2) if med is not None else None)
            counts.append(len(vals))
        if any(counts):
            trend_series.append({"label": label, "medians": medians, "counts": counts})

    def scatter(xattr):
        return [
            {"x": getattr(m, xattr), "y": m.ach50, "src": m.data_source or "미분류"}
            for m in rows if getattr(m, xattr) is not None and m.ach50 is not None
        ]

    ach_values = [m.ach50 for m in rows if m.ach50 is not None]
    return jsonify({
        "matched": len(rows),
        "overall": _box_stats(ach_values),
        "structure_labels": structure_labels,
        "structure_stats": structure_stats,
        "trend_labels": trend_labels,
        "trend_series": trend_series,
        "wwr_ach": scatter("wwr"),
        "av_ach": scatter("av_ratio"),
        "small_sample_n": SMALL_SAMPLE_N,
    })


@app.route("/api/measurements/groups")
def api_measurements_groups():
    """진단하기 박스플롯 원자료 - mode(year/structure/usage)에 따라 카테고리 분류
    구조별/용도별 모드에서는 year_filter로 준공연도 구간을 먼저 좁힐 수 있음"""
    mode = request.args.get("mode", "year")
    year_filter = request.args.get("year_filter", "all")
    data_source = request.args.get("data_source", "all")
    categories = _categories_for_mode(mode, year_filter, data_source)
    # 데이터가 하나도 없는 모드는 화면에서 숨길 수 있도록 알려준다
    # (예: 용도 필드가 전부 비어 있으면 '용도별' 탭은 빈 화면만 나온다)
    def _has_values(column):
        return db.session.query(Measurement.id).filter(
            column.isnot(None), column != "", Measurement.ach50.isnot(None)
        ).first() is not None

    available = ["year"]
    if _has_values(Measurement.structure):
        available.append("structure")
    if _has_values(Measurement.building_use):
        available.append("usage")
    return jsonify({
        "mode": mode,
        "year_filter": year_filter,
        "data_source": data_source,
        "available_modes": available,
        "categories": [
            {"key": c["key"], "label": c["label"], "n": c["n"], "values": c["values"]}
            for c in categories
        ],
        "year_buckets": [{"code": b["code"], "label": b["label"]} for b in YEAR_BUCKETS],
    })


@app.route("/api/measurements/diagnose")
def api_measurements_diagnose():
    """선택한 카테고리 안에서 입력값의 위치(백분위/등급)를 계산"""
    mode = request.args.get("mode", "year")
    category_key = request.args.get("category", "")
    year_filter = request.args.get("year_filter", "all")
    data_source = request.args.get("data_source", "all")
    value = request.args.get("value", type=float)
    if not category_key or value is None:
        return jsonify({"error": "category와 value 파라미터가 필요합니다."}), 400

    categories = _categories_for_mode(mode, year_filter, data_source)
    cat = next((c for c in categories if c["key"] == category_key), None)
    if cat is None or not cat["values"]:
        return jsonify({"n": 0})

    values = sorted(cat["values"])
    n = len(values)
    better_count = sum(1 for v in values if v > value)  # 나보다 성능이 나쁜(ACH50 높은) 건물 수
    top_percent = round(better_count / n * 100)
    avg = round(sum(values) / n, 2)

    if top_percent >= 75:
        grade, grade_class = "매우 우수", "good"
    elif top_percent >= 50:
        grade, grade_class = "우수", "good"
    elif top_percent >= 25:
        grade, grade_class = "보통", "warn"
    else:
        grade, grade_class = "개선 필요", "warn"

    return jsonify({
        "n": n,
        "avg": avg,
        "median": round(_median(values), 2),
        "data_source": data_source,
        "value": value,
        "better_count": better_count,
        "top_percent": top_percent,
        "grade": grade,
        "grade_class": grade_class,
        "category_label": cat["label"],
    })


# --------------------------------------------------- 리모델링 전후비교 ----
@app.route("/remodeling")
def remodeling_list():
    """공개 리모델링 전후비교 분석 페이지 (그래프만)"""
    return render_template("remodeling.html")


@app.route("/remodeling/db")
def remodeling_db():
    """리모델링 DB 관리 - 목록/입력/업로드/내보내기 (추후 접근 보안 예정)"""
    rows = RemodelingCase.query.order_by(
        RemodelingCase.building_no, RemodelingCase.stage_order
    ).all()
    return render_template("remodeling_db.html", rows=[r.to_dict() | {"raw": r} for r in rows])


@app.route("/remodeling/add", methods=["POST"])
def remodeling_add():
    from models import to_float, to_int, to_str

    try:
        result_file = _save_result_file(request.files.get("result_file"), UPLOAD_SUBDIRS["remodeling"])
    except ValueError as e:
        flash(str(e), "error")
        return redirect(url_for("remodeling_db"))

    building_no = to_int(request.form.get("building_no"))
    if building_no is None:
        max_no = db.session.query(db.func.max(RemodelingCase.building_no)).scalar() or 0
        building_no = max_no + 1

    existing_stage = RemodelingCase.query.filter_by(building_no=building_no).count()

    case = RemodelingCase(
        building_no=building_no,
        stage_order=existing_stage,
        address=to_str(request.form.get("address")),
        floor_area=to_float(request.form.get("floor_area")),
        volume=to_float(request.form.get("volume")),
        envelope_area=to_float(request.form.get("envelope_area")),
        ach_before=to_float(request.form.get("ach_before")),
        ach_after=to_float(request.form.get("ach_after")),
        remodel_parts=to_str(request.form.get("remodel_parts")),
        remodel_date=to_str(request.form.get("remodel_date")),
        note=to_str(request.form.get("note")),
        test_date=to_str(request.form.get("test_date")),
        test_method=to_str(request.form.get("test_method")),
        test_standard=to_str(request.form.get("test_standard")),
        technician=to_str(request.form.get("technician")),
        result_file=result_file,
    )
    db.session.add(case)
    db.session.commit()
    flash("리모델링 사례가 추가되었습니다.", "success")
    return redirect(url_for("remodeling_db"))


@app.route("/remodeling/<int:cid>/result-file")
def remodeling_result_file(cid):
    """DB 관리에서만 링크되는 결과지 파일 열람 (접근 보안은 추후 적용 예정)"""
    c = RemodelingCase.query.get_or_404(cid)
    if not c.result_file:
        flash("첨부된 결과지가 없습니다.", "error")
        return redirect(url_for("remodeling_db"))
    return send_from_directory(UPLOAD_ROOT, c.result_file)


@app.route("/remodeling/<int:cid>/delete", methods=["POST"])
def remodeling_delete(cid):
    c = RemodelingCase.query.get_or_404(cid)
    if c.result_file:
        try:
            os.remove(os.path.join(UPLOAD_ROOT, c.result_file))
        except OSError:
            pass
    db.session.delete(c)
    db.session.commit()
    flash("삭제되었습니다.", "success")
    return redirect(url_for("remodeling_db"))


@app.route("/remodeling/upload", methods=["POST"])
def remodeling_upload():
    file = request.files.get("file")
    if not file or file.filename == "":
        flash("엑셀 파일을 선택해 주세요.", "error")
        return redirect(url_for("remodeling_db"))
    try:
        added, skipped, errors = importer.import_remodeling(file)
        msg = f"{added}건 추가, {skipped}건 건너뜀"
        if errors:
            msg += f" (오류 {len(errors)}건)"
        flash(msg, "success" if not errors else "warning")
    except Exception as e:  # noqa: BLE001
        flash(f"업로드 실패: {e}", "error")
    return redirect(url_for("remodeling_db"))


@app.route("/remodeling/export.xlsx")
def remodeling_export():
    import openpyxl

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["건물번호", "주소", "연면적[㎡]", "부피[㎥]", "외피면적[㎡]",
               "리모델링전 ACH", "리모델링후 ACH", "개선율(%)", "리모델링 부위", "리모델링 시기",
               "시험일자", "시험방법", "시험기준", "측정자", "비고"])
    for c in RemodelingCase.query.order_by(RemodelingCase.building_no, RemodelingCase.stage_order).all():
        ws.append([c.building_no, c.address, c.floor_area, c.volume, c.envelope_area,
                   c.ach_before, c.ach_after, c.improvement_rate(), c.remodel_parts, c.remodel_date,
                   c.test_date, c.test_method, c.test_standard, c.technician, c.note])
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return send_file(buf, as_attachment=True, download_name="리모델링_전후비교.xlsx",
                      mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


@app.route("/api/remodeling/chart-data")
def api_remodeling_chart_data():
    rows = RemodelingCase.query.filter(
        RemodelingCase.ach_before.isnot(None), RemodelingCase.ach_after.isnot(None)
    ).order_by(RemodelingCase.building_no, RemodelingCase.stage_order).all()

    labels = [f"#{r.building_no}" + (f"-{r.stage_order}" if r.stage_order else "") for r in rows]
    before = [r.ach_before for r in rows]
    after = [r.ach_after for r in rows]
    improvement = [r.improvement_rate() for r in rows]

    avg_before = round(sum(before) / len(before), 2) if before else None
    avg_after = round(sum(after) / len(after), 2) if after else None

    return jsonify({
        "labels": labels,
        "before": before,
        "after": after,
        "improvement": improvement,
        "avg_before": avg_before,
        "avg_after": avg_after,
    })


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    debug = os.environ.get("FLASK_DEBUG", "1") == "1"
    app.run(host="0.0.0.0", port=port, debug=debug)
