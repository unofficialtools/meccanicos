"""mos-doctor - find and fix common problems: network, Bluetooth, sound,
display, disk, logins; and whether encryption here is post-quantum ready (pq).

  mos-doctor                 check everything, offer to fix what's wrong;
                               if nothing is, ask what isn't working
  mos-doctor AREA            check one area: network (wifi), bluetooth,
                               sound (audio), display (video), disk, logins,
                               pq (post-quantum: SSH, disk encryption, unlock)
  mos-doctor AREA --reset    also restart it from scratch (service, driver)
  mos-doctor --check [--json]  only report, change nothing
  mos-doctor AREA --explain  also show the commands behind each finding
  mos-doctor --fix           fix everything it can without asking
  mos-doctor --report [FILE] save a report for asking for help (serial
                               numbers and addresses left out)

Every fix is shown before it is made, asks first (unless --fix; without a
terminal it fixes nothing), is checked again afterwards, and is written to
~/.local/state/meccanicos/doctor.log. Exit code with --fix: 1 if a problem
is left.
"""

import datetime
import glob
import math
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time

import common as c


class Problem:
    """What is wrong; the fix (a description and a function), if there is one."""

    def __init__(self, area, what, fix=None, how=None, advice=None):
        self.area, self.what, self.fix, self.how, self.advice = area, what, fix, how, advice


# ---- network ------------------------------------------------------------------------
def rfkill():
    """{type: (soft, hard)} blocked, from rfkill."""
    out = c.output("rfkill", "-rn", "-o", "TYPE,SOFT,HARD")
    blocked = {}
    for line in out.splitlines():
        parts = line.split()
        if len(parts) == 3:
            t, soft, hard = parts
            s, h = blocked.get(t, (False, False))
            blocked[t] = (s or soft == "blocked", h or hard == "blocked")
    return blocked


def nm_devices():
    """[(device, type, state)] from NetworkManager."""
    out = c.output("nmcli", "-t", "-f", "DEVICE,TYPE,STATE", "device")
    return [tuple(l.split(":")[:3]) for l in out.splitlines() if l.count(":") >= 2]


def driverless(kind):
    """PCI devices of a kind ("Network", "Audio", "VGA|3D") with no driver."""
    out, found, dev = c.output("lspci", "-k"), [], None
    for line in out.splitlines():
        if not line.startswith("\t"):
            dev = line if re.search(kind, line) else None
            if dev:
                found.append(dev)
        elif dev and "Kernel driver in use" in line:
            found.remove(dev)
            dev = None
    return [re.sub(r"^\S+\s+", "", d) for d in found]


def firmware_errors(word=""):
    log = c.output("journalctl", "-k", "-b", "--no-pager", "-q")
    lines = [l for l in log.splitlines() if re.search(r"firmware: failed to load|Direct firmware load .* failed", l)]
    return [l for l in lines if word in l.lower()][-3:]


def driver_of(dev):
    link = f"/sys/class/net/{dev}/device/driver/module"
    return os.path.basename(os.readlink(link)) if os.path.islink(link) else None


def reload_module(mod):
    c.run("modprobe", "-r", mod, sudo=True, check=True)
    c.run("modprobe", mod, sudo=True, check=True)


def reconnect():
    # By UUID: two connections can have the same name.
    for uuid in c.output("nmcli", "-t", "-f", "UUID", "connection", "show", "--active").splitlines():
        c.run("nmcli", "connection", "down", "uuid", uuid)
        c.run("nmcli", "connection", "up", "uuid", uuid, check=True)


