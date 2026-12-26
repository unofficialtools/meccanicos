"""mos-hw-report without a VM: python3 -m unittest discover -s tests -p test_hwreport.py"""
import contextlib
import io
import os
import sys
import tempfile
import unittest
import urllib.parse
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts", "mos"))
import common as c
import hwreport as h

LSPCI = """\
00:00.0 Host bridge [0600]: AMD Renoir Root Complex [1022:1630]
\tSubsystem: AMD Renoir Root Complex [1022:1630]
01:00.0 Ethernet controller [0200]: Intel Corporation I225-V [8086:15f3] (rev 03)
\tKernel driver in use: igc
\tKernel modules: igc
02:00.0 Network controller [0280]: Broadcom BCM4360 [14e4:43a0]
\tKernel modules: bcma
"""
LOG = [
    "iwlwifi 0000:02:00.0: Direct firmware load for iwlwifi-1.ucode failed with error -2",
    "iwlwifi 0000:02:00.0: Direct firmware load for iwlwifi-1.ucode failed with error -2",
    "foo 0000:03:00.0: probe failed with error -110 at aa:bb:cc:dd:ee:ff on mybox",
    "mt7921e 0000:02:00.0: WM Firmware Version: ____010000",
    "usb 1-1: new high-speed USB device",
]


def report():
    with patch.object(c, "output", side_effect=lambda *a, **k: LSPCI if a[0] == "lspci" else ""), \
            patch.object(h, "kernel_log", return_value=LOG), patch.object(h, "SYS", "/nonexistent"):
        return h.collect()


class HwReport(unittest.TestCase):
    def test_what_does_not_work(self):
        r = report()
        self.assertEqual([d["slot"] for d in r["driverless"]], ["02:00.0"])  # not the bridge
        self.assertEqual(r["firmware"], LOG[:1])  # once, and not the version message
        self.assertEqual(r["errors"], [LOG[2]])

    def test_the_text(self):
        with patch.object(h.socket, "gethostname", return_value="mybox"):
            text = h.markdown(report())
        self.assertIn("No driver: Network controller [0280]: Broadcom BCM4360", text)
        self.assertIn("not in use: bcma", text)
        self.assertIn("| igc |", text)
        self.assertNotIn("mybox", text)
        self.assertNotIn("aa:bb:cc", text)

    def test_a_device_called_serial_keeps_its_id(self):
        r = dict(report(), usb=[("Espressif USB JTAG/serial debug unit", "303a:1001", "cdc_acm")],
                 errors=["usb 1-1: SerialNumber: ABC123 timed out"])
        text = h.markdown(r)
        self.assertIn("303a:1001", text)
        self.assertNotIn("ABC123", text)

    def test_all_well(self):
        r = dict(report(), driverless=[], firmware=[], errors=[])
        self.assertIn("Every device that needs a driver has one", h.markdown(r))

    def test_the_issue_fits_the_address(self):
        r = report()
        url = h.issue_url(r, "/home/x/report.md")
        self.assertIn("BCM4360", urllib.parse.unquote_plus(url))
        r["pci"] *= 200
        url = h.issue_url(r, "/home/x/report.md")
        self.assertLessEqual(len(url), h.URL_MAX)
        self.assertIn("attach the file report.md", urllib.parse.unquote_plus(url))

    def test_saved_where_asked(self):
        with tempfile.TemporaryDirectory() as d, patch.object(h, "collect", return_value=report()), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(h.main([d]), 0)
            self.assertEqual(h.main([os.path.join(d, "a.md")]), 0)
            self.assertEqual(len(os.listdir(d)), 2)

    def test_wrong_usage(self):
        for argv in (["--nope"], ["a", "b"], ["a", "--stick"], ["-", "--issue"]):
            with self.assertRaises(c.UsageError):
                h.main(argv)


if __name__ == "__main__":
    unittest.main()
