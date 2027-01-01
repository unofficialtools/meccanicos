"""mos-autorotate without X: python3 -m unittest discover -s tests -p test_autorotate.py"""
import os
import subprocess
import tempfile
import unittest

SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts", "mos-autorotate.sh")

# A tablet whose built-in panel is tall, with a monitor plugged in.
PANEL_OFF = "DSI-1 connected (normal left inverted right x axis y axis)\n   1200x1920     50.00 +\n"
PANEL_TALL = "DSI-1 connected 1200x1920+0+0 (normal left inverted right x axis y axis) 0mm x 0mm\n"
PANEL_TURNED = "DSI-1 connected 1920x1200+0+0 right (normal left inverted right x axis y axis) 0mm x 0mm\n"
MONITOR_ON = "DP-2 connected 1920x1080+0+0 (normal left inverted right x axis y axis) 698mm x 393mm\n"
MONITOR_OFF = "DP-2 disconnected (normal left inverted right x axis y axis)\n"

# --query shows the file "query"; each --current shows the next file
# current.N, and fails when there is none (X has gone: logout); every other
# call is logged. Turning a screen on with --auto shows the file "after".
XRANDR = """#!/bin/sh
d={dir}
case $1 in
--query) cat $d/query ;;
--current)
    n=$(cat $d/n 2>/dev/null || echo 0); n=$((n + 1)); echo $n > $d/n
    [ -f $d/current.$n ] || exit 1
    cat $d/current.$n ;;
*) echo "$@" >> $d/log
   case "$*" in *--auto*) [ -f $d/after ] && cp $d/after $d/query ;; esac ;;
esac
"""


class Autorotate(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name
        os.makedirs(self.path("bin"))
        os.makedirs(self.path("etc/meccanicos"))
        self.tool("xrandr", XRANDR.format(dir=self.dir))
        self.tool("xinput", "#!/bin/sh\n")

    def path(self, p):
        return os.path.join(self.dir, p)

    def tool(self, name, text):
        with open(self.path("bin/" + name), "w") as f:
            f.write(text)
        os.chmod(self.path("bin/" + name), 0o755)

    def write(self, name, text):
        with open(self.path(name), "w") as f:
            f.write(text)

    def run_script(self, *args):
        # As the Nix package runs it (writeShellApplication): with errexit. It must
        # exit 0, or LightDM doesn't start the login screen.
        subprocess.run(["bash", "-euo", "pipefail", SCRIPT, *args], check=True, capture_output=True, timeout=10, env={
            **os.environ, "MECCANICOS_ROOT": self.dir, "MOS_AUTOROTATE_POLL": "0",
            "PATH": self.path("bin") + ":" + os.environ["PATH"]})
        try:
            with open(self.path("log")) as f:
                return f.read().splitlines()
        except FileNotFoundError:
            return []

    def test_a_tall_panel_is_turned(self):
        self.write("query", PANEL_TALL + MONITOR_OFF)
        self.assertEqual(self.run_script(), ["--output DSI-1 --rotate right"])

    def test_a_turned_panel_is_left_alone(self):
        self.write("query", PANEL_TURNED + MONITOR_OFF)
        self.assertEqual(self.run_script(), [])

    def test_no_screen_or_no_answer_from_x_is_not_a_failure(self):
        self.write("query", MONITOR_OFF)
        self.assertEqual(self.run_script(), [])
        os.remove(self.path("query"))  # xrandr --query fails
        self.assertEqual(self.run_script(), [])

    def test_with_no_screen_on_the_panel_is_turned_on_and_turned(self):
        self.write("query", PANEL_OFF + MONITOR_OFF)
        self.write("after", PANEL_TALL + MONITOR_OFF)
        self.assertEqual(self.run_script(), ["--output DSI-1 --auto", "--output DSI-1 --rotate right"])

    def test_a_panel_left_off_beside_a_monitor_stays_off(self):
        self.write("query", PANEL_OFF + MONITOR_ON)
        self.assertEqual(self.run_script(), [])

    def test_portrait_chosen_still_turns_the_panel_on_but_not_around(self):
        self.write("etc/meccanicos/settings", "ORIENTATION=portrait\n")
        self.write("query", PANEL_OFF + MONITOR_OFF)
        self.write("after", PANEL_TALL + MONITOR_OFF)
        self.assertEqual(self.run_script(), ["--output DSI-1 --auto"])

    def test_watch_acts_when_every_screen_stays_off(self):
        # Login: the panel is on and turned; then the desktop turns it off.
        self.write("query", PANEL_TURNED + MONITOR_OFF)
        self.write("current.1", PANEL_TURNED + MONITOR_OFF)
        self.write("current.2", PANEL_OFF + MONITOR_OFF)
        self.write("current.3", PANEL_OFF + MONITOR_OFF)
        self.write("after", PANEL_TALL + MONITOR_OFF)
        # What --query shows follows the desktop's change from check 3 on.
        self.tool("xrandr", XRANDR.format(dir=self.dir).replace(
            "cat $d/current.$n ;;", "[ $n = 3 ] && cp $d/off $d/query\n    cat $d/current.$n ;;"))
        self.write("off", PANEL_OFF + MONITOR_OFF)
        self.assertEqual(self.run_script("--watch"), ["--output DSI-1 --auto", "--output DSI-1 --rotate right"])

    def test_watch_ignores_a_moment_with_no_screen(self):
        # Plugging in: the desktop turns the panel off, then the monitor on.
        self.write("query", PANEL_TURNED + MONITOR_OFF)
        self.write("current.1", PANEL_OFF + MONITOR_OFF)
        self.write("current.2", PANEL_OFF + MONITOR_ON)
        self.write("current.3", PANEL_OFF + MONITOR_OFF)
        self.write("current.4", PANEL_OFF + MONITOR_ON)
        self.assertEqual(self.run_script("--watch"), [])

    def test_unknown_option(self):
        r = subprocess.run(["bash", SCRIPT, "--nope"], capture_output=True)
        self.assertEqual(r.returncode, 2)


if __name__ == "__main__":
    unittest.main()