def check_network(reset=False):
    probs = []
    if c.run("systemctl", "is-active", "--quiet", "NetworkManager")[0] != 0:
        probs.append(Problem("network", "the network service (NetworkManager) is not running",
                             lambda: c.run("systemctl", "restart", "NetworkManager", sudo=True, check=True),
                             "restart NetworkManager"))
        return probs
    soft, hard = rfkill().get("wlan", (False, False))
    if hard:
        probs.append(Problem("network", "Wi-Fi is switched off by a key or switch on the computer",
                             advice="press the Wi-Fi key (often Fn + an antenna key) or flip the switch"))
    elif soft:
        probs.append(Problem("network", "Wi-Fi is turned off (blocked)",
                             lambda: c.run("rfkill", "unblock", "wlan", sudo=True, check=True), "unblock Wi-Fi"))
    if c.output("nmcli", "radio", "wifi") == "disabled" and not hard:
        probs.append(Problem("network", "Wi-Fi is turned off in the network settings",
                             lambda: c.run("nmcli", "radio", "wifi", "on", check=True), "turn Wi-Fi on"))
    devs = nm_devices()
    wifi = [d for d in devs if d[1] == "wifi"]
    if not wifi:
        missing = driverless("Network")
        if missing:
            fw = firmware_errors()
            probs.append(Problem("network", f"Wi-Fi hardware without a driver: {missing[0]}",
                                 advice=("missing firmware: " + fw[-1].split("]")[-1].strip()) if fw else
                                 "it may need a driver that isn't included; mos-doctor --report helps ask for one"))
    for dev, _, state in wifi + [d for d in devs if d[1] == "ethernet"]:
        if state == "unmanaged":
            probs.append(Problem("network", f"{dev} is not managed by NetworkManager",
                                 lambda d=dev: c.run("nmcli", "device", "set", d, "managed", "yes", check=True),
                                 f"let NetworkManager manage {dev}"))
        elif state == "unavailable" and not soft and not hard and wifi and dev == wifi[0][0]:
            mod = driver_of(dev)
            if mod:
                probs.append(Problem("network", f"the Wi-Fi card ({dev}) is not ready",
                                     lambda m=mod: reload_module(m), f"reload its driver ({mod})"))
    connected = any(state == "connected" for _, _, state in devs)
    if connected:
        state = c.output("nmcli", "networking", "connectivity", "check")
        if state == "portal":
            probs.append(Problem("network", "connected, but the network wants you to sign in (a hotel/café page)",
                                 advice="open the Web Browser (or mos-config network signin): the sign-in page "
                                        "should appear"))
        elif state in ("none", "limited"):
            probs.append(Problem("network", "connected, but no internet", reconnect, "reconnect"))
        elif not c.output("getent", "hosts", "nixos.org"):
            # "unknown": NetworkManager couldn't tell (or doesn't check), so no internet is possible too.
            probs.append(Problem("network", "connected to the internet, but names (like nixos.org) are not found (DNS)"
                                 if state == "full" else
                                 "names (like nixos.org) are not found: no internet, or names (DNS) don't work",
                                 lambda: c.run("systemctl", "restart", "NetworkManager", sudo=True, check=True),
                                 "restart NetworkManager"))
    elif wifi and not any(p.area == "network" for p in probs):
        probs.append(Problem("network", "not connected to any network",
                             advice="pick a network from the network icon in the top bar, or in mos-config"))
    if reset and wifi:
        mod = driver_of(wifi[0][0])
        probs.append(Problem("network", "reset requested",
                             lambda m=mod: (c.run("systemctl", "restart", "NetworkManager", sudo=True, check=True),
                                            m and reload_module(m)),
                             f"restart NetworkManager and reload the Wi-Fi driver ({mod or '?'})"))
    return probs


