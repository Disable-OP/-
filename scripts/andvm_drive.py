#!/usr/bin/env python3
"""Drive AndVM inside ReDroid over ADB.

The UI is obfuscated, so this uses uiautomator text/content-desc rather than
class names or fixed coordinates.
"""
import argparse
import os
import re
import subprocess
import sys
import time
import xml.etree.ElementTree as ET

ANDVM = "com.lerist.andvm"
MAIN = f"{ANDVM}/a.i.b"
IMPORT = f"{ANDVM}/a.o.a"


class ADB:
    def __init__(self, serial):
        self.serial = serial

    def run(self, args, timeout=180, binary=False):
        return subprocess.run(
            ["adb", "-s", self.serial] + args,
            capture_output=True,
            text=not binary,
            timeout=timeout,
        )

    def sh(self, cmd, timeout=180):
        return self.run(["shell", cmd], timeout=timeout)

    def out(self, cmd, timeout=180):
        return self.sh(cmd, timeout=timeout).stdout or ""

    def wake(self):
        self.sh("input keyevent KEYCODE_WAKEUP")
        self.sh("wm dismiss-keyguard")

    def dump(self):
        for _ in range(5):
            r = self.sh("uiautomator dump /sdcard/window.xml", timeout=45)
            blob = (r.stdout or "") + (r.stderr or "")
            if "dumped" not in blob.lower() and r.returncode != 0:
                time.sleep(1)
                continue
            xml = self.out("cat /sdcard/window.xml")
            if xml.lstrip().startswith("<?xml"):
                try:
                    return ET.fromstring(xml)
                except ET.ParseError:
                    pass
            time.sleep(1)
        return None

    def nodes(self):
        root = self.dump()
        if root is None:
            return []
        result = []
        for node in root.iter("node"):
            result.append({k: node.get(k, "") for k in
                           ("text", "content-desc", "resource-id", "class",
                            "clickable", "bounds")})
        return result

    def text(self):
        return " ".join((n["text"] + " " + n["content-desc"]) for n in self.nodes())

    def find(self, needle, timeout=20):
        needle = needle.lower()
        end = time.time() + timeout
        while time.time() < end:
            for n in self.nodes():
                hay = (n["text"] + " " + n["content-desc"]).lower()
                if needle in hay:
                    return n
            time.sleep(1)
        return None

    def tap_node(self, node):
        m = re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", node["bounds"])
        if not m:
            return False
        x = (int(m.group(1)) + int(m.group(3))) // 2
        y = (int(m.group(2)) + int(m.group(4))) // 2
        self.sh(f"input tap {x} {y}")
        return True

    def tap(self, needle, timeout=5):
        node = self.find(needle, timeout)
        if node:
            print(f"  tap {needle!r} at {node['bounds']}", flush=True)
            return self.tap_node(node)
        return False

    def tap_any(self, needles, timeout=3):
        for needle in needles:
            if self.tap(needle, timeout=timeout):
                return needle
        return None

    def tap_exact(self, label, timeout=5):
        end = time.time() + timeout
        while time.time() < end:
            for n in self.nodes():
                hay = (n["text"].strip() + " " + n["content-desc"].strip()).strip()
                if hay == label:
                    print(f"  tap exact {label!r} at {n['bounds']}", flush=True)
                    return self.tap_node(n)
            time.sleep(1)
        return False

    def screenshot(self, path):
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        r = self.run(["exec-out", "screencap", "-p"], binary=True)
        if r.returncode == 0 and r.stdout:
            with open(path, "wb") as fh:
                fh.write(r.stdout)
            print(f"  shot {path}", flush=True)

    def logcat(self, path, clear=False):
        if clear:
            self.sh("logcat -c")
        r = self.run(["logcat", "-d", "-v", "threadtime"], timeout=180)
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        with open(path, "w") as fh:
            fh.write(r.stdout or "")


def shot(adb, outdir, name):
    adb.screenshot(os.path.join(outdir, name))


def launch(adb, outdir, name):
    adb.sh(f"am force-stop {ANDVM}")
    r = adb.sh(f"am start -W -n {MAIN}")
    print((r.stdout or "").strip()[:500], flush=True)
    time.sleep(5)
    shot(adb, outdir, name)


