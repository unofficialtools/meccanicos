"""mos-install's checks without a VM: python3 -m unittest discover -s tests -p test_install.py"""
import contextlib
import importlib.util
import io
import json
import os
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, os.path.join(ROOT, "scripts", "lib"))
os.environ["MECCANICOS_INSTALL_TEST"] = "1"
spec = importlib.util.spec_from_file_location("mos_install", os.path.join(ROOT, "scripts", "mos-install.py"))
mi = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mi)

DISKS = [("HARD DRIVE (/dev/vda)  51.5 GB  disk", "/dev/vda", 51539607552, "")]
GOOD = {"fullname": "Test User", "username": "tester", "password": "user-pass-1", "hostname": "testbox",
        "luks_password": "luks-test-pass-sixteen", "disk": "/dev/vda", "wifi": "", "wifi_security": "",
        "wifi_password": ""}


def fake_run(outputs):
    """subprocess.run answering by the command's first two words."""
    def run(cmd, **k):
        return SimpleNamespace(stdout=outputs.get(" ".join(cmd[:2]), ""), returncode=0)
    return run


class BootDisk(unittest.TestCase):
    def test_ventoy_is_followed_to_the_disk(self):
        out = {"findmnt -n": "/dev/mapper/ventoy\n",
               "lsblk -nspo": "/dev/mapper/ventoy dm\n/dev/sda1  part\n/dev/sda   disk\n"}
        with patch.object(mi.subprocess, "run", fake_run(out)):
            self.assertEqual(mi.boot_disk(), "/dev/sda")

    def test_a_plain_stick(self):
        out = {"findmnt -n": "/dev/sdb1\n", "lsblk -nspo": "/dev/sdb1 part\n/dev/sdb  disk\n"}
        with patch.object(mi.subprocess, "run", fake_run(out)):
            self.assertEqual(mi.boot_disk(), "/dev/sdb")


class Config(unittest.TestCase):
    def main(self, answers, stdin="yes\n"):
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as fh:
            json.dump(answers, fh)
        out = io.StringIO()
        with patch.object(sys, "argv", ["mos-install", "--config", fh.name]), \
                patch.object(sys, "stdin", io.StringIO(stdin)), patch.object(mi, "list_disks", return_value=DISKS), \
                patch.object(mi, "install") as install, contextlib.redirect_stdout(out):
            code = mi.main()
        os.unlink(fh.name)
        return code, install.called, out.getvalue()

    def test_good_answers_install(self):
        code, installed, _ = self.main(GOOD)
        self.assertEqual((code, installed), (0, True))

    def test_answers_are_checked_like_the_form(self):
        for bad in ({"username": "Bad Name"}, {"password": ""}, {"luks_password": "x"}, {"username": "x; rm -rf /"}):
            with self.subTest(bad=bad):
                code, installed, _ = self.main({**GOOD, **bad})
                self.assertEqual((code, installed), (1, False))

    def test_no_line_breaks(self):
        # chpasswd reads "user:password" lines: this one would set root's password too.
        for k in ("password", "luks_password", "wifi", "wifi_password", "fullname"):
            with self.subTest(k=k):
                code, installed, out = self.main({**GOOD, k: "a-long-enough-one\nroot:pwned"})
                self.assertEqual((code, installed), (1, False))
                self.assertIn("no line breaks", out)

    def test_only_a_disk_that_may_be_erased(self):
        code, installed, out = self.main({**GOOD, "disk": "/dev/sda"})
        self.assertEqual((code, installed), (1, False))
        self.assertIn("can't be erased", out)
        self.assertIn("/dev/vda", out)

    def test_not_text(self):
        code, installed, _ = self.main({**GOOD, "password": 12345678})
        self.assertEqual((code, installed), (1, False))


