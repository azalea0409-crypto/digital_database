"""
초기 데이터 적재 스크립트

seed_excel/ 폴더 안의 두 엑셀 파일을 읽어 DB가 비어 있을 때만 자동으로
데이터를 채워 넣습니다. 이미 데이터가 있으면 건드리지 않습니다(중복 방지).

사용법: python seed.py
- 처음 로컬에서 프로젝트를 받았을 때 한 번 실행하면 기존에 갖고 계시던
  기밀성능 데이터베이스 엑셀 내용이 앱에 그대로 들어갑니다.
- seed_excel/ 안의 파일은 .gitignore에 포함되어 GitHub/Render에는
  올라가지 않습니다 (코드와 데이터 분리를 위함). 새 컴퓨터에서 다시
  쓰려면 이 폴더에 원본 엑셀을 넣고 다시 실행하세요.
"""
import os

from app import app
from models import db, Measurement, RemodelingCase
import importer

SEED_DIR = os.path.join(os.path.dirname(__file__), "seed_excel")


def main():
    with app.app_context():
        m_count = Measurement.query.count()
        r_count = RemodelingCase.query.count()

        m_path = os.path.join(SEED_DIR, "신축_기밀성능DB.xlsx")
        if m_count == 0 and os.path.exists(m_path):
            with open(m_path, "rb") as f:
                added, skipped, errors = importer.import_measurements(f)
            print(f"[신축·실측 DB] {added}건 적재, {skipped}건 건너뜀, 오류 {len(errors)}건")
        else:
            print(f"[신축·실측 DB] 이미 {m_count}건 존재 - 건너뜀")

        r_path = os.path.join(SEED_DIR, "리모델링_전후비교.xlsx")
        if r_count == 0 and os.path.exists(r_path):
            with open(r_path, "rb") as f:
                added, skipped, errors = importer.import_remodeling(f)
            print(f"[리모델링 전후비교] {added}건 적재, {skipped}건 건너뜀, 오류 {len(errors)}건")
        else:
            print(f"[리모델링 전후비교] 이미 {r_count}건 존재 - 건너뜀")


if __name__ == "__main__":
    main()
