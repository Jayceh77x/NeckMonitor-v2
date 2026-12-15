"""Guard the identity invariants needed before accepting production traffic."""

from sqlalchemy import BigInteger, inspect, text

from app.db import Base


DEVICE_TABLES = ("device", "posture_event", "daily_stat", "advice")
EVENT_INDEX = "uq_posture_event_device_ts"
EVENT_QUERY_INDEXES = {
    "ix_posture_event_device_session_ts": ("device_id", "session_id", "ts"),
    "ix_posture_event_ts_device": ("ts", "device_id"),
}
DEVICE_COLLATION = "utf8mb4_0900_bin"
BIGINT_COLUMNS = (
    ("app_user", "id"),
    ("device", "user_id"),
    ("posture_event", "id"),
    ("daily_stat", "id"),
    ("advice", "id"),
)


def event_identity_ready(conn) -> bool:
    if conn.dialect.name == "mysql":
        return mysql_event_index_ready(conn)
    inspector = inspect(conn)
    for entry in inspector.get_indexes("posture_event") + inspector.get_unique_constraints("posture_event"):
        if (
            entry["name"] == EVENT_INDEX
            and tuple(entry["column_names"]) == ("device_id", "ts")
            and entry.get("unique", True)
            and not entry.get("dialect_options")
        ):
            return True
    return False


def mysql_event_index_ready(conn, name=EVENT_INDEX, columns=("device_id", "ts"), *, unique=True) -> bool:
    rows = conn.execute(text("""
        SELECT column_name, non_unique, sub_part FROM information_schema.statistics
        WHERE table_schema = DATABASE() AND table_name = 'posture_event' AND index_name = :name
        ORDER BY seq_in_index
    """), {"name": name}).all()
    return [tuple(row) for row in rows] == [(column, int(not unique), None) for column in columns]


def verify_columns(inspector) -> None:
    for name, table in Base.metadata.tables.items():
        existing = {column["name"] for column in inspector.get_columns(name)} if inspector.has_table(name) else set()
        missing = set(table.columns.keys()) - existing
        if missing:
            raise RuntimeError(f"数据库迁移缺少 {name} 字段: {', '.join(sorted(missing))}")


def mysql_device_collation(conn, table: str) -> str:
    return conn.execute(text("""
        SELECT collation_name FROM information_schema.columns
        WHERE table_schema = DATABASE() AND table_name = :table AND column_name = 'device_id'
    """), {"table": table}).scalar_one()


def verify_storage_schema(conn) -> None:
    inspector = inspect(conn)
    verify_columns(inspector)
    if not event_identity_ready(conn):
        raise RuntimeError("数据库缺少完整的 (device_id, ts) 唯一索引，请先执行迁移")
    if conn.dialect.name == "mysql":
        for name, columns in EVENT_QUERY_INDEXES.items():
            if not mysql_event_index_ready(conn, name, columns, unique=False):
                raise RuntimeError(f"数据库缺少 {name} 查询索引，请先执行迁移")
        for table in DEVICE_TABLES:
            if mysql_device_collation(conn, table) != DEVICE_COLLATION:
                raise RuntimeError(f"{table}.device_id 缺少逐字符区分排序规则，请先执行迁移")
        column_types = {
            (table, column["name"]): column["type"]
            for table, _ in BIGINT_COLUMNS for column in inspector.get_columns(table)
        }
        for table, column in BIGINT_COLUMNS:
            if not isinstance(column_types[table, column], BigInteger):
                raise RuntimeError(f"{table}.{column} 未升级为 BIGINT，请先执行迁移")