# ---- bluetooth ----------------------------------------------------------------------
def check_bluetooth(reset=False):
    probs = []
    soft, hard = rfkill().get("bluetooth", (False, False))
    if hard:
        probs.append(Problem("bluetooth", "Bluetooth is switched off by a key or switch",
                             advice="press the Bluetooth/airplane key (often Fn + a key)"))
    elif soft:
        probs.append(Problem("bluetooth", "Bluetooth is turned off (blocked)",
                             lambda: c.run("rfkill", "unblock", "bluetooth", sudo=True, check=True),
                             "unblock Bluetooth"))
    if c.run("systemctl", "is-active", "--quiet", "bluetooth")[0] != 0:
        probs.append(Problem("bluetooth", "the Bluetooth service is not running",
                             lambda: c.run("systemctl", "restart", "bluetooth", sudo=True, check=True),
                             "restart it"))
    elif not c.output("bluetoothctl", "list"):
        if not soft and not hard:
            loaded = "btusb" in c.output("lsmod")
            probs.append(Problem("bluetooth", "no Bluetooth adapter found",
                                 (lambda: reload_module("btusb")) if loaded else None,
                                 "reload the Bluetooth driver (btusb)",
                                 None if loaded else "this computer may not have Bluetooth"))
    elif "Powered: no" in c.output("bluetoothctl", "show"):
        probs.append(Problem("bluetooth", "the Bluetooth adapter is off",
                             lambda: c.run("bluetoothctl", "power", "on", check=True), "turn it on"))
    if reset:
        probs.append(Problem("bluetooth", "reset requested",
                             lambda: (c.run("systemctl", "restart", "bluetooth", sudo=True, check=True),
                                      "btusb" in c.output("lsmod") and reload_module("btusb")),
                             "restart Bluetooth and reload its driver"))
    return probs


# ---- sound --------------------------------------------------------------------------
AUDIO_SERVICES = ["pipewire", "pipewire-pulse", "wireplumber"]


def restart_audio():
    c.run("systemctl", "--user", "restart", *AUDIO_SERVICES, check=True)


def reset_audio():
    state = os.path.join(c.HOME, ".local", "state", "wireplumber")
    if os.path.isdir(state):
        shutil.move(state, state + ".bak-" + datetime.datetime.now().strftime("%Y%m%d%H%M%S"))
    restart_audio()


def check_sound(reset=False):
    probs = []
    down = [s for s in AUDIO_SERVICES if c.run("systemctl", "--user", "is-active", "--quiet", s)[0] != 0]
    if down:
        probs.append(Problem("sound", f"the sound system is not running ({', '.join(down)})",
                             restart_audio, "restart it"))
        return probs
    cards = open("/proc/asound/cards").read() if os.path.exists("/proc/asound/cards") else ""
    sinks = c.output("wpctl", "status")
    if "no soundcards" in cards or not cards.strip():
        missing = driverless("Audio")
        probs.append(Problem("sound", "no sound card found",
                             advice=f"sound hardware without a driver: {missing[0]}" if missing else
                             "for USB or Bluetooth headphones, plug them in or connect them"))
    elif "Dummy Output" in sinks or "auto_null" in sinks:
        probs.append(Problem("sound", "there is a sound card, but no output is active (its profile is off)",
                             reset_audio, "restart sound with fresh settings (yours are kept as .bak)"))
    vol = c.output("wpctl", "get-volume", "@DEFAULT_AUDIO_SINK@")
    if "[MUTED]" in vol:
        probs.append(Problem("sound", "sound is muted",
                             lambda: c.run("wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", "0", check=True), "unmute"))
    m = re.search(r"Volume: ([\d.]+)", vol)
    if m and float(m.group(1)) < 0.1:
        probs.append(Problem("sound", f"the volume is very low ({float(m.group(1)) * 100:.0f}%)",
                             lambda: c.run("wpctl", "set-volume", "@DEFAULT_AUDIO_SINK@", "0.5", check=True),
                             "set it to 50%"))
    if reset:
        probs.append(Problem("sound", "reset requested", reset_audio,
                             "restart sound with fresh settings (yours are kept as .bak)"))
    return probs


# ---- display ------------------------------------------------------------------------
def detach(*cmd):
    """Start a program that outlives mos-doctor (the window manager, the desktop)."""
    subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, start_new_session=True)


def reset_desktop():
    c.run("xfconf-query", "-c", "displays", "-p", "/", "-r", "-R")
    detach("xfwm4", "--replace")
    c.run("xfdesktop", "--quit")
    detach("xfdesktop")


VENDORS = {"0x8086": "Intel", "0x1002": "AMD", "0x10de": "NVIDIA", "0x1af4": "virtio", "0x1234": "QEMU",
           "0x15ad": "VMware", "0x80ee": "VirtualBox", "0x1b36": "QEMU"}


