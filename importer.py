"""
엑셀 업로드 -> DB 저장 로직

두 종류의 엑셀 구조를 인식합니다.
1) 신축/기존 실측 기밀성능 데이터베이스
   컬럼(순서 무관, 이름으로 매칭): CODE, 실측주소(출처/주소), 준공연도, 측정연도,
   연면적, 층고, 부피, A/V, WWR, 기밀성능(ACH50), 구조, 창종류, 용도,
   시험일자, 시험방법, 시험기준, 측정자, 비고

2) 리모델링 전후 비교 데이터
   컬럼: 건물번호, 주소, 연면적, 부피, 외피면적,
   리모델링전 기밀성능(ACH), 리모델링후 기밀성능(ACH), 리모델링 부위, 비고
   - 같은 건물을 여러 행(다단계 측정)에 걸쳐 기록한 경우, 건물번호/주소 등이
     빈칸이면 바로 위 행의 값을 이어받습니다(병합 셀 형태의 원본 양식 대응).
   - 'AVG' / '평균' 같은 요약 행은 데이터로 취급하지 않고 건너뜁니다.
"""
import re
import openpyxl

from models import Measurement, RemodelingCase, to_float, to_int, to_str, derive_data_source


def _normalize(text):
    if text is None:
        return ""
    return re.sub(r"[\s\[\]\(\)㎡㎥%]", "", str(text)).lower()


def _find_col(header_map, *keywords):
    """정규화된 헤더 목록에서 keyword를 포함하는 첫 컬럼 인덱스를 찾는다."""
    for norm, idx in header_map.items():
        for kw in keywords:
            if kw in norm:
                return idx
    return None


def _read_header_map(ws):
    header_map = {}
    for c in range(1, ws.max_column + 1):
        val = ws.cell(row=1, column=c).value
        header_map[_normalize(val)] = c
    return header_map


def import_measurements(file_stream):
    """신축/기존 실측 DB 엑셀 업로드. return (added_count, skipped_count, errors)"""
    wb = openpyxl.load_workbook(file_stream, data_only=True)
    ws = wb[wb.sheetnames[0]]
    header_map = _read_header_map(ws)

    col_code = _find_col(header_map, "code", "코드")
    col_source = _find_col(header_map, "실측주소", "출처", "주소")
    col_built = _find_col(header_map, "준공연도", "준공")
    col_measured = _find_col(header_map, "측정연도")
    col_area = _find_col(header_map, "연면적")
    col_height = _find_col(header_map, "층고")
    col_volume = _find_col(header_map, "부피")
    col_av = _find_col(header_map, "a/v")
    col_wwr = _find_col(header_map, "wwr")
    col_ach = _find_col(header_map, "ach50", "기밀성능")
    col_structure = _find_col(header_map, "구조")
    col_window = _find_col(header_map, "창종류", "창")
    col_use = _find_col(header_map, "용도")
    col_test_date = _find_col(header_map, "시험일자", "측정일자")
    col_test_method = _find_col(header_map, "시험방법")
    col_test_standard = _find_col(header_map, "시험기준")
    col_technician = _find_col(header_map, "측정자", "시험기관")
    col_note = _find_col(header_map, "비고")
    col_data_source = _find_col(header_map, "자료구분")

    added, skipped, errors = 0, 0, []

    # 같은 파일을 두 번 올려도 중복이 쌓이지 않도록, 이미 있는 기록의 키를 미리 모아둔다.
    # 키: (CODE, 실측주소, 준공연도, ACH50) — 하나라도 다르면 새 기록(재측정)으로 본다.
    seen = {
        (m.code, m.source, m.built_year, m.ach50)
        for m in Measurement.query.with_entities(
            Measurement.code, Measurement.source, Measurement.built_year, Measurement.ach50
        )
    }

    for r in range(2, ws.max_row + 1):
        row_vals = [ws.cell(row=r, column=c).value for c in range(1, ws.max_column + 1)]
        if all(v is None or str(v).strip() == "" for v in row_vals):
            continue

        def get(col):
            return ws.cell(row=r, column=col).value if col else None

        ach50 = to_float(get(col_ach))
        code = to_str(get(col_code))
        if ach50 is None and code is None:
            skipped += 1
            continue

        key = (code, to_str(get(col_source)), to_int(get(col_built)), ach50)
        if key in seen:
            skipped += 1
            continue
        seen.add(key)

        try:
            m = Measurement(
                code=code,
                data_source=to_str(get(col_data_source)) or derive_data_source(code),
                source=to_str(get(col_source)),
                built_year=to_int(get(col_built)),
                measured_year=to_int(get(col_measured)),
                floor_area=to_float(get(col_area)),
                floor_height=to_float(get(col_height)),
                volume=to_float(get(col_volume)),
                av_ratio=to_float(get(col_av)),
                wwr=to_float(get(col_wwr)),
                ach50=ach50,
                structure=to_str(get(col_structure)),
                window_type=to_str(get(col_window)),
                building_use=to_str(get(col_use)),
                test_date=to_str(get(col_test_date)),
                test_method=to_str(get(col_test_method)),
                test_standard=to_str(get(col_test_standard)),
                technician=to_str(get(col_technician)),
                note=to_str(get(col_note)),
            )
            from models import db
            db.session.add(m)
            added += 1
        except Exception as e:  # noqa: BLE001
            errors.append(f"{r}행: {e}")

    from models import db
    db.session.commit()
    return added, skipped, errors