class Bundle(unittest.TestCase):
    CONF = {"version": 3, "organization": "Example Corp", "hostname": "ws1", "profile": "office", "server": "hq:22",
            "server_host_key": "ssh-ed25519 AAAA"}

    def load(self, admin="age1" + "q" * 58, **changed):
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, "corporate.config"), "w") as fh:
                fh.writelines(f"{k} = {json.dumps(v)}\n" for k, v in {**self.CONF, **changed}.items())
                fh.write('[unlock]\nmethod = "fido2"\n')
            for name, text in (("enroll.key", "k"), ("admins.txt", admin)):
                with open(os.path.join(d, name), "w") as fh:
                    fh.write(text + "\n")
            return mi.load_bundle(d)

    def test_good(self):
        self.assertEqual(self.load()["hostname"], "ws1")

    def test_nothing_that_could_leave_its_line(self):
        for bad in ({"organization": "X\n  security.sudo.enable = false;"}, {"profile": "a\nb"},
                    {"server": "-oProxyCommand=x"}, {"organization": ["X"]}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.load(**bad)

    def test_a_bad_admin_key_is_found_before_erasing(self):
        with self.assertRaises(ValueError):
            self.load(admin="age1short")


class Private(unittest.TestCase):
    def test_links_are_replaced_not_followed(self):
        with tempfile.TemporaryDirectory() as d:
            other, log = os.path.join(d, "other"), os.path.join(d, "log")
            with open(other, "w") as fh:
                fh.write("mine")
            os.symlink(other, log)
            with patch.object(mi, "LOG", log):
                with self.assertRaises(OSError):
                    mi.open_log()
                mi.create_private(log, "")
                with mi.open_log() as fh:
                    fh.write("x")
            self.assertEqual(os.stat(log).st_mode & 0o777, 0o600)
            with open(other) as fh:
                self.assertEqual(fh.read(), "mine")


class Erase(unittest.TestCase):
    def test_the_disk_is_checked_again_before_erasing(self):
        with patch.object(mi, "list_disks", return_value=[]), patch.object(mi, "run") as run:
            with self.assertRaises(RuntimeError) as e:
                mi.partition_disk("/dev/vda")
        self.assertIn("Nothing was erased", str(e.exception))
        run.assert_not_called()

    def test_the_username_is_quoted(self):
        cmds = []
        with patch.object(mi, "enter", side_effect=lambda c, input=None: cmds.append(c)), \
                contextlib.redirect_stdout(io.StringIO()):
            mi.create_user({**GOOD, "username": "a'b"})
        self.assertIn("'a'\"'\"'b'", cmds[0])


class Preflight(unittest.TestCase):
    def bundle(self, method):
        return {"server": "hq", "server_host_key": "ssh-ed25519 AAAA", "unlock": {"method": method}}

    def test_the_stick_must_take_the_recovery_key(self):
        with tempfile.TemporaryDirectory() as d:
            os.chmod(d, 0o500)
            try:
                if os.access(d, os.W_OK):
                    self.skipTest("running as root")
                with self.assertRaises(RuntimeError) as e, contextlib.redirect_stdout(io.StringIO()):
                    mi.preflight(self.bundle("fido2"), d)
                self.assertIn("Nothing was erased", str(e.exception))
            finally:
                os.chmod(d, 0o700)

    def test_tpm_needed_for_the_pin(self):
        with tempfile.TemporaryDirectory() as d, patch.object(mi, "TEST", False), \
                patch.object(mi.shutil, "which", return_value="/bin/x"), \
                patch.object(mi.os.path, "exists", return_value=False):
            with self.assertRaises(RuntimeError) as e:
                mi.preflight(self.bundle("tpm-pin"), d)
        self.assertIn("TPM", str(e.exception))



class PostQuantumAdminKeys(unittest.TestCase):
    CLASSIC = "age1" + "q" * 58
    PQ = "age1pq1" + "q" * 1900

    def keys(self, *lines):
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, "admins.txt"), "w") as fh:
                fh.write("\n".join(lines) + "\n")
            return mi.admin_keys(d)

    def test_one_kind_of_key(self):
        self.assertEqual(self.keys(self.PQ, self.PQ), [self.PQ, self.PQ])
        self.assertEqual(self.keys(self.CLASSIC), [self.CLASSIC])

    def test_both_kinds_the_classic_ones(self):
        # age refuses to mix them; the classic ones are what an older mos-fleet wrote
        self.assertEqual(self.keys(self.PQ, self.CLASSIC), [self.CLASSIC])


if __name__ == "__main__":
    unittest.main()