def graphics_drivers():
    """[(maker, kernel driver in use or None)] for each graphics card (PCI display controller)."""
    found = []
    for d in sorted(glob.glob("/sys/bus/pci/devices/*")):
        try:
            if not open(f"{d}/class").read().startswith("0x03"):
                continue
            vendor = open(f"{d}/vendor").read().strip()
        except OSError:
            continue
        drv = os.path.join(d, "driver")
        found.append((VENDORS.get(vendor, vendor), os.path.basename(os.readlink(drv)) if os.path.islink(drv) else None))
    return found


def graphics_summary():
    """The drivers in use, and mos-gpu-driver's choice for NVIDIA cards (System Info shows the same)."""
    cards = graphics_drivers()
    used = ", ".join(f"{drv or 'no driver'} ({maker})" for maker, drv in cards) or "no graphics card found"
    want = {"nvidia": "nvidia, NVIDIA's own", "open": "nouveau, the open one"}.get(c.output("mos-gpu-driver"))
    return used + (f"; driver for NVIDIA cards: {want}" if want else "") + ". Details: mos-gpu-driver --help"


def force_gpu(driver):
    """How to make the next start use this graphics driver."""
    if c.installed():
        return f"`mos-config set graphics.driver {driver}`"
    return f"meccanicos.gpu={driver} at the start (in the boot menu press e, or Tab, and add it)"


def check_display(reset=False):
    probs = []
    want = c.output("mos-gpu-driver")
    loaded = c.output("lsmod")
    if want == "nvidia" and not re.search(r"^nvidia\b", loaded, re.M):
        probs.append(Problem("display", "the NVIDIA driver should be in use, but it isn't loaded",
                             advice=f"restart; if it persists, try {force_gpu('open')}"))
    renderer = re.search(r"OpenGL renderer string: (.+)", c.output("glxinfo", "-B"))
    if renderer and re.search(r"llvmpipe|softpipe", renderer.group(1)) and not os.path.exists("/sys/class/drm/card0-Virtual-1"):
        probs.append(Problem("display", "graphics run without hardware acceleration (slow)",
                             advice=f"the driver didn't start: try {force_gpu('nvidia')} (or open), "
                                    "or mos-doctor --report to ask for help"))
    line = next((l for l in c.output("xrandr", "--query").splitlines() if " connected" in l), "")
    px = re.search(r"(\d+)x(\d+)\+", line)
    mm = re.search(r"(\d+)mm x (\d+)mm", line)
    dpi_now = int(c.output("xfconf-query", "-c", "xsettings", "-p", "/Xft/DPI") or 96)
    # A virtual machine's screen (Virtual-1) reports a made-up size, as mos-hidpi knows.
    if px and mm and int(mm.group(1)) > 0 and int(mm.group(2)) > 0 and not line.startswith("Virtual"):
        # Along the diagonal, as mos-hidpi: pixels are after rotation, mm before.
        dpi = math.hypot(*map(int, px.groups())) * 25.4 / math.hypot(*map(int, mm.groups()))
        if dpi >= 135 and dpi_now <= 96:
            probs.append(Problem("display", f"a sharp screen ({dpi:.0f} dpi) shown at normal size: text is tiny",
                                 lambda: c.run("mos-hidpi", "--force", check=True), "scale it up to fit"))
        elif dpi < 120 and dpi_now >= 144:
            probs.append(Problem("display", "everything is shown larger than this screen needs",
                                 lambda: c.run("mos-config", "set", "display.scale", "1", check=True),
                                 "back to normal size"))
    xlog = os.path.join(c.HOME, ".local/share/xorg/Xorg.0.log")
    if os.path.exists(xlog):
        errors = [l for l in open(xlog, errors="replace") if "(EE)" in l and "Failed to load module" not in l]
        if errors:
            probs.append(Problem("display", f"the display server reported errors: {errors[-1].strip()[:90]}",
                                 advice="mos-doctor --report collects them to ask for help"))
    if reset:
        probs.append(Problem("display", "reset requested", reset_desktop,
                             "restart the window manager and the desktop (clears leftover menu shadows "
                             "and menus that no longer open) and forget screen arrangements"))
    return probs


