import json
import sqlite3
from contextlib import closing

import pytest

from middle_platform.alliance_echo import PurchaseEchoMonitor
from middle_platform.alliance_recall import TRACE_KIND
from middle_platform.posting_compliance import wecom_event_id
from middle_platform.store import TradeStore
from middle_platform.wecom_group_outbound import WeComGroupOutbound


@pytest.mark.parametrize("case", ["confirmed", "wrong_quote", "different_reply", "wrong_account", "two_echoes",
                                  "stale", "wrong_binding", "not_self", "revoked", "not_accepted", "wrong_client"])
def test_echo_only_adds_independent_proof_for_unique_matching_quote(tmp_path, case):
    route = {"scope": "demo", "account_id": "operator", "binding_id": "binding", "group_id": "R:demo"}
    event = wecom_event_id("binding", "operator", "R:demo", "31")
    database = tmp_path / "inbox.db"
    with closing(sqlite3.connect(database)) as connection, connection:
        connection.execute("CREATE TABLE messages(message_id,conversation_id,account_id,sender_id,client_id,"
                           "direction,event_type,send_time,received_at,raw_json)")
        connection.execute("CREATE TABLE middle_platform_source_outbox(message_id,conversation_id,account_id,"
                           "scope,binding_id,event_id,status)")
        connection.execute("INSERT INTO middle_platform_source_outbox VALUES('31','R:demo','operator','demo',?,?,?)",
                           ("other" if case == "wrong_binding" else "binding", event,
                            "pending" if case == "not_accepted" else "accepted"))
        raw = {"data": {"conversation_id": "R:demo", "server_id": "31", "receiver": "operator", "clientMsgId": "77"}}
        connection.execute("INSERT INTO messages VALUES('31','R:demo','operator','buyer',3,'in',11041,90,91,?)",
                           (json.dumps(raw),))
        for identifier in (["32", "33"] if case == "two_echoes" else ["32"]):
            text = "quote\n------\n" + ("other" if case == "different_reply" else "reply")
            echo = {"type": 11041, "client": 4 if case == "wrong_client" else 3,
                    "data": {"conversation_id": "R:demo", "reply_conversation_id": "R:demo", "server_id": identifier,
                             "sender": "other" if case == "wrong_account" else "operator", "is_self": case != "not_self",
                             "is_revoked": case == "revoked", "content": "[quote] " + text,
                             "quote": {"status": "wire_decoded", "display_text": text,
                                       "fields": [{"number": 2, "utf8": "78" if case == "wrong_quote" else "77"}]}}}
            connection.execute("INSERT INTO messages VALUES(?,'R:demo','operator','operator',3,'out',11041,?,105,?)",
                               (identifier, 98 if case == "stale" else 102, json.dumps(echo)))
    store = TradeStore(tmp_path / "work.db", "demo", clock=lambda: 101)
    original = store.put(WeComGroupOutbound.kind, "action", {"route": route, "operation": "native_quote",
                         "status": "unknown", "steps": {"quote": "unknown"}, "purchase_event_id": event,
                         "quoted_message_id": "31", "attempted_at": 100})
    store.put(TRACE_KIND, "trace", {"source_event_id": event, "status": "unknown", "route": route,
                                   "reply_text": "reply", "action_key": "action"})
    monitor = PurchaseEchoMonitor(store, database, route, 80)
    monitor.reconcile(110)
    monitor.reconcile(120)
    trace = store.get(TRACE_KIND, "trace")
    assert trace["status"] == "unknown"
    assert store.get(WeComGroupOutbound.kind, "action") == original
    if case == "confirmed":
        assert trace["local_echo"] == {"proof": "local_echo_confirmed", "message_id": "32", "sent_at": 102,
                                       "received_at": 105, "source_to_echo_ms": 12000}
        assert trace["_version"] == 2
    else:
        assert "local_echo" not in trace
