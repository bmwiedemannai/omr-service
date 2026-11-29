"""Users of the service: the [users] section and the users file."""
import os
import stat
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from omrsvc import server  # noqa: E402
from omrsvc.config import Config  # noqa: E402


class Users(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.conf = os.path.join(self.tmp.name, "omr-service.conf")
        self.users = os.path.join(self.tmp.name, "state", "users")

    def write(self, text):
        with open(self.conf, "w", encoding="utf-8") as f:
            f.write(text)

    def test_without_any_user_the_service_does_not_start(self):
        self.write("[server]\n")
        with self.assertRaisesRegex(ValueError, "refuses to run without a token"):
            Config(self.conf)
        self.write(f"[server]\nusers_file = {self.users}\n")
        with self.assertRaisesRegex(ValueError, "--new-token"):
            Config(self.conf)

    def test_a_new_token_is_kept_in_the_users_file_and_works_without_a_restart(self):
        self.write(f"[server]\nusers_file = {self.users}\n[users]\nme = fixed-token-0123456789\n")
        running = Config(self.conf)
        self.assertEqual(running.users, {"fixed-token-0123456789": "me"})
        token = Config(self.conf, need_users=False).new_token("anna")
        self.assertGreaterEqual(len(token), 24)
        self.assertEqual(stat.S_IMODE(os.stat(self.users).st_mode), 0o600)
        self.assertEqual(running.users, {"fixed-token-0123456789": "me", token: "anna"})
        with self.assertRaisesRegex(ValueError, "already"):
            running.new_token("anna")
        with self.assertRaisesRegex(ValueError, "user name"):
            running.new_token("an na")
        # a line that is no user, and a token that is too short, are passed over
        with open(self.users, "a", encoding="utf-8") as f:
            f.write("# a note\nshort = abc\n")
        self.assertEqual(sorted(running.users.values()), ["anna", "me"])
        os.remove(self.users)
        self.assertEqual(running.users, {"fixed-token-0123456789": "me"})

    def test_the_command_prints_the_token_and_needs_a_users_file(self):
        import contextlib
        import io
        self.write(f"[server]\nusers_file = {self.users}\n")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(server.main(["-c", self.conf, "--new-token", "admin"]), 0)
        self.assertEqual(Config(self.conf).users, {out.getvalue().strip(): "admin"})
        self.write("[server]\n")
        with self.assertRaises(SystemExit) as stop, contextlib.redirect_stdout(io.StringIO()):
            server.main(["-c", self.conf, "--new-token", "admin"])
        self.assertIn("users_file", str(stop.exception))


if __name__ == "__main__":
    unittest.main()
