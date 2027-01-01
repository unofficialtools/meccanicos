"""usb-vault restore and recover without a stick: the script's functions, with stand-ins for
those that touch a disk: python3 -m unittest discover -s tests -p test_vault.py"""
import os
import subprocess
import tempfile
import unittest

SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts", "usb-vault.sh")
MIB = 2048  # sectors
# Everything but the last line (main "$@"). FREE: free sectors; PARTS: partitions there are.
HEAD = """
source <(sed '$d' "$SCRIPT")
boot_disk() { echo /dev/fake; }
is_ventoy() { return 1; }
free_space() { echo "$((4096 * 2048)) $FREE"; }
partition_count() { echo "$PARTS"; }
partitions() { :; }
iso_end() { echo 2048; }
blkid() { echo crypto_LUKS; }
confirm() { :; }
write_map() { :; }
dd() { echo "dd $*"; }
append_partition() { echo "append $2 $3" >>"$LOG"; echo /dev/fake3; }
"""


class Vault(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir, self.log = os.path.join(self.tmp.name, "backup"), os.path.join(self.tmp.name, "log")
        self.hit = os.path.join(self.tmp.name, "hit")
        os.makedirs(self.dir)

    def tearDown(self):
        self.tmp.cleanup()

    def bash(self, code, free=1024 * MIB, parts=2):
        return subprocess.run(["bash", "-c", HEAD + code], capture_output=True, text=True, timeout=30, env={
            **os.environ, "SCRIPT": SCRIPT, "LOG": self.log, "FREE": str(free), "PARTS": str(parts),
            "BACKUP": self.dir, "HIT": self.hit})

    def restore(self, map_, size=100 * MIB * 512, **k):
        with open(os.path.join(self.dir, "map.txt"), "w") as f:
            f.write(map_)
        with open(os.path.join(self.dir, "1-MOS-VAULT.img"), "wb") as f:
            f.truncate(size)
        return self.bash('cmd_restore "$BACKUP"', **k)

    def appended(self):
        try:
            with open(self.log) as f:
                return f.read().splitlines()
        except FileNotFoundError:
            return []

    def test_a_good_backup(self):
        p = self.restore(f"8388608 {100 * MIB} 83 MOS-VAULT\n")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(self.appended(), [f"append {100 * MIB} 83"])

    def test_a_partition_is_never_smaller_than_its_copy(self):
        self.assertEqual(self.restore("8388608 1 83 MOS-VAULT\n", size=100 * MIB * 512 + 512).returncode, 0)
        self.assertEqual(self.appended(), [f"append {101 * MIB} 83"])

    def test_a_bad_map_changes_nothing(self):
        for line in ("1 a[$(touch${IFS}$HIT)] 83 MOS-VAULT", "1 2048 83,bootable MOS-VAULT", "1 2048 83 ../../MOS-VAULT",
                     "x 2048 83 MOS-VAULT", "1 2048 83"):
            with self.subTest(line=line):
                p = self.restore(line + "\n")
                self.assertNotEqual(p.returncode, 0)
                self.assertIn("Nothing was changed", p.stderr)
                self.assertEqual(self.appended(), [])
                self.assertFalse(os.path.exists(self.hit))

    def test_it_must_fit(self):
        good = f"8388608 {100 * MIB} 83 MOS-VAULT\n"
        for k in ({"free": 99 * MIB}, {"parts": 4}):
            with self.subTest(**k):
                p = self.restore(good, **k)
                self.assertNotEqual(p.returncode, 0)
                self.assertIn("Nothing was changed", p.stderr)
                self.assertEqual(self.appended(), [])

    def test_a_link_is_not_a_copy(self):
        os.symlink("/etc/hostname", os.path.join(self.dir, "1-X.img"))
        p = self.restore("8388608 2048 83 X\n")
        self.assertNotEqual(p.returncode, 0)
        self.assertEqual(self.appended(), [])

    def test_recover_skips_a_bad_line_of_the_sticks_map(self):
        p = self.bash("""read_map() { printf '%s\\n' 'a[$(touch${IFS}$HIT)] 2048 83 X' '8388608 2048 83 MOS-VAULT'; }
                         cmd_recover""")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(self.appended(), ["append 2048 83"])
        self.assertFalse(os.path.exists(self.hit))


if __name__ == "__main__":
    unittest.main()
