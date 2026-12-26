"""mos-boot-fallback without a VM: python3 -m unittest discover -s tests -p test_fallback.py"""
import os
import subprocess
import tempfile
import unittest

SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts", "mos-boot-fallback.sh")


class Fallback(unittest.TestCase):
    """Systems 1 to 3; the current one is 3."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = tmp.name
        for d in ("nix/var/nix/profiles", "nix/store", "boot/loader/entries", "run", "bin", "var/lib"):
            os.makedirs(self.path(d))
        for n in (1, 2, 3):
            os.mkdir(self.path(f"nix/store/sys{n}"))
            os.symlink(self.path(f"nix/store/sys{n}"), self.path(f"nix/var/nix/profiles/system-{n}-link"))
        self.current(3)
        with open(self.path("bin/nix-env"), "w") as f:
            f.write(f'#!/bin/sh\necho "$@" >> {self.path("nix-env.log")}\n')
        os.chmod(self.path("bin/nix-env"), 0o755)

    def path(self, p):
        return os.path.join(self.root, p)

    def current(self, n):
        link = self.path("nix/var/nix/profiles/system")
        if os.path.lexists(link):
            os.remove(link)
        os.symlink(f"system-{n}-link", link)

    def entry(self, n, tries):
        with open(self.path(f"boot/loader/entries/nixos-hash{n}{tries}.conf"), "w") as f:
            f.write(f"title x\noptions init={os.path.realpath(self.path(f'nix/store/sys{n}'))}/init quiet\n")

    def boot(self, n):
        link = self.path("run/booted-system")
        if os.path.lexists(link):
            os.remove(link)
        os.symlink(self.path(f"nix/store/sys{n}"), link)
        subprocess.run(["bash", SCRIPT], check=True, capture_output=True, env={
            **os.environ, "MECCANICOS_ROOT": self.root, "PATH": self.path("bin") + ":" + os.environ["PATH"]})

    def read(self, p):
        try:
            with open(self.path(p)) as f:
                return f.read()
        except FileNotFoundError:
            return None

    NOTE = "var/lib/meccanicos/boot-skipped"

    def test_a_skipped_version_is_given_up(self):
        self.entry(3, "+0-3")
        self.entry(2, "")
        self.boot(2)
        self.assertEqual(self.read(self.NOTE), f"3 {os.path.realpath(self.path('nix/store/sys3'))}\n")
        self.assertIn("--switch-generation 2", self.read("nix-env.log"))

    def test_one_picked_in_the_boot_menu_is_not_a_fallback(self):
        for tries in ("", "+3", "+1-2"):
            self.entry(3, tries)
        self.boot(2)
        self.assertIsNone(self.read(self.NOTE))
        self.assertIsNone(self.read("nix-env.log"))

    def test_the_note_stays_until_a_later_version_starts(self):
        os.makedirs(self.path("var/lib/meccanicos"))
        with open(self.path(self.NOTE), "w") as f:
            f.write("3 /nix/store/sys3\n")
        self.current(2)
        self.boot(2)
        self.assertIsNotNone(self.read(self.NOTE))
        os.symlink(self.path("nix/store/sys1"), self.path("nix/var/nix/profiles/system-4-link"))
        self.current(4)
        self.boot(1)
        self.assertIsNone(self.read(self.NOTE))


if __name__ == "__main__":
    unittest.main()
