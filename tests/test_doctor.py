"""mos-doctor without a VM: python3 -m unittest discover -s tests -p test_doctor.py"""
import io
import os
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts", "mos"))
import common as c
import doctor as d


class Doctor(unittest.TestCase):
    def test_a_failing_check_is_a_problem(self):
        with patch.dict(d.AREAS, {"network": lambda _: 1 / 0}):
            found = d.run_checks(["network"])
        self.assertIn("could not check", found[0].what)
        self.assertIsNone(c.TRACE)

    def test_a_missing_program_is_an_incomplete_check(self):
        def check(_):
            c.output("no-such-program-here")
            return []
        with patch.dict(d.AREAS, {"network": check}):
            found = d.run_checks(["network"])
        self.assertIn("no-such-program-here", found[0].what)
        self.assertEqual(d.RAN["network"][0][1], 127)

    def test_without_a_terminal_nothing_is_fixed(self):
        done = []
        p = d.Problem("disk", "broken", lambda: done.append(1), "repair")
        with patch.object(sys.stdin, "isatty", return_value=False):
            self.assertFalse(d.fix(p, False))
        self.assertEqual(done, [])

    def test_a_fix_is_checked_again(self):
        p = d.Problem("disk", "broken", lambda: None, "repair")
        with patch.object(c, "log"):
            with patch.object(d, "run_checks", return_value=[p]):
                self.assertFalse(d.fix(p, True))
            with patch.object(d, "run_checks", return_value=[]):
                self.assertTrue(d.fix(p, True))

    def test_fix_exit_code(self):
        p = d.Problem("disk", "broken", advice="delete things")
        with patch.dict(d.AREAS, {"disk": lambda _: [p]}):
            self.assertEqual(d.main(["disk", "--fix"]), 1)
        with patch.dict(d.AREAS, {"disk": lambda _: []}):
            self.assertEqual(d.main(["disk", "--fix"]), 0)

    def test_reconnect_by_uuid(self):
        with patch.object(c, "output", return_value="abc"), patch.object(c, "run") as run:
            d.reconnect()
        self.assertEqual(run.call_args_list[1].args, ("nmcli", "connection", "up", "uuid", "abc"))



def jwe(header):
    import base64
    import json
    h = base64.urlsafe_b64encode(json.dumps(header).encode()).decode().rstrip("=")
    return f"{h}.x.y.z.w"


def sss(t, *pins):
    return jwe({"alg": "dir", "clevis": {"pin": "sss", "sss": {"t": t, "jwe": [jwe({"clevis": {"pin": p}}) for p in pins]}}})


