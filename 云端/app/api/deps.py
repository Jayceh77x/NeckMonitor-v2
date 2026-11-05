from datetime import date
from typing import Optional

from fastapi import Depends
from sqlalchemy.orm import Session

from app.db import get_db
from app.schemas import fail, ok


class ApiResponse:
    def __init__(self, db: Session = Depends(get_db)):
        self.db = db


def parse_date(value: Optional[str]) -> Optional[date]:
    if value is None or value == "":
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise ValueError("日期格式应为 YYYY-MM-DD")


__all__ = ["ApiResponse", "ok", "fail", "parse_date"]