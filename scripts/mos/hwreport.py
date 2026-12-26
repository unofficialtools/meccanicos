"""mos-hw-report - what hardware this computer has and what of it doesn't work:
devices without a driver, firmware that failed to load, driver errors.

  mos-hw-report               print it and save it in your home folder
  mos-hw-report FILE          save it there instead (- : only print it)
  mos-hw-report --stick       save it on the MeccanicOS USB stick (live USB)
  mos-hw-report --issue       also open a new issue about it on GitHub, in the browser
                                (asks first; you see it all before you send it)

The report is a text file (Markdown). It has the computer's model and its devices; no
serial numbers, network addresses, computer or user names. Nothing is sent anywhere
unless you do it. For problems with settings or services: mos-doctor --report.
"""

import datetime
import glob
import os
import re
import socket
import subprocess
import sys
import urllib.parse

import common as c
from doctor import REDACT

REPO = os.environ.get("MECCANICOS_REPO", "https://github.com/unofficialtools/meccanicos")
SYS = os.environ.get("MECCANICOS_SYS", "/sys")  # testing
STICK = "/run/usb-vault/data"  # where `usb-vault stick` mounts it
URL_MAX = 7000  # GitHub refuses longer addresses (8 KB)

# PCI classes that need a driver to be of use. (Bridges, memory controllers and the like
# often have none, and nothing is wrong.)
NEEDS_DRIVER = re.compile(r"\[(01|02|03|04|0c03|0d|0805|1180)[0-9a-f]*\]")
FIRMWARE = re.compile(r"firmware: failed to load|Direct firmware load .* failed|(failed|unable|could ?n.t) to (load|get|find)"
                      r"[^:]*firmware|firmware[^:]*(not found|missing)|no firmware", re.I)
ERRORS = re.compile(r"probe (of \S+ )?failed|failed to (initiali[sz]e|probe)|(init|probe)\S* failed|\*ERROR\*"
                    r"|timed? ?out|unsupported (device|chip|hardware)|Unknown (device|chip)", re.I)


def read(path):
    try:
        with open(path, errors="replace") as f:
            return f.read().strip()
    except OSError:
        return ""


def redact(text, patterns=REDACT[:1]):
    """Without network (MAC) addresses and names; kernel messages also without what may
    be a serial number or an IP address (in a device's name, those are its name)."""
    for pat, rep in patterns:
        text = pat.sub(rep, text)
    for name in {socket.gethostname(), os.path.basename(c.HOME)} - {"", "root", "live", "meccanicos", "localhost"}:
        text = re.sub(rf"\b{re.escape(name)}\b", "<name>", text)
    return text


def pci(text):
    """[{slot, what, driver, modules}] from lspci -nnk."""
    devs = []
    for line in text.splitlines():
        if line and not line[0].isspace():
            slot, _, what = line.partition(" ")
            devs.append({"slot": slot, "what": what, "driver": "", "modules": ""})
        elif devs and ":" in line:
            key, _, value = line.strip().partition(": ")
            if key == "Kernel driver in use":
                devs[-1]["driver"] = value
            elif key == "Kernel modules":
                devs[-1]["modules"] = value
    return devs


def usb():
    """[(name, id, drivers)] of what is plugged in, without hubs."""
    names = {}
    for line in c.output("lsusb").splitlines():
        m = re.search(r"ID ([0-9a-f]{4}:[0-9a-f]{4})\s*(.*)", line)
        if m:
            names[m.group(1)] = m.group(2)
    found = []
    for d in sorted(glob.glob(f"{SYS}/bus/usb/devices/*")):
        if ":" in os.path.basename(d) or read(f"{d}/bDeviceClass") == "09":
            continue
        ident = f"{read(f'{d}/idVendor')}:{read(f'{d}/idProduct')}"
        drivers = {os.path.basename(os.readlink(l)) for l in glob.glob(f"{d}/*:*/driver") if os.path.islink(l)}
        found.append((names.get(ident) or "?", ident, ", ".join(sorted(drivers))))
    return found


def model():
    dmi = lambda k: read(f"{SYS}/class/dmi/id/{k}")  # noqa: E731
    known = lambda t: "" if re.search(r"to be filled|default string|system product name|^none$", t, re.I) else t  # noqa: E731
    return {
        "Computer": " ".join(filter(None, map(known, (dmi("sys_vendor"), dmi("product_name"), dmi("product_version"))))),
        "Board": " ".join(filter(None, map(known, (dmi("board_vendor"), dmi("board_name"))))),
        "Firmware (BIOS)": " ".join(filter(None, (dmi("bios_vendor"), dmi("bios_version"), dmi("bios_date")))),
    }


def kernel_log():
    """The kernel's messages of this start, without the time and the computer's name."""
    return c.output("journalctl", "-k", "-b", "-q", "--no-pager", "-o", "cat").splitlines()


def unique(lines, most=40):
    lines = list(dict.fromkeys(l.strip() for l in lines))
    return lines[:most] + ([f"… {len(lines) - most} more"] if len(lines) > most else [])