def dismiss_release_notes(adb, outdir, tag):
    def save_ui(suffix):
        r = adb.run(["exec-out", "cat", "/sdcard/window.xml"], binary=True)
        if r.returncode == 0 and r.stdout:
            with open(os.path.join(outdir, f"ui-{tag}-{suffix}.xml"), "wb") as fh:
                fh.write(r.stdout)
    save_ui("before")
    for cmd, name in ((["shell", "dumpsys", "window", "windows"], "windows"),
                      (["shell", "dumpsys", "activity", "top"], "activity-top")):
        r = adb.run(cmd, timeout=60)
        with open(os.path.join(outdir, f"{name}.txt"), "w") as fh:
            fh.write(r.stdout or "")
    for attempt in range(8):
        text = adb.text().lower()
        if not ("v0.0.10 beta" in text or "system cloning" in text):
            return attempt > 0
        for label in ("Got it", "I understand", "Continue", "Close", "OK",
                      "Agree", "Start"):
            if adb.tap(label, timeout=1):
                time.sleep(2)
                shot(adb, outdir, f"00b-{tag}.png")
                return True
        adb.sh("input tap 50 1200")
        time.sleep(1)
        adb.sh("input swipe 540 1500 540 400 1000")
        time.sleep(2)
    adb.sh("input keyevent 66")
    adb.sh("input tap 50 1200")
    adb.sh("input tap 540 2300")
    adb.sh("input keyevent 4")
    adb.sh("input keyevent 4")
    time.sleep(1)
    shot(adb, outdir, f"00b-{tag}.png")
    return True


def import_rom(adb, outdir, uri, mime, wait_s):
    adb.wake()
    adb.sh("settings put secure immersive_mode_confirmations confirmed")
    adb.sh(f"am force-stop {ANDVM}")
    time.sleep(2)

    candidates = [(uri, mime)]
    if not uri.startswith("file://"):
        candidates.append(
            ("file:///sdcard/Download/BoyKisserUI95_system.img",
             "application/x-raw-disk-image"))
    for candidate_uri, candidate_mime in candidates:
        print(f"open import intent: {candidate_uri}", flush=True)
        r = adb.sh(
            f'am start -W -a android.intent.action.VIEW -d "{candidate_uri}" '
            f'-t "{candidate_mime}" -n {IMPORT} --grant-read-uri-permission')
        print((r.stdout or "").strip()[:800], flush=True)
        time.sleep(8)
        dismiss_release_notes(adb, outdir, "import-dismissed")
        shot(adb, outdir, "01-import-screen.png")
        text = adb.text().lower()
        if any(k in text for k in ("import", "next", "partition", "start")):
            break

    if not adb.tap_exact("Start import", timeout=3):
        for label in ("Next step", "Next", "Continue", "Start import",
                      "Confirm", "OK", "Done"):
            if adb.tap_exact(label, timeout=2):
                time.sleep(3)
                shot(adb, outdir, f"02-{label.replace(' ', '_')}.png")

    end = time.time() + wait_s
    last_shot = 0.0
    while time.time() < end:
        text = adb.text().lower()
        if "import failed" in text or ("failed" in text and "import" in text):
            print("import reported failure", flush=True)
            shot(adb, outdir, "99-import-failed.png")
            adb.logcat(os.path.join(outdir, "logcat-andvm.txt"))
            return False
        if (("import results" in text and "completed" in text)
                or "100.0%" in text or "import complete" in text):
            print("import complete", flush=True)
            shot(adb, outdir, "03-import-complete.png")
            adb.tap_exact("View", timeout=3)
            time.sleep(3)
            shot(adb, outdir, "03-import-view.png")
            adb.tap_exact("Start virtual machine", timeout=5)
            time.sleep(5)
            shot(adb, outdir, "03-import-started.png")
            adb.logcat(os.path.join(outdir, "logcat-andvm.txt"))
            return True
        if "start" in text and "import" not in text and "prepar" not in text:
            print("import screen left; assuming complete", flush=True)
            shot(adb, outdir, "03-after-import.png")
            adb.logcat(os.path.join(outdir, "logcat-andvm.txt"))
            return True
        if time.time() - last_shot > 30:
            shot(adb, outdir, f"progress-{int(time.time())}.png")
            last_shot = time.time()
        time.sleep(10)

    print("import wait timed out", flush=True)
    shot(adb, outdir, "99-import-timeout.png")
    adb.logcat(os.path.join(outdir, "logcat-andvm.txt"))
    return False



