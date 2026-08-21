"""
자동 마이그레이션 유틸리티

서버가 시작될 때 항상 이 모듈의 run_auto_migrate()가 호출됩니다.
1) 존재하지 않는 테이블은 새로 생성합니다.
2) 이미 존재하는 테이블에 모델에는 있지만 실제 DB에는 없는 컬럼이 있으면
   ALTER TABLE ... ADD COLUMN 으로 자동 추가합니다.

이렇게 하면 models.py 에 컬럼을 추가하는 식으로 스키마를 바꿔도,
사람이 직접 Shell 에서 마이그레이션 명령을 칠 필요가 없습니다.
(SQLite 기준 — 컬럼 삭제/타입 변경처럼 SQLite가 직접 지원하지 않는
변경은 다루지 않습니다. 새 컬럼 추가만으로 충분한 경우를 위한 경량 마이그레이션입니다.)
"""
from sqlalchemy import text, inspect


# SQLAlchemy 컬럼 타입 -> SQLite 컬럼 타입 문자열
_TYPE_MAP = {
    "INTEGER": "INTEGER",
    "FLOAT": "FLOAT",
    "VARCHAR": "VARCHAR",
    "TEXT": "TEXT",
    "DATETIME": "DATETIME",
    "BOOLEAN": "BOOLEAN",
}


def _sqlite_type_for(column):
    type_name = type(column.type).__name__.upper()
    return _TYPE_MAP.get(type_name, "TEXT")


def run_auto_migrate(app, db):
    with app.app_context():
        # 1) 없는 테이블 생성
        db.create_all()

        # 2) 각 테이블별로 모델 컬럼과 실제 DB 컬럼을 비교해 누락된 컬럼 추가
        inspector = inspect(db.engine)
        existing_tables = set(inspector.get_table_names())

        for mapper in db.Model.registry.mappers:
            model = mapper.class_
            table = model.__table__
            if table.name not in existing_tables:
                continue  # create_all()에서 이미 새로 만들어졌음

            existing_columns = {c["name"] for c in inspector.get_columns(table.name)}
            for column in table.columns:
                if column.name in existing_columns:
                    continue
                col_type = _sqlite_type_for(column)
                ddl = f'ALTER TABLE "{table.name}" ADD COLUMN "{column.name}" {col_type}'
                try:
                    with db.engine.begin() as conn:
                        conn.execute(text(ddl))
                    print(f"[auto-migrate] added column: {table.name}.{column.name}")
                except Exception as e:  # noqa: BLE001
                    print(f"[auto-migrate] failed to add {table.name}.{column.name}: {e}")

        db.session.commit()