def import_remodeling(file_stream):
    """리모델링 전후 비교 엑셀 업로드. return (added_count, skipped_count, errors)"""
    wb = openpyxl.load_workbook(file_stream, data_only=True)
    ws = wb[wb.sheetnames[0]]
    header_map = _read_header_map(ws)

    col_no = _find_col(header_map, "건물번호")
    col_addr = _find_col(header_map, "주소")
    col_area = _find_col(header_map, "연면적")
    col_volume = _find_col(header_map, "부피")
    col_envelope = _find_col(header_map, "외피면적", "외피")
    col_before = _find_col(header_map, "전기밀성능", "리모델링전", "전ach", "before")
    col_after = _find_col(header_map, "후기밀성능", "리모델링후", "후ach", "after")
    col_parts = _find_col(header_map, "리모델링부위", "부위")
    col_note = _find_col(header_map, "비고")
    col_remodel_date = _find_col(header_map, "리모델링시기", "시공시기")
    col_test_date = _find_col(header_map, "시험일자", "측정일자")
    col_test_method = _find_col(header_map, "시험방법")
    col_test_standard = _find_col(header_map, "시험기준")
    col_technician = _find_col(header_map, "측정자", "시험기관")

    added, skipped, errors = 0, 0, []

    # 중복 업로드 방지 — 키: (건물번호, 측정순서, 전ACH, 후ACH)
    seen = {
        (c.building_no, c.stage_order, c.ach_before, c.ach_after)
        for c in RemodelingCase.query.with_entities(
            RemodelingCase.building_no, RemodelingCase.stage_order,
            RemodelingCase.ach_before, RemodelingCase.ach_after,
        )
    }

    last_building_no = None
    last_addr = None
    last_area = None
    last_volume = None
    last_envelope = None
    stage_order = 0

    for r in range(2, ws.max_row + 1):
        row_vals = [ws.cell(row=r, column=c).value for c in range(1, ws.max_column + 1)]
        if all(v is None or str(v).strip() == "" for v in row_vals):
            continue

        # 'AVG' / '평균' 요약 행은 건너뜀
        if any(str(v).strip().upper() in ("AVG", "AVERAGE", "평균") for v in row_vals if v is not None):
            continue

        def get(col):
            return ws.cell(row=r, column=col).value if col else None

        building_no = to_int(get(col_no))
        addr = to_str(get(col_addr))
        area = to_float(get(col_area))
        volume = to_float(get(col_volume))
        envelope = to_float(get(col_envelope))
        before = to_float(get(col_before))
        after = to_float(get(col_after))
        parts = to_str(get(col_parts))
        note = to_str(get(col_note))
        remodel_date = to_str(get(col_remodel_date))
        test_date = to_str(get(col_test_date))
        test_method = to_str(get(col_test_method))
        test_standard = to_str(get(col_test_standard))
        technician = to_str(get(col_technician))

        if building_no is not None:
            # 새 건물 시작
            last_building_no = building_no
            last_addr = addr if addr is not None else last_addr
            last_area = area if area is not None else last_area
            last_volume = volume if volume is not None else last_volume
            last_envelope = envelope if envelope is not None else last_envelope
            stage_order = 0
        else:
            # 이어지는 측정 단계(같은 건물의 후속 행)
            if last_building_no is None:
                skipped += 1
                continue
            stage_order += 1
            addr = addr if addr is not None else last_addr
            area = area if area is not None else last_area
            volume = volume if volume is not None else last_volume
            envelope = envelope if envelope is not None else last_envelope

        if before is None and after is None:
            skipped += 1
            continue

        key = (last_building_no, stage_order, before, after)
        if key in seen:
            skipped += 1
            continue
        seen.add(key)

        try:
            case = RemodelingCase(
                building_no=last_building_no,
                stage_order=stage_order,
                address=addr,
                floor_area=area,
                volume=volume,
                envelope_area=envelope,
                ach_before=before,
                ach_after=after,
                remodel_parts=parts,
                remodel_date=remodel_date,
                note=note,
                test_date=test_date,
                test_method=test_method,
                test_standard=test_standard,
                technician=technician,
            )
            from models import db
            db.session.add(case)
            added += 1
        except Exception as e:  # noqa: BLE001
            errors.append(f"{r}행: {e}")

    from models import db
    db.session.commit()
    return added, skipped, errors
