import datetime as dt

from fastapi.encoders import jsonable_encoder
from sqlalchemy import Column, MetaData, Table, create_engine, func, select

from shared.datetime_type import UTCDateTime
from shared.models.story import Story
from shared.models.chapter import Chapter


def test_historical_naive_values_and_offset_writes_return_the_same_utc_instant():
    engine = create_engine('sqlite:///:memory:')
    table = Table('timestamps', MetaData(), Column('at', UTCDateTime))
    table.metadata.create_all(engine)
    with engine.begin() as conn:
        conn.exec_driver_sql("INSERT INTO timestamps VALUES ('2026-10-28 03:29:07')")
        conn.execute(table.insert().values(at=dt.datetime(2026, 10, 28, 11, 29, 7, tzinfo=dt.timezone(dt.timedelta(hours=8)))))
        values = conn.execute(select(table.c.at)).scalars().all()
        assert values == [dt.datetime(2026, 10, 28, 3, 29, 7, tzinfo=dt.timezone.utc)] * 2
        # The shelf uses MAX(updated_at), so SQL projections must retain the type too.
        latest = conn.scalar(select(func.max(table.c.at)))
        assert jsonable_encoder(latest).endswith('+00:00')


def test_story_and_chapter_timestamps_use_the_shared_wire_contract():
    for model in (Story, Chapter):
        for name in ('created_at', 'updated_at'):
            assert isinstance(model.__table__.c[name].type, UTCDateTime)