def enable_adb_ui(adb, outdir):
    if not adb.tap_exact("Debug", timeout=3):
        return False
    time.sleep(2)
    if not adb.tap_exact("Enable ADB", timeout=3):
        adb.tap_exact("ADB Debugging", timeout=3)
    time.sleep(2)
    adb.tap_any(("Open", "Enable", "OK", "Confirm", "Turn on"), timeout=3)
    time.sleep(3)
    shot(adb, outdir, "10c-adb-enabled.png")
    tree = adb.dump()
    if tree is not None:
        with open(os.path.join(outdir, "ui-vm-debug-enabled.xml"), "w") as fh:
            fh.write(ET.tostring(tree, encoding="unicode"))
    adb.tap_exact("Overview", timeout=3)
    time.sleep(2)
    return True


def start_vm(adb, outdir, wait_s):
    launch(adb, outdir, "10-andvm-main.png")
    if not adb.tap_exact("BoyKisserUI95_system", timeout=3):
        adb.tap("BoyKisserUI95_system", timeout=3)
    time.sleep(3)
    shot(adb, outdir, "10b-vm-detail.png")
    ui = adb.out("uiautomator dump /sdcard/window.xml >/dev/null 2>&1; cat /sdcard/window.xml")
    with open(os.path.join(outdir, "ui-vm-detail.xml"), "w") as fh:
        fh.write(ui)
    for tab in ("Debug", "Settings"):
        if adb.tap_exact(tab, timeout=3):
            time.sleep(2)
            tree = adb.dump()
            if tree is not None:
                with open(os.path.join(outdir, f"ui-vm-{tab.lower()}.xml"), "w") as fh:
                    fh.write(ET.tostring(tree, encoding="unicode"))
            shot(adb, outdir, f"ui-vm-{tab.lower()}.png")
            if tab == "Debug" and adb.tap_exact("Enable ADB", timeout=3):
                time.sleep(2)
                adb.tap_any(("Open", "Enable", "OK", "Confirm", "Turn on"), timeout=3)
                time.sleep(2)
            adb.tap_exact("Overview", timeout=3)
            time.sleep(2)
    started = adb.tap_exact("Start VM", timeout=3)
    if not started:
        started = adb.tap_exact("Start virtual machine", timeout=3)
    if not started:
        adb.tap_any(("Start VM", "Start virtual machine", "Run", "Launch"), timeout=5)
    time.sleep(5)
    shot(adb, outdir, "10b-vm-starting.png")
    enable_adb_ui(adb, outdir)
    guest = None
    for attempt in (1, 2):
        end = time.time() + wait_s
        last_shot = 0.0
        extra_waits = 0
        while time.time() < end:
            guest = try_vm_adb(adb, outdir)
            if guest is not None:
                print("guest ADB is up", flush=True)
                break
            if time.time() - last_shot > 60:
                shot(adb, outdir, f"vm-{attempt}-{int(time.time())}.png")
                last_shot = time.time()
                t = adb.text().lower()
                if "vm failed to start" in t:
                    print("VM reported start failure", flush=True)
                    break
                if "startup is taking longer" in t and extra_waits < 2:
                    print("keeping VM waiting after timeout", flush=True)
                    adb.tap_exact("Keep Waiting", timeout=3)
                    end += 600
                    extra_waits += 1
                elif "package manager is ready" in t or "framework services is ready" in t:
                    enable_adb_ui(adb, outdir)
            time.sleep(20)
        if guest is not None:
            break
        if attempt == 1:
            if not adb.tap_exact("Keep Waiting", timeout=3):
                adb.tap_exact("OK", timeout=3)
            time.sleep(3)
    shot(adb, outdir, "11-vm-final.png")
    r = adb.run(["shell", "dumpsys display"], timeout=60)
    with open(os.path.join(outdir, "dumpsys-display.txt"), "w") as fh:
        fh.write(r.stdout or "")
    r = adb.run(["shell", "dumpsys SurfaceFlinger --list"], timeout=60)
    with open(os.path.join(outdir, "surfaceflinger-list.txt"), "w") as fh:
        fh.write(r.stdout or "")
    for d in range(0, 6):
        r = adb.run(["exec-out", "screencap", "-d", str(d), "-p"], binary=True)
        if r.returncode == 0 and r.stdout:
            with open(os.path.join(outdir, f"display-{d}.png"), "wb") as fh:
                fh.write(r.stdout)
    return True