# ---- disk ---------------------------------------------------------------------------
def check_disk(reset=False):
    probs = []
    for path, name in (("/", "the system disk"), (c.HOME, "your home")):
        st = os.statvfs(path)
        free = st.f_bavail * st.f_frsize
        total = st.f_blocks * st.f_frsize
        if total and free / total < 0.05:
            gb = free / 2**30
            fix = None
            if c.installed() and path == "/":
                fix = lambda: c.run("nix-collect-garbage", "--delete-older-than", "30d", sudo=True, check=True, timeout=1800)
            probs.append(Problem("disk", f"{name} is almost full ({gb:.1f} GB free)", fix,
                                 "remove system versions older than 30 days (you can no longer start them) "
                                 "and unused downloads",
                                 None if fix else "empty the trash (trash-empty) and delete what you don't need"))
            break
    return probs


# ---- logins ---------------------------------------------------------------------------
def check_logins(reset=False):
    """Disconnected on purpose, SSH logins from somewhere new, SSH under attack
    (mos-logins reads the journal)."""
    probs = []
    if c.output("nmcli", "networking").strip() == "disabled":
        probs.append(Problem("logins", "every network is off (Disconnect)",
                             lambda: c.run("mos-logins", "reconnect", check=True), "reconnect"))
    week = c.output("mos-logins", "list", "7").splitlines()
    new = [l for l in week if l.endswith("(new)")]
    if new:
        probs.append(Problem("logins", f"{len(new)} SSH login(s) from an address or key not seen before this week",
                             advice="see who in Logins (mos-logins); if it was you: mos-logins trust ADDRESS"))
    day = c.output("mos-logins", "list", "1").splitlines()
    fails = sum("SSH attempt failed" in l for l in day)
    if fails >= 100:
        probs.append(Problem("logins", f"SSH had {fails} failed logins from other computers today",
                             advice="they can't get in with a key only, and sshguard blocks them; if you never log "
                                    "in from elsewhere: mos-config set security.ssh off"))
    return probs


# ---- post-quantum ---------------------------------------------------------------------
PQ_KEX = ("mlkem768x25519-sha256", "sntrup761x25519-sha512", "sntrup761x25519-sha512@openssh.com")
FLEET_JWE = "/etc/secrets/meccanicos/cryptroot.jwe"
FLEET_STATE = "/var/lib/mos-fleet"
FLEET_RECOVERY = FLEET_STATE + "/recovery.age"  # the recovery key, encrypted for the fleet's admins


def sshd_kex(text):
    """The KexAlgorithms sshd's configuration sets (lower case), or None when it leaves the default."""
    for line in text.splitlines():
        words = line.split(None, 1)
        if len(words) == 2 and words[0].lower() == "kexalgorithms":
            return [k.strip() for k in words[1].lower().split(",") if k.strip()]
    return None


def b64json(part):
    import base64
    import json
    return json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))


def clevis_pins(jwe):
    """(threshold, [pins]) of a clevis JWE (compact form), read from its header: no secret needed."""
    head = b64json(jwe.strip().split(".")[0]).get("clevis", {})
    if head.get("pin") != "sss":
        return 1, [head.get("pin", "?")]
    sss = head.get("sss", {})
    return int(sss.get("t", 1)), [clevis_pins(j)[1][0] for j in sss.get("jwe", [])]


def tang_alone(jwe):
    """Can the Tang server alone (elliptic curves: not post-quantum) give the disk key?"""
    t, pins = clevis_pins(jwe)
    return "tang" in pins and (t <= 1 or pins.count("tang") >= t)


def age_stanzas(armored):
    """The kinds of key an age file is encrypted for (X25519, mlkem768x25519, scrypt…),
    read from its header: no secret needed."""
    import base64
    lines = armored.strip().splitlines()
    if not lines or lines[0] != "-----BEGIN AGE ENCRYPTED FILE-----":
        raise ValueError("not an armored age file")
    body = base64.b64decode("".join(x for x in lines[1:] if not x.startswith("-----")))
    head = body.split(b"\n---", 1)[0].decode("ascii")
    if not head.startswith("age-encryption.org/v1\n"):
        raise ValueError("not an age file")
    return [x.split()[1] for x in head.splitlines() if x.startswith("-> ") and len(x.split()) > 1]


