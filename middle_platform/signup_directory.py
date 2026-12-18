"""Read-only Doris source for mini-program login and alliance applications."""
from __future__ import annotations

from collections.abc import Mapping

from .contracts import IntegrationUnavailable


LOGIN_TABLE = "hero_user_info_wx"
APPLICATION_TABLE = "raw_mysql_dbzz_hero_hero_alliance_application_full_rt"
LOGIN_COLUMNS = ("uid", "nickname")
APPLICATION_COLUMNS = ("id", "uid", "application_no", "submitted_at", "audit_status", "validity", "store_name")


def _rows(client, sql, columns):
    rows = client.query(sql)
    if not isinstance(rows, (list, tuple)):
        raise IntegrationUnavailable("Doris signup query returned an invalid result")
    result = []
    for row in rows:
        if isinstance(row, Mapping):
            result.append(dict(row))
        elif isinstance(row, (list, tuple)) and len(row) == len(columns):
            result.append(dict(zip(columns, row)))
        else:
            raise IntegrationUnavailable("Doris signup query returned an invalid row")
    return result


class DorisSignupReader:
    """Read login nicknames and applications without exposing contact secrets."""

    def __init__(self, client):
        self.client = client

    def __call__(self):
        logins = _rows(
            self.client,
            f"SELECT {', '.join(LOGIN_COLUMNS)} FROM {LOGIN_TABLE}",
            LOGIN_COLUMNS,
        )
        applications = _rows(
            self.client,
            f"SELECT {', '.join(APPLICATION_COLUMNS)} FROM {APPLICATION_TABLE}",
            APPLICATION_COLUMNS,
        )
        return {"logins": logins, "applications": applications}
