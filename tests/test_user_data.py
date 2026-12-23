"""The admin's User Data page: everything held on one user, and its exports."""
import importlib
import io
import json
import os
import unittest
import zipfile
from datetime import datetime, timedelta

from harness import PHOTOS, REPO, app, db, make_booking, make_telescope, make_user, login

from flask_wtf import CSRFProtect

app.config["WTF_CSRF_ENABLED"] = False
if "csrf" not in app.extensions:
    CSRFProtect(app)   # for csrf_token() in the templates

# base.html links to pages all over the site, so every blueprint has to exist
for _name in sorted(os.listdir(os.path.join(REPO, "controllers"))):
    if _name.endswith(".py") and _name != "__init__.py":
        _module = importlib.import_module(f"controllers.{_name[:-3]}")
        _bp = getattr(_module, f"{_name[:-3]}_bp", None)
        if _bp is not None and _bp.name not in app.blueprints:
            app.register_blueprint(_bp)
from models.user import user_bp  # noqa: E402
if user_bp.name not in app.blueprints:
    app.register_blueprint(user_bp)
import models.trusted_device, models.client_release, models.contact, models.contact_thread  # noqa: E402,F401

import app.user_data as user_data  # noqa: E402
from models.contact import ContactMessage  # noqa: E402
from models.contact_thread import ContactMessageEntry  # noqa: E402
from models.logging import SecurityLog  # noqa: E402
from models.trusted_device import TrustedDevice  # noqa: E402

user_data.CAMERA_PHOTOS_DIR = PHOTOS

with app.app_context():
    db.create_all()


class UserDataTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ctx = app.app_context()
        cls.ctx.push()
        cls.admin = make_user("ud_admin", "Administrator")
        cls.alice = make_user("ud_alice")
        cls.bob = make_user("ud_bob")
        cls.alice.totp_secret = "supersecret"
        scope = make_telescope("ud-scope", owner=cls.alice, token="tok-ud-scope-abcdef")
        now = datetime.utcnow()
        make_booking(scope, cls.bob, now, now + timedelta(hours=1))   # Bob books Alice's telescope
        db.session.add(TrustedDevice(user_id=cls.alice.id, device_fingerprint="f" * 64, device_name="Laptop",
                                     expires_at=now + timedelta(days=30)))
        # A message sent while logged out, then answered by the admin
        msg = ContactMessage(user_id=None, email="UD_alice@example.test", message_type="general",
                             message="hello")
        db.session.add(msg)
        db.session.flush()
        db.session.add(ContactMessageEntry(contact_id=msg.id, author="admin", user_id=cls.admin.id, body="hi back"))
        # Someone else's message
        db.session.add(ContactMessage(user_id=None, email="x@example.test", message_type="general",
                                      message="not alice"))
        db.session.add(SecurityLog(level="INFO", client_ip="10.0.0.9",
                                   message=json.dumps({"event": "login_success", "user_id": cls.alice.id})))
        db.session.add(SecurityLog(level="INFO", message=json.dumps({"event": "login_failed", "username": "ud_alice"})))
        db.session.add(SecurityLog(level="INFO", message=f"trusted_device_check: user_id={cls.alice.id}1, x"))
        db.session.commit()
        os.makedirs(os.path.join(PHOTOS, str(cls.alice.id), ".thumbs"), exist_ok=True)
        with open(os.path.join(PHOTOS, str(cls.alice.id), "a.jpg"), "wb") as f:
            f.write(b"jpegdata")
        with open(os.path.join(PHOTOS, str(cls.alice.id), ".thumbs", "a.jpg"), "wb") as f:
            f.write(b"t")

    @classmethod
    def tearDownClass(cls):
        cls.ctx.pop()

    def client(self, user):
        c = app.test_client()
        login(c, user)
        return c

    def test_collects_everything_and_redacts_secrets(self):
        data = user_data.collect_user_data(self.alice)
        tables = {s["table"]: s for s in data["sections"]}
        self.assertEqual(data["user"]["password"], user_data.REDACTED)
        self.assertEqual(data["user"]["totp_secret"], user_data.REDACTED)
        self.assertEqual(data["user"]["email"], "ud_alice@example.test")
        scope = tables["telescopes"]["rows"][0]
        self.assertEqual(scope["token_hash"], user_data.REDACTED)
        self.assertEqual(scope["_matched_on"], ["user_id"])
        self.assertEqual(tables["telescope_bookings"]["rows"][0]["_matched_on"], ["owner_user_id"])
        self.assertEqual(tables["trusted_device"]["rows"][0]["device_fingerprint"], user_data.REDACTED)
        # Matched by email (case-insensitive) despite no account link, with the reply that hangs off it
        self.assertEqual([r["message"] for r in tables["contact_message"]["rows"]], ["hello"])
        self.assertEqual(tables["contact_message"]["rows"][0]["_matched_on"], ["email"])
        self.assertEqual([r["body"] for r in tables["contact_message_entry"]["rows"]], ["hi back"])
        # Log lines with her id or username, not ones for user id 21 when she is 2
        summaries = [e["summary"] for e in data["security_events"]]
        self.assertEqual(len(summaries), 2, summaries)
        self.assertEqual([ip["ip"] for ip in data["ip_addresses"]], ["10.0.0.9"])
        self.assertEqual(sorted(f["arcname"] for f in data["files"]),
                         ["camera_photos/.thumbs/a.jpg", "camera_photos/a.jpg"])
        self.assertNotIn("supersecret", user_data.export_json(data))

    def test_page_and_exports(self):
        c = self.client(self.admin)
        r = c.get(f"/admin/user-data?user_id={self.alice.id}")
        self.assertEqual(r.status_code, 200)
        self.assertIn(b"ud-scope", r.data)
        self.assertEqual(c.get("/admin/user-data").status_code, 200)

        r = c.get(f"/admin/user-data/{self.alice.id}/export?format=json")
        self.assertEqual(r.status_code, 200)
        self.assertIn("attachment", r.headers["Content-Disposition"])
        self.assertNotIn("_file_paths", r.get_json())

        r = c.get(f"/admin/user-data/{self.alice.id}/export?format=zip")
        names = zipfile.ZipFile(io.BytesIO(r.data)).namelist()
        self.assertIn("data.json", names)
        self.assertIn("tables/telescopes.csv", names)
        self.assertFalse(any(n.startswith("files/") for n in names))

        r = c.get(f"/admin/user-data/{self.alice.id}/export?format=zip_files")
        z = zipfile.ZipFile(io.BytesIO(r.data))
        self.assertEqual(z.read("files/camera_photos/a.jpg"), b"jpegdata")
        r.close()

    def test_sign_ins_record_the_address(self):
        from models.user import UserSignIn
        from utility.hash import hash_password
        carol = make_user("ud_carol")
        carol.password = hash_password("right-password")
        carol.two_fa_enabled = False   # password alone signs in, no email
        db.session.commit()
        c = app.test_client()
        headers = {"User-Agent": "TestBrowser/1.0"}
        c.post("/login", data={"username": "ud_carol", "password": "wrong"}, headers=headers)
        c.post("/login", data={"username": "ud_carol", "password": "right-password"}, headers=headers)
        c.post("/login", data={"username": "nobody_here", "password": "x"}, headers=headers)
        rows = UserSignIn.query.filter_by(user_id=carol.id).order_by(UserSignIn.id).all()
        self.assertEqual([(r.method, r.success) for r in rows], [("wrong_password", False), ("password", True)])
        self.assertEqual({r.ip_address for r in rows}, {"127.0.0.1"})
        self.assertEqual(rows[0].user_agent, "TestBrowser/1.0")

        data = user_data.collect_user_data(carol)
        self.assertNotIn("user_sign_ins", [s["table"] for s in data["sections"]])
        self.assertEqual(len(data["sign_ins"]), 2)
        self.assertEqual(data["ip_addresses"][0]["ip"], "127.0.0.1")
        self.assertEqual((data["ip_addresses"][0]["sign_ins"], data["ip_addresses"][0]["failed"]), (1, 1))
        r = self.client(self.admin).get(f"/admin/user-data?user_id={carol.id}")
        self.assertIn(b"127.0.0.1", r.data)
        self.assertIn(b"TestBrowser/1.0", r.data)

    def test_admins_only(self):
        c = self.client(self.bob)
        self.assertNotEqual(c.get(f"/admin/user-data?user_id={self.alice.id}").status_code, 200)
        r = c.get(f"/admin/user-data/{self.alice.id}/export?format=json")
        self.assertNotEqual(r.status_code, 200)
        self.assertNotIn(b"ud_alice@example.test", r.data)


if __name__ == "__main__":
    unittest.main()