def luks_key_bits(dump):
    """{cipher, bits} of a LUKS2 data segment, from cryptsetup luksDump."""
    cipher = re.search(r"^\s*cipher:\s*(\S+)", dump, re.M)
    bits = re.search(r"^\s*Cipher key:\s*(\d+) bits", dump, re.M) or re.search(r"^MK bits:\s*(\d+)", dump, re.M)
    return (cipher.group(1) if cipher else ""), (int(bits.group(1)) if bits else 0)


def openssl_version():
    """(major, minor) of the system's OpenSSL, as this Python (the system's too) was
    built with: the openssl command isn't installed."""
    import ssl
    return ssl.OPENSSL_VERSION_INFO[:2]


def check_pq(reset=False):
    """Post-quantum ready: SSH agrees keys with ML-KEM, disks use 256-bit AES, and a fleet
    computer's disk key doesn't rest on Tang alone, nor its recovery key on classic age keys.
    README, "Post-quantum ready"."""
    probs = []
    if os.path.exists("/etc/ssh/sshd_config"):
        with open("/etc/ssh/sshd_config") as fh:
            kex = sshd_kex(fh.read())
        if kex is None or any(k not in PQ_KEX for k in kex):
            probs.append(Problem("pq", "the SSH server also accepts classical key exchanges (not post-quantum)",
                                 advice="mos-config set security.ssh_pq_only on"))
    for line in c.output("lsblk", "-rno", "PATH,FSTYPE").splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[1] == "crypto_LUKS":
            cipher, bits = luks_key_bits(c.output("cryptsetup", "luksDump", parts[0], sudo=True))
            # XTS splits the key in two: a 256-bit key is AES-128, halved again by a quantum computer.
            if bits and (bits < 256 or ("xts" in cipher and bits < 512)):
                probs.append(Problem("pq", f"{parts[0]} is encrypted with {cipher}, a {bits}-bit key: "
                                           "AES-128 strength, not post-quantum",
                                     advice=f"re-encrypt it with a 512-bit key (cryptsetup reencrypt --key-size 512 "
                                            f"{parts[0]}: hours; back up first)"))
    jwe = c.output("cat", FLEET_JWE, sudo=True) if os.path.exists(FLEET_JWE) else ""
    if jwe:
        try:
            alone = tang_alone(jwe)
        except (ValueError, KeyError, IndexError, TypeError):
            alone = False
        if alone:
            probs.append(Problem("pq", "the disk unlocks with the Tang server alone: someone who keeps this disk "
                                       "could unlock it one day with a quantum computer",
                                 advice="ask the fleet admin to reinstall it with --unlock tpm-pin or fido2 "
                                        "(or Tang with a TPM)"))
    rec = c.output("cat", FLEET_RECOVERY, sudo=True) if os.path.isdir(FLEET_STATE) else ""
    if rec:
        try:
            kinds = age_stanzas(rec)
        except (ValueError, UnicodeDecodeError):
            kinds = []
        if any(k != "mlkem768x25519" for k in kinds):
            probs.append(Problem("pq", "this disk's recovery key, kept by the fleet's admins, is encrypted for classic "
                                       "(X25519) keys: whoever keeps a copy could read it one day with a quantum computer",
                                 advice="nothing to do here; computers installed after every fleet admin has a "
                                        "post-quantum key (mos-fleet admin-key --pq) get a post-quantum one"))
    major, minor = openssl_version()
    if (major, minor) < (3, 5):
        probs.append(Problem("pq", f"OpenSSL {major}.{minor} has no post-quantum key exchange for TLS",
                             advice="update the system (mos-upgrade)"))
    return probs


AREAS = {"network": check_network, "bluetooth": check_bluetooth, "sound": check_sound,
         "display": check_display, "disk": check_disk, "logins": check_logins, "pq": check_pq}