def try_vm_adb(adb, outdir):
    ports = set(range(5556, 5601))
    for port in sorted(ports):
        if port == 5555:
            continue
        print(f"try VM ADB port {port}", flush=True)
        adb.sh(f"forward tcp:{port} tcp:{port}")
        r = subprocess.run(["adb", "connect", f"localhost:{port}"],
                           capture_output=True, text=True)
        print((r.stdout or "").strip(), flush=True)
        if "connected" not in (r.stdout or "").lower():
            continue
        vm = ADB(f"localhost:{port}")
        boot = vm.out("getprop sys.boot_completed").strip()
        print(f"  boot_completed={boot!r}", flush=True)
        if boot == "1":
            return vm
    return None


def run_tests(vm, outdir):
    lines = []
    props = [
        ("ro.build.display.id", "BoyKisser.UI.9.5"),
        ("ro.product.model", "BoyKisser 9.5"),
        ("ro.boykisser.version", "9.5"),
        ("ro.build.version.release", "17"),
    ]
    for key, expected in props:
        value = vm.out(f"getprop {key}").strip()
        ok = expected in value
        lines.append(f"{'PASS' if ok else 'FAIL'} {key}={value!r} expect {expected!r}")
    checks = [
        ("fonts", "ls /system/fonts | grep -E 'Roboto|OneUISans|SECNum' | head"),
        ("ringtones", "ls /system/media/audio/ringtones | grep -i BK | head"),
        ("overlays", "ls /system/overlay | grep -i BoyKisser"),
        ("boykisser-apps", "pm list packages | grep -i boykisser"),
        ("overlay-state", "cmd overlay list | grep -i BoyKisser | head"),
        ("boot-animation", "ls -l /system/media/bootsamsung.webp"),
        ("wallpaper", "ls -l /system/media/wallpaper_boykisser.webp"),
        ("setup-wizard", "ls -l /system/priv-app/SecSetupWizard_Global/SecSetupWizard_Global.apk"),
    ]
    for name, cmd in checks:
        out = vm.out(cmd).strip()
        lines.append(f"INFO {name}: {out[:800]!r}")
    vm.screenshot(os.path.join(outdir, "20-vm-home.png"))
    vm.logcat(os.path.join(outdir, "logcat-vm.txt"))
    path = os.path.join(outdir, "vm-tests.txt")
    with open(path, "w") as fh:
        fh.write("\n".join(lines) + "\n")
    print("\n".join(lines), flush=True)
    return all(not line.startswith("FAIL") for line in lines)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--serial", default="localhost:5555")
    ap.add_argument("--mode", choices=("import", "start", "test", "all"),
                    default="all")
    ap.add_argument("--rom-uri", default=(
        "content://com.android.externalstorage.documents/document/"
        "primary%3ADownload%2FBoyKisserUI95_system.img"))
    ap.add_argument("--mime", default="application/x-raw-disk-image")
    ap.add_argument("--outdir", default="artifacts")
    ap.add_argument("--import-wait", type=int, default=1800)
    ap.add_argument("--vm-wait", type=int, default=300)
    args = ap.parse_args()

    os.makedirs(args.outdir, exist_ok=True)
    adb = ADB(args.serial)

    if args.mode in ("import", "all"):
        if not import_rom(adb, args.outdir, args.rom_uri, args.mime,
                          args.import_wait):
            sys.exit(1)
    if args.mode in ("start", "all"):
        start_vm(adb, args.outdir, args.vm_wait)
    if args.mode in ("test", "all"):
        vm = try_vm_adb(adb, args.outdir)
        if vm is None:
            print("VM ADB not reachable; screenshots and AndVM logcat only",
                  flush=True)
            adb.screenshot(os.path.join(args.outdir, "21-vm-no-adb.png"))
            if adb.tap("View error details", timeout=3):
                time.sleep(2)
                adb.screenshot(os.path.join(args.outdir, "21-vm-error-details.png"))
                ui = adb.out("uiautomator dump /sdcard/window.xml >/dev/null 2>&1; cat /sdcard/window.xml")
                with open(os.path.join(args.outdir, "21-vm-error-details.xml"), "w") as fh:
                    fh.write(ui)
            adb.logcat(os.path.join(args.outdir, "logcat-andvm-fail.txt"))
        elif not run_tests(vm, args.outdir):
            sys.exit(2)


if __name__ == "__main__":
    main()
