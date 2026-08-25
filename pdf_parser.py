"""
기밀테스트 결과지(PDF) 자동 인식 유틸리티

시험기관마다 양식(라벨 문구, 단위 표기)이 조금씩 다르지만 (사)한국패시브건축협회(PHIKO),
BlowerDoor GmbH 등 실제 결과지를 비교해보면 다음 항목은 문구가 동일하거나 핵심 키워드로
느슨하게 매칭하면 공통으로 뽑아낼 수 있다:

  - Date of Test / Technician / Building Address / Test Standard / Type of Test Method (문구 동일)
  - Volume / Floor Area / Envelope Area(또는 Surface Area) (문구는 다르지만 핵심 키워드는 동일)
  - n50 (Air Change Rate) - 여러 값(감압/가압/평균)이 있으면 맨 마지막 값(평균)을 사용

반대로 Leakage Areas(ELA 등)처럼 기관마다 단위·산출방식이 완전히 다른 항목은 구조화된 DB
필드로 자동 추출하지 않는다 - 억지로 맞추면 오히려 오류만 커진다.

찾지 못한 항목은 결과 dict에 아예 키를 넣지 않는다 (프론트에서 "값이 있으면만 채우기"로 처리).
"""
import re

import pdfplumber


def _first_num(s):
    m = re.search(r"[\d]+\.?[\d]*", s or "")
    return float(m.group()) if m else None


def parse_result_pdf(file_stream):
    """업로드된 PDF 파일 스트림에서 인식 가능한 필드를 뽑아 dict로 반환.
    실패하거나 텍스트가 없는 PDF(스캔 이미지 등)면 빈 dict를 반환한다."""
    try:
        with pdfplumber.open(file_stream) as pdf:
            text = "\n".join((p.extract_text() or "") for p in pdf.pages[:2])
    except Exception:  # noqa: BLE001
        return {}

    if not text.strip():
        return {}

    result = {}

    m = re.search(r"Date of Test:\s*([^\n]+?)(?:\s+Test File:|\s*$)", text)
    if m:
        result["test_date"] = m.group(1).strip()

    m = re.search(r"Technician:\s*([^\n]+)", text)
    if m:
        result["technician"] = m.group(1).strip()

    m = re.search(r"Building Address:\s*([^\n]+)", text)
    if m:
        result["source"] = m.group(1).strip()

    m = re.search(r"Test Standard:\s*([^\n]+)", text)
    if m:
        result["test_standard"] = m.group(1).strip()

    m = re.search(r"Type of Test Method:\s*([^\n]+)", text)
    if m:
        result["test_method"] = m.group(1).strip()

    for line in text.splitlines():
        low = line.lower()
        if "volume" in low and "(m³)" in line and "volume" not in result:
            v = _first_num(line.split("(m³)", 1)[1])
            if v is not None:
                result["volume"] = v
        if "floor area" in low and "(m²)" in line and "floor_area" not in result:
            v = _first_num(line.split("(m²)", 1)[1])
            if v is not None:
                result["floor_area"] = v
        if ("envelope area" in low or "surface area" in low) and "(m²)" in line and "envelope_area" not in result:
            v = _first_num(line.split("(m²)", 1)[1])
            if v is not None:
                result["envelope_area"] = v
        if "year of construction" in low and "built_year" not in result:
            mm = re.search(r"(\d{4})", line)
            if mm:
                result["built_year"] = int(mm.group(1))
        if re.match(r"^n\s*50\s*:", line.strip(), re.IGNORECASE) and "ach50" not in result:
            nums = re.findall(r"[\d]+\.[\d]+", line)
            if nums:
                result["ach50"] = float(nums[-1])

    return result