def collect():
    log = kernel_log()
    devs = pci(c.output("lspci", "-nnk"))
    firmware = unique(l for l in log if FIRMWARE.search(l))
    cpu = re.search(r"^model name\s*:\s*(.+)", read("/proc/cpuinfo"), re.M)
    mem = re.search(r"^MemTotal:\s*(\d+)", read("/proc/meminfo"), re.M)
    about = {
        **model(),
        "Processor": cpu.group(1) if cpu else "",
        "Memory": f"{int(mem.group(1)) / 2**20:.0f} GB" if mem else "",
        c.NAME: read("/etc/meccanicos/version") + (", installed" if c.installed() else ", live USB"),
        "Kernel": os.uname().release,
        "Started with": "UEFI" if os.path.isdir(f"{SYS}/firmware/efi") else "BIOS (legacy)",
        "Graphics driver": c.output("mos-gpu-driver"),
    }
    return {
        "about": {k: v for k, v in about.items() if v},
        "pci": devs,
        "usb": usb(),
        "driverless": [d for d in devs if not d["driver"] and NEEDS_DRIVER.search(d["what"])],
        "firmware": firmware,
        "errors": unique(l for l in log if ERRORS.search(l) and l.strip() not in firmware),
    }


def cell(text):
    return text.replace("|", "\\|")


def summary(r):
    """What is wrong, one line each."""
    out = [f"No driver: {d['what']}" + (f" (there is one, not in use: {d['modules']})" if d["modules"] else "")
           for d in r["driverless"]]
    if r["firmware"]:
        out.append(f"Firmware that failed to load: {len(r['firmware'])} message(s), below")
    if r["errors"]:
        out.append(f"Messages that may be driver errors: {len(r['errors'])}, below (many are harmless)")
    return out


def markdown(r, devices=True):
    out = [f"# {c.NAME} hardware report", ""]
    out += [f"- **{k}:** {v}" for k, v in r["about"].items()]
    out += ["", "## What may not work", ""]
    out += [f"- {l}" for l in summary(r)] or ["Every device that needs a driver has one, and no firmware is missing."]
    for title, key in (("Firmware", "firmware"), ("Driver messages", "errors")):
        if r[key]:
            out += ["", f"## {title}", "", "```", *(redact(l, REDACT) for l in r[key]), "```"]
    if devices:
        out += ["", "## PCI devices", "", "| Device | Driver |", "|---|---|"]
        out += [f"| {cell(d['what'])} | {d['driver'] or '–'} |" for d in r["pci"]]
        out += ["", "## USB devices", "", "| Device | Driver |", "|---|---|"]
        out += [f"| {cell(n)} [{i}] | {d or '–'} |" for n, i, d in r["usb"]]
    return redact("\n".join(out)) + "\n"


def issue_url(r, path):
    """A new issue with the report in it; without the device lists when it is too long."""
    about = r["about"]
    title = redact(f"Hardware: {about.get('Computer') or about.get('Board') or 'a computer'}")
    ask = "**What doesn't work:** \n\n"
    attach = f"\n(Too long for this form: please attach the file {os.path.basename(path)}.)\n"
    short = dict(r, firmware=r["firmware"][:8], errors=r["errors"][:8])
    for body in (ask + markdown(r), ask + markdown(short, devices=False) + attach, ask + attach):
        url = f"{REPO}/issues/new?" + urllib.parse.urlencode({"title": title, "body": body})
        if len(url) <= URL_MAX:
            break
    return url


def stick():
    if c.installed():
        raise c.UsageError("--stick is for the live USB; give a FILE on any drive instead")
    c.run("usb-vault", "stick", check=True, timeout=60)
    if not os.path.isdir(STICK):
        raise c.Failed("the USB stick has no partition for files (usb-vault makes one); give a FILE instead")
    return STICK


def main(argv):
    if argv and argv[0] in ("-h", "--help", "help"):
        print(__doc__.strip())
        return 0
    flags = {a for a in argv if a.startswith("--")}
    words = [a for a in argv if not a.startswith("--")]
    unknown = flags - {"--stick", "--issue"}
    if unknown:
        raise c.UsageError(f"unknown option {sorted(unknown)[0]} (mos-hw-report --help)")
    if len(words) > 1 or (words and "--stick" in flags):
        raise c.UsageError("one place to save it: a FILE, or --stick")
    if words == ["-"] and "--issue" in flags:
        raise c.UsageError("--issue needs the report in a file, to attach it")
    name = f"mos-hw-report-{datetime.datetime.now():%Y%m%d-%H%M}.md"
    path = os.path.join(stick() if "--stick" in flags else c.HOME, name)
    if words:
        path = os.path.join(words[0], name) if os.path.isdir(words[0]) else words[0]
    r = collect()
    text = markdown(r)
    if path == "-":
        print(text, end="")
        return 0
    try:
        with open(path, "w") as f:
            f.write(text)
    except PermissionError:  # the stick belongs to root
        c.run("tee", path, sudo=True, input=text, check=True)
    except OSError as e:
        raise c.Failed(f"could not save the report: {e}")
    print(text)
    c.ok(f"report: {path}")
    if "--issue" in flags:
        c.info("GitHub opens in the browser with the report filled in, for you to check and send.")
        c.info("Issues are public, and you need a GitHub account.")
        if c.ask("Open it?", default=False):
            subprocess.Popen(["xdg-open", issue_url(r, path)], stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, start_new_session=True)
    else:
        c.info(f"Something doesn't work? mos-hw-report --issue, or attach the file: {REPO}/issues")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
