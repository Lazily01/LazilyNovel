"""UTC timestamps on the wire without changing existing timestamp columns."""
import datetime

from sqlalchemy import DateTime
from sqlalchemy.types import TypeDecorator


class UTCDateTime(TypeDecorator[datetime.datetime]):
    # Existing naive columns contain UTC (also PostgreSQL's configured timezone).
    # Keep their SQL type so historical rows need no rewrite or schema migration.
    impl = DateTime
    cache_ok = True

    @property
    def python_type(self):
        return datetime.datetime

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        utc = value.replace(tzinfo=datetime.timezone.utc) if value.tzinfo is None else value.astimezone(datetime.timezone.utc)
        return utc if self.impl.timezone else utc.replace(tzinfo=None)

    def process_result_value(self, value, dialect):
        if value is None:
            return None
        return value.replace(tzinfo=datetime.timezone.utc) if value.tzinfo is None else value.astimezone(datetime.timezone.utc)
