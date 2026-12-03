"""Reply/echo matching uses synthetic data and never calls WeCom."""
import sqlite3
import unittest

import wecom_customer_service_demo as scrm


class OutboundEchoTest(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.addCleanup(self.conn.close)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript("""
            CREATE TABLE conversations (
                conversation_id TEXT, account_id TEXT, client_id INTEGER, conversation_type TEXT);
            CREATE TABLE reply_records (
                id INTEGER PRIMARY KEY, conversation_id TEXT, account_id TEXT, client_id INTEGER,
                outbound_message_id TEXT, reply_content TEXT, status TEXT, sent_at INTEGER, created_at INTEGER);
            CREATE TABLE messages (
                id INTEGER PRIMARY KEY, message_id TEXT, conversation_id TEXT, content TEXT,
                direction TEXT, send_time INTEGER, received_at INTEGER);
            INSERT INTO conversations VALUES ('S:demo', 'demo-self', 8, 'private');
        """)

    def reply(self, content="第一段\n\n第二段", outbound_id="", at=1000):
        return self.conn.execute(
            "INSERT INTO reply_records (conversation_id, account_id, client_id, outbound_message_id, "
            "reply_content, status, sent_at, created_at) VALUES ('S:demo', 'demo-self', 8, ?, ?, 'sent', ?, ?)",
            (outbound_id, content, at, at),
        ).lastrowid

    def echo(self, content="第一段 第二段", message_id="echo-1", at=1000, direction="out", conversation="S:demo"):
        self.conn.execute(
            "INSERT INTO messages (message_id, conversation_id, content, direction, send_time, received_at) "
            "VALUES (?, ?, ?, ?, ?, ?)", (message_id, conversation, content, direction, at, at + 1),
        )

    def fallbacks(self):
        return scrm.pending_outbound_reply_messages_with_conn(self.conn, ["S:demo"])

    def test_multiline_reply_and_real_echo_render_once_without_rewriting_text(self):
        text = "第一段\r\n\r\n第二段\t详细  说明"
        rid = self.reply(text)
        self.echo(scrm.clean_message_content(text))
        self.assertEqual(self.fallbacks(), [])
        self.assertEqual(self.conn.execute("SELECT reply_content FROM reply_records WHERE id=?", (rid,)).fetchone()[0], text)

    def test_short_and_long_single_line_replies_render_once(self):
        for text in ["你好", "测试文字" * 200]:
            with self.subTest(length=len(text)):
                self.conn.execute("DELETE FROM messages")
                self.conn.execute("DELETE FROM reply_records")
                self.reply(text)
                self.echo(text)
                self.assertEqual(self.fallbacks(), [])

    def test_missing_echo_retains_original_multiline_fallback(self):
        rid = self.reply()
        fallback = self.fallbacks()
        self.assertEqual(len(fallback), 1)
        self.assertEqual(fallback[0]["message_id"], f"reply-record:{rid}")
        self.assertEqual(fallback[0]["content"], "第一段\n\n第二段")

    def test_unrelated_echoes_do_not_hide_fallback(self):
        for changes in [{"direction": "in"}, {"conversation": "S:other"}, {"at": 1601}, {"content": "第一段 第二段!"}]:
            with self.subTest(changes=changes):
                self.conn.execute("DELETE FROM messages")
                self.conn.execute("DELETE FROM reply_records")
                self.reply()
                self.echo(**changes)
                self.assertEqual(len(self.fallbacks()), 1)

    def test_one_echo_does_not_hide_two_distinct_same_text_sends(self):
        self.reply()
        self.reply(at=1001)
        self.echo()
        self.assertEqual(len(self.fallbacks()), 1)

    def test_linked_echo_does_not_hide_another_same_text_send(self):
        self.reply(outbound_id="echo-1")
        self.reply(at=1001)
        self.echo()
        self.assertEqual(len(self.fallbacks()), 1)

    def test_callback_links_empty_or_null_id_after_normalizing_whitespace(self):
        for value in ["", None]:
            with self.subTest(value=value):
                self.conn.execute("DELETE FROM reply_records")
                rid = self.reply(outbound_id=value)
                self.assertEqual(scrm.link_outbound_message_to_reply_record_with_conn(
                    self.conn, "echo-1", "S:demo", "第一段 第二段", 1000), rid)
                self.assertEqual(self.conn.execute("SELECT outbound_message_id FROM reply_records WHERE id=?", (rid,)).fetchone()[0], "echo-1")

    def test_duplicate_callback_does_not_link_a_second_send(self):
        self.reply(outbound_id="echo-1")
        self.reply()
        self.assertIsNone(scrm.link_outbound_message_to_reply_record_with_conn(
            self.conn, "echo-1", "S:demo", "第一段 第二段", 1000))

    def test_echo_before_send_record_can_be_found(self):
        self.echo()
        self.assertEqual(scrm.find_unlinked_outbound_message_id_with_conn(
            self.conn, "S:demo", "第一段\n\n第二段", 1000), "echo-1")

    def test_linked_or_unrelated_echo_is_not_reused_for_a_new_record(self):
        self.reply(outbound_id="echo-1")
        self.echo()
        self.echo(message_id="incoming", direction="in")
        self.assertEqual(scrm.find_unlinked_outbound_message_id_with_conn(
            self.conn, "S:demo", "第一段\n\n第二段", 1000), "")


if __name__ == "__main__":
    unittest.main()