class PostQuantum(unittest.TestCase):
    def test_tang_alone_is_not_post_quantum(self):
        self.assertTrue(d.tang_alone(sss(1, "tang")))
        self.assertTrue(d.tang_alone(jwe({"clevis": {"pin": "tang"}})))
        self.assertTrue(d.tang_alone(sss(1, "tang", "tpm2")))      # either one would do
        self.assertFalse(d.tang_alone(sss(2, "tang", "tpm2")))     # both are needed: what mos-install makes
        self.assertFalse(d.tang_alone(sss(1, "tpm2")))

    def test_sshd_key_exchanges(self):
        self.assertIsNone(d.sshd_kex("Port 22\nPasswordAuthentication no\n"))
        self.assertEqual(d.sshd_kex("KexAlgorithms mlkem768x25519-sha256,sntrup761x25519-sha512\n"),
                         ["mlkem768x25519-sha256", "sntrup761x25519-sha512"])

    def test_luks_key_size(self):
        dump = "Data segments:\n  0: crypt\n\tcipher: aes-xts-plain64\n\tsector: 4096 [bytes]\n" \
               "Keyslots:\n  0: luks2\n\tKey:        512 bits\n\tCipher key: 512 bits\n"
        self.assertEqual(d.luks_key_bits(dump), ("aes-xts-plain64", 512))

    def test_check_reports_classical_ssh_small_keys_and_tang_alone(self):
        dumps = {"/dev/a": "\tcipher: aes-xts-plain64\n\tCipher key: 256 bits\n",
                 "/dev/b": "\tcipher: aes-xts-plain64\n\tCipher key: 512 bits\n"}

        def output(*cmd, sudo=False):
            if cmd[0] == "lsblk":
                return "/dev/a crypto_LUKS\n/dev/b crypto_LUKS\n/dev/c ext4"
            if cmd[0] == "cryptsetup":
                return dumps[cmd[2]]
            if cmd[0] == "cat":
                return sss(1, "tang")
            return ""
        files = {"/etc/ssh/sshd_config": "KexAlgorithms mlkem768x25519-sha256,curve25519-sha256\n"}
        real_open = open
        with patch.object(c, "output", side_effect=output), patch.object(d, "openssl_version", return_value=(3, 5)), \
                patch("os.path.exists", side_effect=lambda p: p in files or p == d.FLEET_JWE), \
                patch("builtins.open", side_effect=lambda p, *a, **k: io.StringIO(files[p]) if p in files
                      else real_open(p, *a, **k)):
            found = [p.what for p in d.check_pq()]
        self.assertEqual(len(found), 3, found)
        self.assertIn("classical key exchanges", found[0])
        self.assertIn("/dev/a", found[1])
        self.assertIn("Tang server alone", found[2])

    def test_old_openssl(self):
        with patch.object(c, "output", return_value=""), patch("os.path.exists", return_value=False), \
                patch("os.path.isdir", return_value=False):
            for version, problems in (((3, 0), 1), ((3, 5), 0), ((4, 0), 0)):
                with patch.object(d, "openssl_version", return_value=version):
                    self.assertEqual(len(d.check_pq()), problems, version)
        self.assertEqual(len(d.openssl_version()), 2)

    def test_pq_is_an_area(self):
        self.assertIs(d.AREAS[d.ALIASES["quantum"]], d.check_pq)



class RecoveryKey(unittest.TestCase):
    @unittest.skipUnless(__import__("shutil").which("age") and __import__("shutil").which("age-keygen"), "needs age")
    def test_kind_of_key_read_from_the_header(self):
        import subprocess
        import tempfile
        with tempfile.TemporaryDirectory() as t:
            kinds = {}
            for pq in (False, True):
                subprocess.run(["age-keygen", f"-pq={str(pq).lower()}", "-o", f"{t}/k"], check=True, capture_output=True)
                r = subprocess.run(["age-keygen", "-y", f"{t}/k"], capture_output=True, text=True).stdout.strip()
                os.remove(f"{t}/k")
                enc = subprocess.run(["age", "-a", "-r", r], input="x", capture_output=True, text=True).stdout
                kinds[pq] = d.age_stanzas(enc)
        self.assertEqual(kinds, {False: ["X25519"], True: ["mlkem768x25519"]})

    def test_not_an_age_file(self):
        with self.assertRaises(ValueError):
            d.age_stanzas("eyJhbGciOi.x.y")

    def test_check_reports_a_classic_recovery_key(self):
        import base64

        def armor(kind):
            head = f"age-encryption.org/v1\n-> {kind} abc\nxyz\n--- mac\n".encode()
            return ("-----BEGIN AGE ENCRYPTED FILE-----\n" + base64.b64encode(head).decode()
                    + "\n-----END AGE ENCRYPTED FILE-----\n")
        for kind, problems in (("X25519", 1), ("mlkem768x25519", 0)):
            def output(*cmd, sudo=False):
                return armor(kind) if cmd[:2] == ("cat", d.FLEET_RECOVERY) else ""
            with patch.object(c, "output", side_effect=output), patch.object(d, "openssl_version", return_value=(3, 5)), \
                    patch("os.path.exists", return_value=False), \
                    patch("os.path.isdir", side_effect=lambda p: p == d.FLEET_STATE):
                found = [p.what for p in d.check_pq()]
            self.assertEqual(len(found), problems, (kind, found))


if __name__ == "__main__":
    unittest.main()