ALIASES = {"wifi": "network", "internet": "network", "net": "network", "bt": "bluetooth",
           "audio": "sound", "video": "display", "screen": "display", "graphics": "display",
           "ssh": "logins", "security": "logins", "quantum": "pq", "post-quantum": "pq"}
LABELS = {"network": "Wi-Fi or internet", "bluetooth": "Bluetooth", "sound": "Sound",
          "display": "Screen or graphics", "disk": "Disk space", "logins": "Logins and SSH",
          "pq": "Post-quantum encryption"}


# ---- report -------------------------------------------------------------------------
REDACT = [
    (re.compile(r"\b([0-9a-f]{2}[:-]){5}[0-9a-f]{2}\b", re.I), "XX:XX:XX:XX:XX:XX"),  # MAC addresses
    (re.compile(r"(serial[^:=\n]*[:=]\s*)\S+", re.I), r"\1<removed>"),
    (re.compile(r"(uuid[^:=\n]*[:=]\s*)\S+", re.I), r"\1<removed>"),
    (re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b"), "x.x.x.x"),
]


def report(path):
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M")
    path = path or os.path.join(c.HOME, f"mos-report-{stamp}.tar.gz")
    parts = {
        "version": ["cat", "/etc/meccanicos/version"],
        "hardware": ["inxi", "-Fxxz", "-c0"],
        "pci": ["lspci", "-nnk"],
        "usb": ["lsusb"],
        "graphics-driver": ["mos-gpu-driver"],
        "glx": ["glxinfo", "-B"],
        "screens": ["xrandr", "--query"],
        "rfkill": ["rfkill"],
        "network": ["nmcli", "general", "status"],
        "network-devices": ["nmcli", "device"],
        "bluetooth": ["bluetoothctl", "show"],
        "sound": ["wpctl", "status"],
        "kernel-log": ["journalctl", "-k", "-b", "--no-pager", "-p", "warning"],
        "system-log": ["journalctl", "-b", "--no-pager", "-p", "err", "-n", "300"],
        "settings": ["mos-config", "list"],
        "checks": [sys.executable, sys.argv[0], "--check"],
    }
    tmp = tempfile.mkdtemp()
    for name, cmd in parts.items():
        _, out = c.run(*cmd, timeout=60)
        for pat, rep in REDACT:
            out = pat.sub(rep, out)
        with open(os.path.join(tmp, name + ".txt"), "w") as f:
            f.write(out + "\n")
    with tarfile.open(path, "w:gz") as tar:
        tar.add(tmp, arcname=f"mos-report-{stamp}")
    shutil.rmtree(tmp)
    c.ok(f"report: {path}")
    c.info("It lists your hardware, settings and recent errors, with serial numbers and")
    c.info("network addresses removed. Look inside before sharing it.")


# ---- main ---------------------------------------------------------------------------
RAN = {}  # area: [(command, exit code, output)] from the last run_checks, for --explain


def run_checks(areas, reset=False):
    found = []
    for a in areas:
        RAN[a] = c.TRACE = []
        try:
            found += AREAS[a](reset)
            # A missing program or a timeout reads as "nothing wrong": say the check is incomplete.
            gone = list(dict.fromkeys(cmd[0] for cmd, code, _ in RAN[a] if code in (124, 127)))
            if gone:
                found.append(Problem(a, f"could not check everything ({', '.join(gone)} missing or too slow)",
                                     advice="try again; if it persists, mos-doctor --report helps ask for help"))
        except Exception as e:  # a check must never stop the others
            found.append(Problem(a, f"could not check ({e})", advice="mos-doctor --report helps ask for help"))
        finally:
            c.TRACE = None
    return found


def explain(area):
    """The commands an area's check ran, with their exit code and first lines."""
    for cmd, code, out in RAN.get(area, []):
        c.info(f"  $ {' '.join(cmd)}  → {code}")
        lines = out.splitlines()
        for line in lines[:3]:
            c.info(f"      {line[:100]}")
        if len(lines) > 3:
            c.info(f"      … {len(lines) - 3} more line(s)")


def still(p):
    """Is p still there? Network and Bluetooth take a few seconds to come back."""
    for wait in (0, 2, 4, 8):
        time.sleep(wait)
        now = run_checks([p.area])
        if not any(q.what == p.what or q.what.startswith("could not check") for q in now):
            return False
        if p.area not in ("network", "bluetooth"):
            break
    return True


def fix(p, force):
    if not p.fix:
        c.info(f"→ {p.advice}" if p.advice else "→ no automatic fix")
        return False
    # Without a terminal nobody answers: fix nothing unless --fix.
    if not force and not (sys.stdin.isatty() and c.ask(f"  Fix: {p.how}?")):
        return False
    try:
        p.fix()
    except (c.Failed, OSError) as e:
        c.bad(f"could not {p.how}: {e}")
        c.log("doctor", f"{p.area}: {p.what} -> {p.how} FAILED: {e}")
        return False
    if p.what != "reset requested" and still(p):
        c.warn(f"done: {p.how}, but the problem is still there")
        c.log("doctor", f"{p.area}: {p.what} -> {p.how} DONE, STILL THERE")
        return False
    c.ok(f"fixed: {p.how}")
    c.log("doctor", f"{p.area}: {p.what} -> {p.how}")
    return True


def main(argv):
    if argv and argv[0] in ("-h", "--help", "help"):
        print(__doc__.strip())
        return 0
    flags = {a for a in argv if a.startswith("--")}
    words = [a for a in argv if not a.startswith("--")]
    unknown = flags - {"--check", "--json", "--fix", "--reset", "--report", "--explain"}
    if unknown:
        raise c.UsageError(f"unknown option {sorted(unknown)[0]} (mos-doctor --help)")
    if "--report" in flags:
        report(words[0] if words else None)
        return 0
    areas = []
    for w in words:
        a = ALIASES.get(w, w)
        if a not in AREAS:
            raise c.UsageError(f"unknown area {w}: one of {', '.join(AREAS)}")
        areas.append(a)
    asked = bool(areas)
    areas = areas or list(AREAS)
    probs = run_checks(areas, "--reset" in flags)
    if "--json" in flags:
        c.print_json([{"area": p.area, "problem": p.what, "fix": p.how, "advice": p.advice} for p in probs])
        return 1 if any(p.what != "reset requested" for p in probs) else 0
    for a in areas:
        mine = [p for p in probs if p.area == a and p.what != "reset requested"]
        (c.bad if mine else c.ok)(f"{LABELS[a]}: " + (f"{len(mine)} problem(s)" if mine else "OK"))
        if a == "display":  # which driver runs the screen, for asking for help
            try:
                c.info(f"graphics driver: {graphics_summary()}")
            except Exception:
                pass
        for p in mine:
            c.info(f"• {p.what}")
        if "--explain" in flags:
            explain(a)
    if "--check" in flags:
        return 1 if any(p.what != "reset requested" for p in probs) else 0
    real = [p for p in probs if p.what != "reset requested"]
    left, changed = [], set()
    for p in probs:
        # A fix in the same area (a restart) may have fixed this one too.
        if p.area in changed and p.fix and p.what != "reset requested" and \
                not any(q.what == p.what for q in run_checks([p.area])):
            continue
        if p.what == "reset requested":
            c.title(f"\nReset {LABELS[p.area].lower()}:")
        else:
            c.title(f"\n{p.what}")
        if fix(p, "--fix" in flags):
            changed.add(p.area)
        elif p.what != "reset requested":
            left.append(p)
    if not real and not asked and "--fix" not in flags:
        i = c.choose("\nNothing obviously wrong. What isn't working?",
                     [LABELS[a] for a in AREAS] + ["Something else"])
        if i is not None and i < len(AREAS):
            area = list(AREAS)[i]
            for p in run_checks([area], reset=True):
                c.title(f"\n{'Reset ' + LABELS[area].lower() if p.what == 'reset requested' else p.what}")
                fix(p, False)
        elif i is not None:
            c.info("mos-doctor --report saves what's needed to ask for help.")
    return 1 if left and "--fix" in flags else 0
