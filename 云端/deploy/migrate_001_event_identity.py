"""Upgrade initialized MySQL 8 tables in place under DBA credentials."""

import argparse
import os

from sqlalchemy import BigInteger, URL, create_engine, inspect, text

import app.models  # registers the five storage tables
from app.storage_schema import (
    BIGINT_COLUMNS,
    DEVICE_COLLATION,
    DEVICE_TABLES,
    EVENT_INDEX,
    EVENT_QUERY_INDEXES,
    mysql_device_collation,
    mysql_event_index_ready,
    verify_columns,
    verify_storage_schema,
)


def migration_plan(conn) -> list[str]:
    if not conn.execute(text(
        "SELECT 1 FROM information_schema.collations WHERE collation_name = :name"
    ), {"name": DEVICE_COLLATION}).scalar():
        raise RuntimeError("迁移要求支持 utf8mb4_0900_bin 的 MySQL 8.0")
    inspector = inspect(conn)
    verify_columns(inspector)
    device_cols = [table for table in DEVICE_TABLES if mysql_device_collation(conn, table) != DEVICE_COLLATION]
    bigints = [
        (table, field) for table, field in BIGINT_COLUMNS
        if not isinstance(
            next(column["type"] for column in inspector.get_columns(table) if column["name"] == field),
            BigInteger,
        )
    ]

    # A legacy ORM-created MySQL table may have a foreign key absent from the
    # frozen DDL. An operator must handle that dependency before changing sizes.
    if bigints and inspector.get_foreign_keys("device"):
        raise RuntimeError("旧库仍有 device 外键，请由 DBA 配套调整外键及 BIGINT 字段后重试")
    for table in device_cols:
        if conn.execute(text(f"""
            SELECT 1 FROM `{table}`
            WHERE CHAR_LENGTH(device_id) = 0 OR REGEXP_LIKE(device_id, '[[:space:][:cntrl:]]')
            LIMIT 1
        """)).scalar():
            raise RuntimeError(f"{table} 有不合规的旧设备 ID，请确认业务归属后重试")

    needs_event_index = not mysql_event_index_ready(conn)
    if needs_event_index and conn.execute(text(f"""
        SELECT 1 FROM posture_event
        GROUP BY CONVERT(device_id USING utf8mb4) COLLATE {DEVICE_COLLATION}, ts
        HAVING COUNT(*) > 1 LIMIT 1
    """)).scalar():
        raise RuntimeError("发现重复设备事件，请人工确认保留记录后重试；未删除任何事件")

    table_changes: dict[str, list[str]] = {}
    for table in device_cols:
        table_changes[table] = [
            f"MODIFY COLUMN device_id VARCHAR(64) CHARACTER SET utf8mb4 COLLATE {DEVICE_COLLATION} NOT NULL"
        ]
    for table, field in bigints:
        definition = "NULL" if field == "user_id" else "NOT NULL AUTO_INCREMENT"
        table_changes.setdefault(table, []).append(f"MODIFY COLUMN `{field}` BIGINT {definition}")
    existing_event_indexes = {entry["name"] for entry in inspector.get_indexes("posture_event")}
    indices = {EVENT_INDEX: ("device_id", "ts"), **EVENT_QUERY_INDEXES}
    for name, columns in indices.items():
        unique = name == EVENT_INDEX
        if not mysql_event_index_ready(conn, name, columns, unique=unique):
            actions = table_changes.setdefault("posture_event", [])
            if name in existing_event_indexes:
                actions.append(f"DROP INDEX `{name}`")
            index_type = "UNIQUE KEY" if unique else "KEY"
            actions.append(f"ADD {index_type} `{name}` ({', '.join(columns)})")
    return [f"ALTER TABLE `{table}` {', '.join(actions)}" for table, actions in table_changes.items()]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="apply planned structural changes")
    args = parser.parse_args()
    url = os.environ.get("NECKMON_MIGRATION_DSN") or URL.create(
        "mysql+pymysql", username="root", database="neckmon",
        query={"unix_socket": "/run/mysqld/mysqld.sock", "charset": "utf8mb4"},
    )
    engine = create_engine(url, isolation_level="AUTOCOMMIT")
    try:
        with engine.connect() as conn:
            locked = conn.execute(text("SELECT GET_LOCK(CONCAT(DATABASE(), ':neckmon:migrate'), 5)")).scalar()
            if locked != 1:
                raise RuntimeError("无法取得迁移锁")
            try:
                actions = migration_plan(conn)
                for statement in actions:
                    print(statement)
                    if args.apply:
                        conn.execute(text(statement))
                if args.apply or not actions:
                    verify_storage_schema(conn)
                print(f"迁移 001 {'执行' if args.apply else '预检'}完成，共 {len(actions)} 项表结构更新")
            finally:
                conn.execute(text("SELECT RELEASE_LOCK(CONCAT(DATABASE(), ':neckmon:migrate'))"))
    finally:
        engine.dispose()


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        # Connection exceptions may contain SQL text; the DSN itself is never printed.
        raise SystemExit(f"迁移失败：{error}") from None
