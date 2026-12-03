import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock

import wecom_customer_service_demo as app


class _Cursor:
    rowcount = 1

    def __init__(self, row):
        self.row = row

    def fetchone(self):
        return self.row


class _Connection:
    def __init__(self, row):
        self.row = row

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        return False

    def execute(self, sql, params):
        return _Cursor(self.row)

    def commit(self):
        pass

    def close(self):
        pass


def _message_row(content_type, data):
    return {
        "message_id": "message-1",
        "conversation_id": "conversation-1",
        "client_id": 7,
        "content_type": content_type,
        "raw_json": json.dumps({"data": data}),
    }


class MessageMediaTests(unittest.TestCase):
    def _persist_fixture(self, temp_dir):
        db_path = Path(temp_dir) / "test.db"
        with closing(sqlite3.connect(db_path)) as conn:
            conn.executescript(
                """
                CREATE TABLE messages (
                    id INTEGER PRIMARY KEY, message_id TEXT, conversation_id TEXT,
                    account_id TEXT, client_id INTEGER, content_type INTEGER, received_at INTEGER,
                    raw_json TEXT, message_type TEXT DEFAULT 'image', direction TEXT DEFAULT 'in'
                );
                CREATE TABLE media_files (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, message_id TEXT, conversation_id TEXT,
                    account_id TEXT, client_id INTEGER, media_type TEXT, file_name TEXT,
                    file_path TEXT, file_size INTEGER, md5 TEXT, sha256 TEXT,
                    download_status TEXT, attempt_count INTEGER DEFAULT 0,
                    error TEXT, source_variant TEXT, original_status TEXT,
                    original_attempt_count INTEGER DEFAULT 0, original_error TEXT,
                    original_updated_at INTEGER, created_at INTEGER, updated_at INTEGER
                );
                INSERT INTO messages (id, message_id, conversation_id, account_id, client_id, content_type, received_at)
                VALUES (1, 'message-1', 'conversation-1', 'account-1', 7, 101, 1700000000);
                """
            )
        return db_path

    def test_real_video_event_11043_content_23(self):
        event = {"type": 11043, "client": 1, "data": {
            "content_type": 23, "cdn_type": 2,
            "cdn": {"aes_key": "test-key", "file_id": "test-file", "size": 123}}}
        self.assertEqual("video", app.message_type_label(event))
        row = _message_row(23, event["data"])
        row["raw_json"] = json.dumps(event)
        result, calls = self._fetch(row, b"\x00\x00\x00\x18ftypisomvideo")
        self.assertEqual("video/mp4", result["content_type"])
        self.assertEqual(11170, calls[0][0])
        self.assertEqual(4, calls[0][1]["file_type"])

    def test_video_event_type_is_authoritative(self):
        event = {"type": 11043, "data": {"content_type": 999}}
        self.assertEqual("video", app.message_type_label(event))
        self.assertEqual("video", app.message_media_kind(999, 11043))

    def _fetch(self, row, raw, response_type="application/octet-stream", variant="full", require_original=False):
        calls = []
        app.IMAGE_PREVIEWS.clear()
        app.TRANSIENT_IMAGE_EVENTS.pop("message-1", None)

        def download(command_type, data, **kwargs):
            calls.append((command_type, data, kwargs))
            return raw, response_type

        with mock.patch.object(app, "db_connect", return_value=_Connection(row)), mock.patch.object(
            app, "weiling_exec_command_bytes", side_effect=download
        ):
            result = app.fetch_message_media(
                "message-1",
                variant=variant,
                require_original=require_original,
            )
        return result, calls

    def test_voice_uses_c2c_file_download_and_audio_mime(self):
        row = _message_row(
            16,
            {
                "content_type": 16,
                "cdn_type": 2,
                "cdn": {"aes_key": "key", "file_id": "file", "size": 123},
            },
        )

        result, calls = self._fetch(row, b"ID3voice")

        self.assertEqual(11170, calls[0][0])
        self.assertEqual(5, calls[0][1]["file_type"])
        self.assertEqual("audio/mpeg", result["content_type"])

    def test_tencent_silk_header_is_detected(self):
        self.assertEqual("audio/silk", app.media_content_type(b"\x02#!SILK_V3voice", media_kind="voice"))

    def test_pcm_is_wrapped_as_browser_playable_wav(self):
        wav = app.pcm_s16le_to_wav(b"\x00\x00\x01\x00", sample_rate=24000)
        self.assertEqual(b"RIFF", wav[:4])
        self.assertEqual(b"WAVE", wav[8:12])
        self.assertEqual(48, len(wav))

    def test_video_uses_wx_download_and_video_mime(self):
        row = _message_row(
            103,
            {
                "content_type": 103,
                "cdn_type": 1,
                "cdn": {"url": "https://example.invalid/video", "size": 456},
            },
        )

        result, calls = self._fetch(row, b"\x00\x00\x00\x18ftypisomvideo")

        self.assertEqual(11171, calls[0][0])
        self.assertEqual("https://example.invalid/video", calls[0][1]["url"])
        self.assertEqual("video/mp4", result["content_type"])

    def test_video_download_uses_current_managed_client(self):
        row = _message_row(103, {"content_type": 103, "cdn_type": 1,
                                 "cdn": {"url": "https://example.invalid/video", "size": 456}})
        with mock.patch.object(app, "runtime_client_id", return_value=2):
            result, calls = self._fetch(row, b"\x00\x00\x00\x18ftypisomvideo")
        self.assertTrue(result["ok"])
        self.assertEqual(2, calls[0][2]["client_id"])

    def test_image_thumbnail_keeps_existing_c2c_variant(self):
        row = _message_row(
            101,
            {
                "content_type": 101,
                "cdn_type": 2,
                "cdn": {"aes_key": "key", "file_id": "file", "size": 789},
            },
        )

        result, calls = self._fetch(row, b"\x89PNG\r\n\x1a\nimage", variant="thumb")

        self.assertEqual(3, calls[0][1]["file_type"])
        self.assertEqual("image/png", result["content_type"])

    def test_c2c_hd_image_uses_original_download_type(self):
        self.assertEqual(1, app.c2c_image_file_type({"is_hd": 1}, "full"))

    def test_c2c_non_hd_image_uses_original_download_type(self):
        self.assertEqual(1, app.c2c_image_file_type({"is_hd": 0}, "full"))

    def test_c2c_image_variants_use_expected_download_types(self):
        self.assertEqual(3, app.c2c_image_file_type({"is_hd": 1}, "thumb"))
        self.assertEqual(3, app.c2c_image_file_type({"is_hd": 0}, "thumb"))
        self.assertEqual(2, app.c2c_image_file_type({"is_hd": 1}, "md"))

    def test_strict_original_c2c_download_uses_original_type(self):
        row = _message_row(101, {"content_type": 101, "cdn_type": 2, "cdn": {
            "aes_key": "key", "file_id": "file", "size": 789,
        }})

        result, calls = self._fetch(
            row,
            b"\x89PNG\r\n\x1a\noriginal",
            require_original=True,
        )

        self.assertTrue(result["ok"])
        self.assertTrue(result["original_verified"])
        self.assertEqual("original", result["source_variant"])
        self.assertEqual(1, calls[0][1]["file_type"])

    def test_full_media_does_not_reuse_thumbnail_preview(self):
        row = _message_row(
            101,
            {
                "content_type": 101,
                "cdn_type": 1,
                "cdn": {"url": "https://example.invalid/original", "size": 456},
            },
        )
        thumb = b"\xff\xd8" + (b"thumb" * 20)
        original = b"\xff\xd8" + (b"original" * 200)
        app.remember_image_preview("message-1", thumb, variant="thumb")
        with mock.patch.object(app, "db_connect", return_value=_Connection(row)), mock.patch.object(
            app, "weiling_exec_command_bytes", return_value=(original, "image/jpeg")
        ) as download:
            result = app.fetch_message_media("message-1", variant="full")
        self.assertEqual(original, result["content"])
        self.assertEqual(1, download.call_count)
        self.assertEqual(1, download.call_args.args[1]["download_type"])

    def test_full_cdn_image_skips_local_mapping(self):
        row = _message_row(
            101,
            {
                "content_type": 101,
                "cdn_type": 1,
                "cdn": {"url": "https://example.invalid/original", "size": 456},
            },
        )
        original = b"\xff\xd8" + (b"original" * 200)
        with mock.patch.object(app, "db_connect", return_value=_Connection(row)), mock.patch.object(
            app, "read_wxwork_mapped_image", side_effect=AssertionError("full must prefer CDN")
        ), mock.patch.object(app, "weiling_exec_command_bytes", return_value=(original, "image/jpeg")) as download:
            result = app.fetch_message_media("message-1", variant="full")
        self.assertTrue(result["ok"])
        self.assertEqual(11171, download.call_args.args[0])

    def test_full_cdn_image_uses_original_url_even_when_thumbnail_fields_exist(self):
        row = _message_row(101, {"content_type": 101, "cdn_type": 1, "cdn": {
            "url": "https://example.invalid/original", "size": 456,
            "md_url": "https://example.invalid/middle", "md_size": 100,
            "ld_url": "https://example.invalid/thumb", "ld_size": 20,
        }})
        with mock.patch.object(app, "db_connect", return_value=_Connection(row)), mock.patch.object(
            app, "weiling_exec_command_bytes", return_value=(b"\xff\xd8" + (b"original" * 200), "image/jpeg")
        ) as download:
            app.fetch_message_media("message-1", variant="full")
        self.assertEqual("https://example.invalid/original", download.call_args.args[1]["url"])
        self.assertEqual(1, download.call_args.args[1]["download_type"])

    def test_full_cdn_image_retries_medium_when_original_download_is_downgraded(self):
        row = _message_row(101, {"content_type": 101, "cdn_type": 1, "cdn": {
            "url": "https://example.invalid/original", "size": 456,
            "md_url": "https://example.invalid/middle", "md_size": 400,
            "ld_url": "https://example.invalid/thumb", "ld_size": 20,
        }})
        calls = []

        def download(command_type, data, **kwargs):
            calls.append((command_type, data, kwargs))
            if data["download_type"] == 1:
                return b"\xff\xd8thumb", "image/jpeg"
            return b"\xff\xd8" + (b"original" * 60), "image/jpeg"

        with mock.patch.object(app, "db_connect", return_value=_Connection(row)), mock.patch.object(
            app, "weiling_exec_command_bytes", side_effect=download
        ):
            result = app.fetch_message_media("message-1", variant="full")
        self.assertGreater(len(result["content"]), 20)
        self.assertEqual([1, 2], [item[1]["download_type"] for item in calls])

    def test_strict_original_rejects_downgrade_without_medium_fallback(self):
        row = _message_row(101, {"content_type": 101, "cdn_type": 1, "cdn": {
            "url": "https://example.invalid/original", "size": 456,
            "md_url": "https://example.invalid/middle", "md_size": 400,
            "ld_url": "https://example.invalid/thumb", "ld_size": 20,
        }})
        result, calls = self._fetch(
            row,
            b"\xff\xd8thumb",
            "image/jpeg",
            require_original=True,
        )

        self.assertFalse(result["ok"])
        self.assertEqual("original_download_downgraded", result["error"])
        self.assertEqual([1], [item[1]["download_type"] for item in calls])

    def test_dashboard_renders_video_and_voice_players(self):
        self.assertIn("function isVideoMessage(item)", app.DASHBOARD_HTML)
        self.assertIn("function isVoiceMessage(item)", app.DASHBOARD_HTML)
        self.assertIn('<video controls preload="none"', app.DASHBOARD_HTML)
        self.assertIn('<audio controls preload="none"', app.DASHBOARD_HTML)

    def test_http_byte_ranges(self):
        self.assertEqual((0, 99), app.parse_http_byte_range("bytes=0-99", 1000))
        self.assertEqual((900, 999), app.parse_http_byte_range("bytes=-100", 1000))
        self.assertEqual((100, 999), app.parse_http_byte_range("bytes=100-", 1000))
        self.assertEqual("invalid", app.parse_http_byte_range("bytes=1000-", 1000))

    def test_cached_media_download_is_reused(self):
        row = _message_row(
            103,
            {
                "content_type": 103,
                "cdn_type": 1,
                "cdn": {"url": "https://example.invalid/video", "size": 456},
            },
        )
        app.MEDIA_CACHE.clear()
        app.MEDIA_CACHE_BYTES = 0
        with mock.patch.object(app, "db_connect", return_value=_Connection(row)), mock.patch.object(
            app, "weiling_exec_command_bytes", return_value=(b"\x00\x00\x00\x18ftypisomvideo", "application/octet-stream")
        ) as download:
            first = app.cached_message_media("message-1")
            second = app.cached_message_media("message-1")
        self.assertEqual(first["content"], second["content"])
        self.assertEqual(1, download.call_count)
        app.MEDIA_CACHE.clear()
        app.MEDIA_CACHE_BYTES = 0

    def test_cached_media_reads_completed_media_file_path_before_remote_download(self):
        raw = b"\x89PNG\r\n\x1a\nlocal-image"
        with tempfile.TemporaryDirectory() as temp_dir:
            db_path = self._persist_fixture(temp_dir)
            media_path = Path(temp_dir) / "production-wx-image.png"
            media_path.write_bytes(raw)
            with closing(sqlite3.connect(db_path)) as conn:
                conn.execute(
                    "INSERT INTO media_files (message_id, conversation_id, media_type, download_status) VALUES (?, ?, 'image', 'pending')",
                    ("message-1", "conversation-1"),
                )
                conn.execute(
                    "UPDATE media_files SET file_path=?, file_size=?, sha256=?, download_status='completed' WHERE message_id=?",
                    (str(media_path), len(raw), __import__('hashlib').sha256(raw).hexdigest(), "message-1"),
                )
                conn.commit()
            app.MEDIA_CACHE.clear()
            app.MEDIA_CACHE_BYTES = 0
            with mock.patch.object(app, "DB_PATH", db_path), mock.patch.object(
                app, "fetch_message_media", side_effect=AssertionError("must use media_files path")
            ):
                result = app.cached_message_media("message-1")
            self.assertTrue(result["ok"])
            self.assertEqual(raw, result["content"])
            self.assertEqual(__import__('hashlib').sha256(raw).hexdigest(), result["etag"])

    def test_cached_image_uses_remote_fallback_when_local_tables_miss(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            db_path = self._persist_fixture(temp_dir)
            with closing(sqlite3.connect(db_path)) as conn:
                conn.execute(
                    "INSERT INTO media_files (message_id, conversation_id, media_type, download_status) VALUES (?, ?, 'image', 'pending')",
                    ("message-1", "conversation-1"),
                )
                conn.execute(
                    "UPDATE media_files SET file_path=?, download_status='completed' WHERE message_id=?",
                    (str(Path(temp_dir) / "missing.png"), "message-1"),
                )
                conn.commit()
            with mock.patch.object(app, "DB_PATH", db_path), mock.patch.object(
                app, "fetch_message_media", return_value={"ok": False, "status": 404, "error": "no remote"}
            ) as fetch:
                result = app.cached_message_media("message-1")
            self.assertFalse(result["ok"])
            fetch.assert_called_once_with("message-1", variant="full")

    def test_cached_image_reads_wecom_cache_mapping_path(self):
        raw = b"\x89PNG\r\n\x1a\nwxwork-image"
        with tempfile.TemporaryDirectory() as temp_dir:
            db_path = self._persist_fixture(temp_dir)
            wx_root = Path(temp_dir) / "WXWork"
            account_root = wx_root / "account-1"
            image_path = account_root / "Cache" / "Image" / "2026-09" / "mapped.png"
            image_path.parent.mkdir(parents=True)
            image_path.write_bytes(raw)
            mapping_path = account_root / "CacheMapping" / "mapping.db"
            mapping_path.parent.mkdir(parents=True)
            with closing(sqlite3.connect(mapping_path)) as conn:
                conn.execute("CREATE TABLE mapping (type INTEGER, key TEXT, file_name TEXT, last_modify_time INTEGER, file_md5 TEXT)")
                conn.execute("INSERT INTO mapping VALUES (2, 'file-key-1', '2026-09\\mapped.png', 1, '')")
                conn.commit()
            event = {"type": 11042, "data": {"content_type": 14, "cdn": {"file_id": "file-key-1"}}}
            with closing(sqlite3.connect(db_path)) as conn:
                conn.execute("UPDATE messages SET raw_json=? WHERE message_id=?", (json.dumps(event), "message-1"))
                conn.commit()
            with mock.patch.object(app, "DB_PATH", db_path), mock.patch.dict(app.CONFIG, {"wxwork_data_root": str(wx_root)}), mock.patch.object(
                app, "fetch_message_media", side_effect=AssertionError("must use CacheMapping")
            ):
                result = app.cached_message_media("message-1")
            self.assertTrue(result["ok"])
            self.assertEqual(raw, result["content"])
            self.assertEqual("wxwork_cache_mapping", result["source"])

    def test_fetch_image_media_prefers_wecom_cache_mapping_for_recognition(self):
        raw = b"\xff\xd8\xff\xe0mapped-jpeg"
        with tempfile.TemporaryDirectory() as temp_dir:
            db_path = self._persist_fixture(temp_dir)
            wx_root = Path(temp_dir) / "WXWork"
            account_root = wx_root / "account-1"
            image_path = account_root / "Cache" / "Image" / "2026-09" / "mapped.jpg"
            image_path.parent.mkdir(parents=True)
            image_path.write_bytes(raw)
            mapping_path = account_root / "CacheMapping" / "mapping.db"
            mapping_path.parent.mkdir(parents=True)
            with closing(sqlite3.connect(mapping_path)) as conn:
                conn.execute("CREATE TABLE mapping (type INTEGER, key TEXT, file_name TEXT, last_modify_time INTEGER, file_md5 TEXT)")
                conn.execute("INSERT INTO mapping VALUES (2, 'file-key-recognition', '2026-09\\mapped.jpg', 1, '')")
                conn.commit()
            event = {"type": 11042, "data": {"content_type": 14, "cdn": {"file_id": "file-key-recognition"}}}
            with closing(sqlite3.connect(db_path)) as conn:
                conn.execute("UPDATE messages SET raw_json=? WHERE message_id=?", (json.dumps(event), "message-1"))
                conn.commit()
            class ClosingConnection(sqlite3.Connection):
                def __exit__(self, exc_type, exc_value, traceback):
                    try:
                        return super().__exit__(exc_type, exc_value, traceback)
                    finally:
                        self.close()

            def connect():
                conn = sqlite3.connect(db_path, factory=ClosingConnection)
                conn.row_factory = sqlite3.Row
                return conn

            with mock.patch.object(app, "DB_PATH", db_path), mock.patch.dict(
                app.CONFIG, {"wxwork_data_root": str(wx_root)}
            ), mock.patch.object(
                app, "weiling_exec_command_bytes", side_effect=AssertionError("must not redownload mapped image")
            ), mock.patch.object(app, "db_connect", side_effect=connect):
                result = app.fetch_message_media("message-1")
            self.assertTrue(result["ok"])
            self.assertEqual(raw, result["content"])
            self.assertEqual("wxwork_cache_mapping", result["source"])

    def test_cache_mapping_accepts_account_directory_as_data_root(self):
        raw = b"\x89PNG\r\n\x1a\naccount-root"
        with tempfile.TemporaryDirectory() as temp_dir:
            db_path = self._persist_fixture(temp_dir)
            account_root = Path(temp_dir) / "account-1"
            image_path = account_root / "Cache" / "Image" / "mapped.png"
            image_path.parent.mkdir(parents=True)
            image_path.write_bytes(raw)
            mapping_path = account_root / "CacheMapping" / "mapping.db"
            mapping_path.parent.mkdir(parents=True)
            with closing(sqlite3.connect(mapping_path)) as conn:
                conn.execute("CREATE TABLE mapping (type INTEGER, key TEXT, file_name TEXT, last_modify_time INTEGER, file_md5 TEXT)")
                conn.execute("INSERT INTO mapping VALUES (2, 'account-root-key', 'C:\\temp\\unused.png', 1, '')")
                conn.commit()
            event = {"type": 11042, "data": {"content_type": 14, "cdn": {"file_id": "account-root-key"}}}
            with closing(sqlite3.connect(db_path)) as conn:
                conn.execute("UPDATE messages SET raw_json=? WHERE message_id=?", (json.dumps(event), "message-1"))
                conn.commit()
            # The fixture's file_name is absolute to a different machine; the
            # test only verifies that the account-root DB is discovered.
            mapping_path.unlink()
            with closing(sqlite3.connect(account_root / "CacheMapping" / "mapping.db")) as conn:
                conn.execute("CREATE TABLE mapping (type INTEGER, key TEXT, file_name TEXT, last_modify_time INTEGER, file_md5 TEXT)")
                conn.execute("INSERT INTO mapping VALUES (2, 'account-root-key', 'mapped.png', 1, '')")
                conn.commit()
            class ClosingConnection(sqlite3.Connection):
                def __exit__(self, exc_type, exc_value, traceback):
                    try:
                        return super().__exit__(exc_type, exc_value, traceback)
                    finally:
                        self.close()

            def connect():
                conn = sqlite3.connect(db_path, factory=ClosingConnection)
                conn.row_factory = sqlite3.Row
                return conn

            with mock.patch.object(app, "DB_PATH", db_path), mock.patch.dict(
                app.CONFIG, {"wxwork_data_root": str(account_root)}
            ), mock.patch.object(
                app, "weiling_exec_command_bytes", side_effect=AssertionError("must not redownload mapped image")
            ), mock.patch.object(app, "db_connect", side_effect=connect):
                result = app.fetch_message_media("message-1")
            self.assertTrue(result["ok"])
            self.assertEqual(raw, result["content"])

    def test_manual_outbound_image_records_existing_upload_path(self):
        raw = b"\x89PNG\r\n\x1a\noutbound"
        with tempfile.TemporaryDirectory() as temp_dir:
            db_path = self._persist_fixture(temp_dir)
            image_path = Path(temp_dir) / "manual.png"
            image_path.write_bytes(raw)
            with closing(sqlite3.connect(db_path)) as conn:
                conn.execute("CREATE TABLE conversations (conversation_id TEXT PRIMARY KEY, account_id TEXT, client_id INTEGER)")
                conn.execute("INSERT INTO conversations VALUES ('conversation-1', 'account-1', 7)")
                conn.commit()
            with mock.patch.object(app, "DB_PATH", db_path):
                message_id = app.record_sent_image_media(
                    "conversation-1",
                    {"file_path": str(image_path)},
                    {"data": {"message_id": "outbound-image-1"}},
                )
            self.assertEqual("outbound-image-1", message_id)
            with closing(sqlite3.connect(db_path)) as conn:
                row = conn.execute("SELECT message_id, file_path, download_status FROM media_files").fetchone()
            self.assertEqual(("outbound-image-1", str(image_path.resolve()), "completed"), row)

    def test_only_current_weiling_media_content_types_use_players(self):
        self.assertEqual("image", app.message_media_kind(14))
        self.assertEqual("voice", app.message_media_kind(16))
        self.assertEqual("video", app.message_media_kind(103))
        self.assertEqual("", app.message_media_kind(2))
        self.assertEqual("", app.message_media_kind(4))

    def test_image_extension_is_derived_from_content_type(self):
        self.assertEqual(".png", app.media_file_extension("image/png"))
        self.assertEqual(".jpg", app.media_file_extension("image/jpeg; charset=binary"))

    def test_recorded_image_schedules_automatic_persistence(self):
        event = {"type": 11041, "data": {"conversation_id": "conversation-1", "content_type": 101, "sender": "merchant-1"}}
        patches = (
            mock.patch.object(app, "db_connect", return_value=_Connection(None)),
            mock.patch.object(app, "event_time", return_value=1700000000),
            mock.patch.object(app, "event_content_text", return_value=""),
            mock.patch.object(app, "message_type_label", return_value="image"),
            mock.patch.object(app, "is_self_message_event", return_value=False),
            mock.patch.object(app, "event_account_id", return_value="account-1"),
            mock.patch.object(app, "event_client_id", return_value=7),
            mock.patch.object(app, "conversation_display_name", return_value="merchant"),
            mock.patch.object(app, "conversation_type", return_value="private"),
            mock.patch.object(app, "is_private_chat", return_value=False),
            mock.patch.object(app, "message_id", return_value="message-1"),
            mock.patch.object(app, "close_superseded_private_conversations"),
            mock.patch.object(app, "schedule_message_image_persist")
        )
        with mock.patch.dict(app.CONFIG, {"image_recognition_enabled": True}), patches[0], patches[1], patches[2], patches[3], patches[4], patches[5], patches[6], patches[7], patches[8], patches[9], patches[10], patches[11], patches[12] as schedule:
            app.record_message(event)
        schedule.assert_called_once_with("message-1")

    def test_inbound_image_persistence_writes_date_partitioned_file(self):
        raw = b"\x89PNG\r\n\x1a\nimage"
        with tempfile.TemporaryDirectory() as temp_dir:
            db_path = self._persist_fixture(temp_dir)
            with mock.patch.object(app, "DB_PATH", db_path), mock.patch.object(app, "local_media_directory", return_value=Path(temp_dir) / "media"), mock.patch.object(app, "now_ts", return_value=1700000000), mock.patch.object(app, "fetch_message_media", return_value={"ok": True, "content": raw, "content_type": "image/png", "source_variant": "original", "original_verified": True}) as fetch:
                first = app.persist_message_image("message-1")
                second = app.persist_message_image("message-1")
            self.assertTrue(first["ok"])
            self.assertTrue(second["ok"])
            self.assertEqual("completed", first["download_status"])
            fetch.assert_called_once()
            fetch.assert_called_once_with("message-1", variant="origin", require_original=True)
            self.assertEqual(Path(temp_dir) / "media" / "images" / "2023-11-15" / "message-1.png", Path(first["file_path"]))
            self.assertEqual(raw, Path(first["file_path"]).read_bytes())
            with closing(sqlite3.connect(db_path)) as conn:
                row = conn.execute("SELECT file_path, download_status, source_variant, original_status FROM media_files WHERE message_id=?", ("message-1",)).fetchone()
            self.assertEqual((first["file_path"], "completed", "original", "verified"), row)

    def test_image_persistence_retries_after_failed_download(self):
        raw = b"\x89PNG\r\n\x1a\nimage"
        with tempfile.TemporaryDirectory() as temp_dir:
            db_path = self._persist_fixture(temp_dir)
            with mock.patch.object(app, "DB_PATH", db_path), mock.patch.object(app, "local_media_directory", return_value=Path(temp_dir) / "media"), mock.patch.object(app, "fetch_message_media", side_effect=[RuntimeError("temporary failure"), {"ok": True, "content": raw, "content_type": "image/png", "source_variant": "original", "original_verified": True}]) as fetch:
                failed = app.persist_message_image("message-1")
                repeated = app.persist_message_image("message-1")
            self.assertFalse(failed["ok"])
            self.assertTrue(repeated["ok"])
            self.assertEqual("retrying", failed["original_status"])
            self.assertEqual(2, fetch.call_count)

    def test_original_failure_is_persisted_until_large_retry_cap(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            db_path = self._persist_fixture(temp_dir)
            with mock.patch.object(app, "DB_PATH", db_path), mock.patch.dict(
                app.CONFIG,
                {"original_image_max_attempts": 1000},
            ), mock.patch.object(
                app,
                "fetch_message_media",
                return_value={"ok": False, "error": "original_temporarily_unavailable"},
            ):
                result = app.persist_message_image("message-1")

            self.assertFalse(result["ok"])
            self.assertEqual("retrying", result["original_status"])
            self.assertEqual(1, result["attempt_count"])
            self.assertEqual(1000, result["max_attempts"])
            with closing(sqlite3.connect(db_path)) as conn:
                row = conn.execute(
                    "SELECT download_status, original_status, original_attempt_count, original_error "
                    "FROM media_files WHERE message_id=?",
                    ("message-1",),
                ).fetchone()
            self.assertEqual(("retrying", "retrying", 1, "original_temporarily_unavailable"), row)

    def test_retry_scheduler_skips_rows_at_attempt_cap(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            db_path = self._persist_fixture(temp_dir)
            with closing(sqlite3.connect(db_path)) as conn:
                conn.execute(
                    "INSERT INTO media_files (message_id, conversation_id, media_type, download_status, "
                    "original_status, original_attempt_count, original_updated_at, created_at, updated_at) "
                    "VALUES (?, ?, 'image', 'retrying', 'failed', 1000, 1, 1, 1)",
                    ("message-1", "conversation-1"),
                )
                conn.commit()
            with mock.patch.object(app, "DB_PATH", db_path), mock.patch.dict(
                app.CONFIG,
                {"original_image_max_attempts": 1000},
            ), mock.patch.object(app, "schedule_message_image_persist") as schedule:
                scheduled = app.schedule_pending_image_persists()

            self.assertEqual(0, scheduled)
            schedule.assert_not_called()

    def test_retry_scheduler_upgrades_legacy_completed_file(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            db_path = self._persist_fixture(temp_dir)
            legacy_path = Path(temp_dir) / "legacy-thumbnail.jpg"
            legacy_path.write_bytes(b"legacy")
            with closing(sqlite3.connect(db_path)) as conn:
                conn.execute(
                    "INSERT INTO media_files (message_id, conversation_id, media_type, file_path, "
                    "download_status, created_at, updated_at) VALUES (?, ?, 'image', ?, 'completed', 1, 1)",
                    ("message-1", "conversation-1", str(legacy_path)),
                )
                conn.commit()
            with mock.patch.object(app, "DB_PATH", db_path), mock.patch.object(
                app, "schedule_message_image_persist", return_value=True
            ) as schedule:
                scheduled = app.schedule_pending_image_persists()

            self.assertEqual(1, scheduled)
            schedule.assert_called_once_with("message-1")

    def test_original_retry_delay_uses_capped_exponential_backoff(self):
        with mock.patch.dict(
            app.CONFIG,
            {"original_image_retry_base_seconds": 30, "original_image_retry_max_seconds": 900},
        ):
            self.assertEqual(30, app.original_image_retry_delay_seconds(1))
            self.assertEqual(60, app.original_image_retry_delay_seconds(2))
            self.assertEqual(900, app.original_image_retry_delay_seconds(6))
            self.assertEqual(900, app.original_image_retry_delay_seconds(1000))

    def test_export_contains_local_image_columns(self):
        raw = b"\x89PNG\r\n\x1a\nimage"
        with tempfile.TemporaryDirectory() as temp_dir:
            db_path = self._persist_fixture(temp_dir)
            with mock.patch.object(app, "DB_PATH", db_path), mock.patch.object(app, "local_media_directory", return_value=Path(temp_dir) / "media"):
                media_dir = Path(temp_dir) / "media" / "images" / "2023-11"
                media_dir.mkdir(parents=True)
                media_path = media_dir / "message-1.png"
                media_path.write_bytes(raw)
                with closing(sqlite3.connect(db_path)) as conn:
                    conn.execute(
                        "INSERT INTO media_files (message_id, conversation_id, media_type, file_name, file_path, file_size, sha256, download_status, created_at, updated_at) VALUES (?, ?, 'image', ?, ?, ?, ?, 'completed', 1, 1)",
                        ("message-1", "conversation-1", media_path.name, str(media_path), len(raw), __import__('hashlib').sha256(raw).hexdigest()),
                    )
                    conn.commit()
                csv_bytes = app.recent_chat_export_csv([{"message_id": "message-1", "content_type": 101, "message_type": "image", "received_at_text": "2026-01-01", "conversation_id": "c-1"}])
        text = csv_bytes.decode("utf-8-sig")
        self.assertIn("图片本地链接", text)
        self.assertIn(media_path.resolve().as_uri(), text)

    def test_export_does_not_download_pending_images(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            db_path = self._persist_fixture(temp_dir)
            with mock.patch.object(app, "DB_PATH", db_path), mock.patch.object(app, "persist_message_image", side_effect=AssertionError("export must not download")):
                csv_bytes = app.recent_chat_export_csv([{"message_id": "message-1", "content_type": 101, "message_type": "image"}], persist_images=False)
                xlsx_bytes = app.recent_chat_export_xlsx([{"message_id": "message-1", "content_type": 101, "message_type": "image"}], persist_images=False)
        self.assertIn("pending", csv_bytes.decode("utf-8-sig"))
        self.assertTrue(xlsx_bytes.startswith(b"PK"))


if __name__ == "__main__":
    unittest.main()
