"""Who can see a telescope on the Interface page: its owner, people it's shared
with, someone whose booking covers now, and admins. Nobody else learns that it
exists, and only the owner and admins see its IP address."""
import unittest
from datetime import datetime, timedelta

from harness import app, db, make_user, make_telescope, make_booking, login, select

from models.telescope_share import TelescopeShare

NAME = "visibility-scope"
IP = "198.51.100.7"


def now():
    return datetime.utcnow()


class Visibility(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ctx = app.app_context()
        cls.ctx.push()
        cls.owner = make_user("vis_owner")
        cls.friend = make_user("vis_friend")
        cls.booker = make_user("vis_booker")
        cls.late = make_user("vis_late")
        cls.early = make_user("vis_early")
        cls.pending = make_user("vis_pending")
        cls.stranger = make_user("vis_stranger")
        cls.limited = make_user("vis_limited", "Limited")
        cls.demo = make_user("vis_demo", "Demo")
        cls.admin = make_user("vis_admin", "Administrator")
        cls.scope = make_telescope(NAME, owner=cls.owner)
        cls.scope.ip_address = IP
        db.session.add(TelescopeShare(telescope_id=cls.scope.id, user_id=cls.friend.id,
                                      granted_by_user_id=cls.owner.id))
        db.session.commit()
        hour = timedelta(hours=1)
        make_booking(cls.scope, cls.booker, now() - hour, now() + hour)
        make_booking(cls.scope, cls.late, now() - 3 * hour, now() - 2 * hour)
        make_booking(cls.scope, cls.early, now() + 2 * hour, now() + 3 * hour)
        make_booking(cls.scope, cls.pending, now() - hour, now() + hour, status="pending")
        cls.allowed = (cls.owner, cls.friend, cls.booker, cls.admin)
        cls.refused = (cls.stranger, cls.limited, cls.demo, cls.late, cls.early, cls.pending)

    @classmethod
    def tearDownClass(cls):
        cls.ctx.pop()

    def as_user(self, user):
        c = app.test_client()
        if user:
            login(c, user)
        return c

    def listed(self, user):
        r = self.as_user(user).get("/interface/get_telescopes")
        self.assertEqual(r.status_code, 200)
        return {t["telescope_id"]: t for t in r.get_json()["telescopes"]}

    def test_list_needs_login(self):
        r = self.as_user(None).get("/interface/get_telescopes")
        self.assertEqual(r.status_code, 401)
        self.assertNotIn("telescopes", r.get_json())

    def test_list_shows_only_usable_telescopes(self):
        for user in self.allowed:
            with self.subTest(user.username):
                self.assertIn(NAME, self.listed(user))
        for user in self.refused:
            with self.subTest(user.username):
                self.assertEqual(self.listed(user), {})

    def test_select(self):
        for user in self.allowed:
            with self.subTest(user.username):
                c = self.as_user(user)
                r = c.post("/interface/select_telescope", json={"telescope_id": NAME})
                self.assertEqual((r.status_code, r.get_json()["status"]), (200, "success"))
                self.assertTrue(r.get_json()["access"]["control"])
                self.assertEqual(c.get("/interface/get_selected_telescope").get_json()["telescope"]["telescope_id"], NAME)

    def test_refused_select_looks_like_a_missing_telescope(self):
        for user in self.refused:
            with self.subTest(user.username):
                c = self.as_user(user)
                hidden = c.post("/interface/select_telescope", json={"telescope_id": NAME})
                missing = c.post("/interface/select_telescope", json={"telescope_id": "no-such-scope"})
                self.assertEqual(hidden.status_code, 404)
                self.assertEqual((hidden.status_code, hidden.get_json()), (missing.status_code, missing.get_json()))
                with c.session_transaction() as sess:
                    self.assertNotIn("selected_telescope", sess)

    def test_ip_address_is_for_the_owner_and_admins(self):
        for user, sees_ip in ((self.owner, True), (self.admin, True), (self.friend, False), (self.booker, False)):
            with self.subTest(user.username):
                c = self.as_user(user)
                replies = [c.get("/interface/get_telescopes"),
                           c.post("/interface/select_telescope", json={"telescope_id": NAME}),
                           c.get("/interface/get_selected_telescope")]
                for r in replies:
                    self.assertEqual(IP in r.get_data(as_text=True), sees_ip, r.request.path)
                with c.session_transaction() as sess:  # the session cookie can be read by its holder
                    self.assertNotIn("ip_address", sess["selected_telescope"])

    def test_earlier_selection_is_dropped_without_access(self):
        c = self.as_user(self.late)
        with c.session_transaction() as sess:  # as sessions were saved before
            sess["selected_telescope"] = {"telescope_id": NAME, "ip_address": IP}
        r = c.get("/interface/get_selected_telescope")
        self.assertIsNone(r.get_json()["telescope"])
        self.assertNotIn(IP, r.get_data(as_text=True))

    def test_a_strangers_requests_are_all_refused(self):
        # What the Interface page asks for once a telescope is selected
        gets = ("telescope_status", "get_camera_choices", "capture/history", "api/latest_captures", "api/sky",
                "api/targets", "liveview_ticket", "telescope_settings/data")
        posts = (("start_live_view", {}), ("command", {"action": "mount_status"}),
                 ("command", {"action": "get_dead_zones"}))
        for user, code in ((None, 401), (self.stranger, 403), (self.limited, 403), (self.demo, 403)):
            c = self.as_user(user)
            select(c, NAME)
            for path in gets:
                with self.subTest(path, user=user and user.username):
                    self.assertEqual(c.get(f"/interface/{path}?telescope_id={NAME}").status_code, code)
            for path, body in posts:
                with self.subTest(path, user=user and user.username):
                    self.assertEqual(c.post(f"/interface/{path}", json={**body, "telescope_id": NAME}).status_code, code)


if __name__ == "__main__":
    unittest.main()
