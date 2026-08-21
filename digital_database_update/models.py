"""
데이터베이스 모델 정의

- Measurement: 신축(또는 기존 실측) 기밀성능 데이터베이스 — 지속적으로 누적되는 실측/문헌 데이터
- RemodelingCase: 리모델링 전후 기밀성능 비교 데이터 — 동일 건물의 전/후 측정을 비교
"""
from datetime import datetime
from flask_sqlalchemy import SQLAlchemy

db = SQLAlchemy()


def to_float(value):
    """엑셀 셀 값(숫자, '-', None, 문자열 등)을 float 또는 None으로 안전 변환"""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    s = str(value).strip()
    if s in ("", "-", "–", "N/A", "na", "NA"):
        return None
    try:
        return float(s.replace(",", ""))
    except ValueError:
        return None


def to_int(value):
    f = to_float(value)
    if f is None:
        return None
    return int(round(f))


def to_str(value):
    if value is None:
        return None
    s = str(value).strip()
    if s in ("", "-", "–"):
        return None
    return s


class Measurement(db.Model):
    """신축/기존 건물 기밀성능 실측·문헌 데이터베이스"""
    __tablename__ = "measurements"

    id = db.Column(db.Integer, primary_key=True)
    code = db.Column(db.String(64), index=True)                 # CODE
    source = db.Column(db.String(500))                           # 실측주소 / 출처(문헌명 또는 주소)
    built_year = db.Column(db.Integer)                           # 준공연도
    measured_year = db.Column(db.Integer)                        # 측정연도
    floor_area = db.Column(db.Float)                             # 연면적 [㎡]
    floor_height = db.Column(db.Float)                           # 층고 [m]
    volume = db.Column(db.Float)                                 # 부피 [㎥]
    av_ratio = db.Column(db.Float)                               # A/V
    wwr = db.Column(db.Float)                                    # WWR(창면적비) [%]
    ach50 = db.Column(db.Float)                                  # 기밀성능(ACH50) [h-1]
    structure = db.Column(db.String(100))                        # 구조
    window_type = db.Column(db.String(100))                      # 창종류
    building_use = db.Column(db.String(100))                     # 용도 (예: 단독주택, 공동주택, 근린생활시설 등)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    def to_dict(self):
        return {
            "id": self.id,
            "code": self.code,
            "source": self.source,
            "built_year": self.built_year,
            "measured_year": self.measured_year,
            "floor_area": self.floor_area,
            "floor_height": self.floor_height,
            "volume": self.volume,
            "av_ratio": self.av_ratio,
            "wwr": self.wwr,
            "ach50": self.ach50,
            "structure": self.structure,
            "window_type": self.window_type,
            "building_use": self.building_use,
        }


class RemodelingCase(db.Model):
    """리모델링 전/후 기밀성능 비교 데이터"""
    __tablename__ = "remodeling_cases"

    id = db.Column(db.Integer, primary_key=True)
    building_no = db.Column(db.Integer, index=True)              # 건물번호 (동일 건물 다중측정 시 동일 번호 사용)
    stage_order = db.Column(db.Integer, default=0)                # 같은 건물번호 내 측정 순서
    address = db.Column(db.String(500))                           # 주소
    floor_area = db.Column(db.Float)                              # 연면적 [㎡]
    volume = db.Column(db.Float)                                  # 부피 [㎥]
    envelope_area = db.Column(db.Float)                           # 외피면적 [㎡]
    ach_before = db.Column(db.Float)                              # 리모델링전 기밀성능(ACH) [h-1]
    ach_after = db.Column(db.Float)                               # 리모델링후 기밀성능(ACH) [h-1]
    remodel_parts = db.Column(db.Text)                            # 리모델링 부위
    note = db.Column(db.Text)                                     # 비고
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    def improvement_rate(self):
        """개선율(%) = (전-후)/전 * 100"""
        if self.ach_before in (None, 0) or self.ach_after is None:
            return None
        return round((self.ach_before - self.ach_after) / self.ach_before * 100, 1)

    def to_dict(self):
        return {
            "id": self.id,
            "building_no": self.building_no,
            "stage_order": self.stage_order,
            "address": self.address,
            "floor_area": self.floor_area,
            "volume": self.volume,
            "envelope_area": self.envelope_area,
            "ach_before": self.ach_before,
            "ach_after": self.ach_after,
            "improvement_rate": self.improvement_rate(),
            "remodel_parts": self.remodel_parts,
            "note": self.note,
        }
