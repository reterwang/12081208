from datetime import datetime

import pytest

from integrations.group_invite_sync import tag_contacts
from middle_platform.contracts import IntegrationUnavailable
from middle_platform.signup_directory import (
    APPLICATION_COLUMNS,
    APPLICATION_TABLE,
    LOGIN_COLUMNS,
    LOGIN_TABLE,
    DorisSignupReader,
)


class FakeClient:
    def __init__(self, rows):
        self.rows = iter(rows)
        self.queries = []

    def query(self, sql, params=()):
        self.queries.append((sql, params))
        return next(self.rows)


def test_reader_accepts_tuple_rows_and_selects_only_required_columns():
    client = FakeClient([
        [(1001, "甲"), (1002, "乙")],
        [(9, 1001, 101, datetime(2026, 12, 17, 10, 0, 0), 1, 1, "小店")],
    ])
    payload = DorisSignupReader(client)()
    assert payload == {
        "logins": [{"uid": 1001, "nickname": "甲"}, {"uid": 1002, "nickname": "乙"}],
        "applications": [{
            "id": 9, "uid": 1001, "application_no": 101,
            "submitted_at": datetime(2026, 12, 17, 10, 0, 0),
            "audit_status": 1, "validity": 1, "store_name": "小店",
        }],
    }
    assert LOGIN_TABLE in client.queries[0][0] and APPLICATION_TABLE in client.queries[1][0]
    sql = " ".join(query for query, _ in client.queries).lower()
    assert "contact_phone" not in sql and "introduction" not in sql
    assert set(LOGIN_COLUMNS + APPLICATION_COLUMNS) == {
        "uid", "nickname", "id", "application_no", "submitted_at", "audit_status", "validity", "store_name",
    }


def test_reader_accepts_dict_rows_from_the_workbench_cursor():
    client = FakeClient([
        [{"uid": "1001", "nickname": "甲"}],
        [{"id": "9", "uid": "1001", "application_no": "101", "submitted_at": None,
          "audit_status": 0, "validity": 3, "store_name": "小店"}],
    ])
    payload = DorisSignupReader(client)()
    assert payload["logins"][0]["uid"] == "1001"
    assert payload["applications"][0]["validity"] == 3


def test_reader_rejects_unexpected_row_shapes():
    client = FakeClient([["not-a-row"], []])
    with pytest.raises(IntegrationUnavailable, match="invalid row"):
        DorisSignupReader(client)()


def test_reader_output_feeds_signup_index_with_numeric_uids():
    client = FakeClient([
        [(1001, "甲")],
        [(9, 1001, 101, datetime(2026, 12, 17, 10, 0, 0), 1, 1, "小店")],
    ])
    payload = DorisSignupReader(client)()
    index = tag_contacts.signup_index(payload)
    assert index["logins"]["甲"]["1001"] == ["甲"]
    assert index["applications"]["1001"][0]["store_name"] == "小店"
