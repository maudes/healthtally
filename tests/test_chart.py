# Chart data follows the day of the record, not when the row was saved
from datetime import date

from tests.test_exchange import add_day, user_id

CHART = "/api/chart/me"


def test_chart_uses_record_date_and_range(client, logged_in, session_factory):
    uid = user_id(session_factory, logged_in.email)
    # All three rows are created now, but belong to different days
    add_day(session_factory, uid, date(2026, 11, 1), heart_rate=60)
    add_day(session_factory, uid, date(2026, 11, 2), heart_rate=70)
    add_day(session_factory, uid, date(2026, 11, 3), heart_rate=80)

    everything = client.get(CHART, headers=logged_in.headers).json()
    assert [row["created_at"][:10] for row in everything] == [
        "2026-11-01", "2026-11-02", "2026-11-03",
    ]
    assert [row["heart_rate"] for row in everything] == [60, 70, 80]
    assert everything[0]["spo2"] == 98

    ranged = client.get(
        CHART,
        params={"start": "2026-11-02", "end": "2026-11-02"},
        headers=logged_in.headers,
    ).json()
    assert [row["heart_rate"] for row in ranged] == [70]


def test_chart_is_empty_without_records(client, logged_in):
    assert client.get(CHART, headers=logged_in.headers).json() == []
