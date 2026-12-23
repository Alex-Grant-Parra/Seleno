"""The 'security' logger goes to the security_logs table (models.logging.SecurityLogDBHandler)."""
import json
import logging
import unittest

from harness import app, db

from flask import Flask  # noqa: F401
from models.logging import SecurityLog, SecurityLogDBHandler, install_security_log_handler

with app.app_context():
    db.create_all()


@app.route("/_seclog_probe", methods=["POST"])
def _seclog_probe():
    logging.getLogger("security").info(json.dumps({"event": "login_success", "user_id": 42}))
    # The request's own session must be left alone: nothing pending is committed
    return "ok"


class SecurityLogHandlerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ctx = app.app_context()
        cls.ctx.push()
        cls.handler = install_security_log_handler(app)

    @classmethod
    def tearDownClass(cls):
        logging.getLogger("security").removeHandler(cls.handler)
        cls.ctx.pop()

    def rows(self):
        self.handler.flush()
        db.session.expire_all()
        return SecurityLog.query.order_by(SecurityLog.created_at, SecurityLog.id).all()

    def setUp(self):
        self.handler.flush()
        SecurityLog.query.delete()
        db.session.commit()

    def test_installs_once(self):
        self.assertIs(install_security_log_handler(app), self.handler)
        handlers = [h for h in logging.getLogger("security").handlers if isinstance(h, SecurityLogDBHandler)]
        self.assertEqual(len(handlers), 1)

    def test_request_details_are_added(self):
        c = app.test_client()
        c.post("/_seclog_probe", headers={"User-Agent": "ProbeBrowser"}, environ_base={"REMOTE_ADDR": "203.0.113.7"})
        (row,) = self.rows()
        self.assertEqual(row.event_type, "login_success")
        self.assertEqual(row.client_ip, "203.0.113.7")
        self.assertEqual((row.method, row.path, row.user_agent), ("POST", "/_seclog_probe", "ProbeBrowser"))
        self.assertEqual(json.loads(row.payload_json)["user_id"], 42)

    def test_plain_lines_children_and_already_saved(self):
        sec = logging.getLogger("security")
        sec.info("trusted_device_check: user_id=%s, x", 3)
        sec.info("saved elsewhere", extra={"security_db_saved": True})
        logging.getLogger("security.ip_blacklist").info("Fetching IPs from somewhere")
        logging.getLogger("security.ip_blacklist").warning("blacklist source down")
        try:
            raise ValueError("boom")
        except ValueError:
            sec.exception("Failed to load security logs")
        rows = self.rows()
        self.assertEqual([r.message.splitlines()[0] for r in rows],
                         ["trusted_device_check: user_id=3, x", "blacklist source down", "Failed to load security logs"])
        self.assertEqual([r.level for r in rows], ["INFO", "WARNING", "ERROR"])
        self.assertIn("ValueError: boom", rows[2].message)
        self.assertIsNone(rows[0].client_ip)   # no request: no address

    def test_background_thread_writes(self):
        import time
        logging.getLogger("security").info(json.dumps({"event": "logout", "user_id": "9"}))
        deadline = time.time() + 5
        while time.time() < deadline:
            db.session.expire_all()
            if SecurityLog.query.filter_by(event_type="logout").count():
                break
            time.sleep(0.05)
        self.assertEqual(SecurityLog.query.filter_by(event_type="logout").count(), 1)


if __name__ == "__main__":
    unittest.main()
