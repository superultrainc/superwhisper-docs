#!/usr/bin/env python3
"""Watch Superwhisper while a person clicks through it, and save a still of
every screen they pause on: the app window plus a fixed margin of real desktop.

  scripts/watch-shots.py run [--pad 160] [--hold 1.2] [--no-center]
  scripts/watch-shots.py desk clean     hide desktop icons and widgets
  scripts/watch-shots.py desk restore   put them back as they were

How `run` works:
  1. About twice a second it grabs the main display through cua-driver
     (`get_desktop_state`, lossless 2x PNG). The terminal needs no Screen
     Recording permission; the CuaDriver daemon has it.
  2. The anchor is the frontmost Superwhisper window larger than 200x100 pt.
     Popups and menus that overlap it are added to the shot.
  3. When the window content changes and then holds still for --hold seconds,
     it crops the window plus --pad points of desktop on each side and saves
     it. A screen that matches an earlier still is skipped.
  4. With centering on (the default), each new window is moved to the middle of
     the screen once, so every still shows the same part of the wallpaper.
  5. A still is skipped, with a warning, when another app's window or the menu
     bar falls inside the crop.

Stills go to captures/watch/<session>/ with index.jsonl (time, window, region,
app version). That folder is gitignored. Pick the keepers, then move them into
captures/ and images/ with optimize-images.py as usual.

Keep the window on the built-in display. Use a still wallpaper, not a moving one.
Stop with Ctrl-C.
"""
import argparse, datetime as dt, json, subprocess, sys, tempfile, time
from pathlib import Path

from PIL import Image, ImageChops, ImageStat

ROOT = Path(__file__).resolve().parent.parent
OUT_BASE = ROOT / "captures" / "watch"
DESK_STATE = Path.home() / ".cache" / "superwhisper-docs-desk-state.json"
DRIVER = "/Applications/CuaDriver.app/Contents/MacOS/cua-driver"
MENU_BAR = 33     # pt, top of the main display
DOCK_CLEAR = 80   # pt kept free at the bottom for the Dock
IGNORED_OWNERS = {"Dock"}

JXA = r"""
ObjC.import('CoreGraphics');
var l=ObjC.deepUnwrap(ObjC.castRefToObject($.CGWindowListCopyWindowInfo(1|16,0)));
JSON.stringify(l.map(w=>({id:w.kCGWindowNumber,pid:w.kCGWindowOwnerPID,owner:w.kCGWindowOwnerName||"",
 layer:w.kCGWindowLayer,alpha:w.kCGWindowAlpha,x:w.kCGWindowBounds.X,y:w.kCGWindowBounds.Y,
 w:w.kCGWindowBounds.Width,h:w.kCGWindowBounds.Height})))
"""


# ---------- geometry ----------

def rect(w):
    return (w["x"], w["y"], w["x"] + w["w"], w["y"] + w["h"])


def grow(r, p):
    return (r[0] - p, r[1] - p, r[2] + p, r[3] + p)


def union(a, b):
    return (min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3]))


def hits(a, b):
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def fit(r, area):
    """Shift r inside area; shrink only when it is larger than area."""
    x0, y0, x1, y1 = r
    ax0, ay0, ax1, ay1 = area
    w, h = min(x1 - x0, ax1 - ax0), min(y1 - y0, ay1 - ay0)
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    x0 = min(max(cx - w / 2, ax0), ax1 - w)
    y0 = min(max(cy - h / 2, ay0), ay1 - h)
    return (round(x0), round(y0), round(x0 + w), round(y0 + h))


# ---------- system ----------

def driver(tool, args):
    r = subprocess.run([DRIVER, "call", tool, json.dumps(args)], capture_output=True, text=True)
    if r.returncode:
        raise RuntimeError(f"cua-driver {tool}: {r.stderr.strip() or r.stdout.strip()}")
    return json.loads(r.stdout) if r.stdout.strip().startswith("{") else {}


def ensure_driver():
    if subprocess.run([DRIVER, "status"], capture_output=True).returncode:
        subprocess.run(["open", "-n", "-g", "-a", "CuaDriver", "--args", "serve"], check=True)
        for _ in range(20):
            if subprocess.run([DRIVER, "status"], capture_output=True).returncode == 0:
                return
            time.sleep(0.25)
        sys.exit("cua-driver daemon did not start")


def windows():
    out = subprocess.run(["osascript", "-l", "JavaScript", "-e", JXA], capture_output=True, text=True, check=True)
    return json.loads(out.stdout)  # front to back


def app_version():
    out = subprocess.run(["ps", "-axo", "comm"], capture_output=True, text=True).stdout
    for line in out.splitlines():
        if line.endswith("superwhisper.app/Contents/MacOS/superwhisper"):
            plist = Path(line).parent.parent / "Info.plist"
            v = subprocess.run(["plutil", "-extract", "CFBundleShortVersionString", "raw", str(plist)],
                               capture_output=True, text=True)
            return v.stdout.strip() or "unknown"
    return "unknown"


# ---------- run ----------

def is_sw(w):
    return "superwhisper" in w["owner"].lower()


def pick(wins, screen):
    """Anchor window, the window-area rect (anchor + overlapping popups), and every Superwhisper rect."""
    sw = [w for w in wins if is_sw(w) and w["alpha"] > 0 and hits(rect(w), screen)]
    anchors = [w for w in sw if w["w"] >= 200 and w["h"] >= 100 and w["layer"] < 100]
    if not anchors:
        return None, None
    a = anchors[0]
    area = rect(a)
    for w in sw:
        if w is not a and hits(rect(w), grow(rect(a), 40)):
            area = union(area, rect(w))
    return a, area


def intruders(wins, region):
    return sorted({w["owner"] or "?" for w in wins
                   if not is_sw(w) and w["owner"] not in IGNORED_OWNERS and w["layer"] >= 0
                   and w["alpha"] > 0 and hits(rect(w), region)})


def thumb(img, box):
    return img.crop(box).convert("L").resize((160, 100))


def diff(a, b):
    if a is None or b is None:
        return 1.0
    return ImageStat.Stat(ImageChops.difference(a, b)).mean[0] / 255


def run(ns):
    ensure_driver()
    size = driver("get_screen_size", {})
    W, H, S = size["width"], size["height"], size["scale_factor"]
    screen = (0, 0, W, H)
    usable = (0, MENU_BAR, W, H - DOCK_CLEAR)
    session = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    out = OUT_BASE / session
    out.mkdir(parents=True, exist_ok=True)
    version = app_version()
    print(f"watching Superwhisper {version} on {W}x{H} pt @{S}x -> {out.relative_to(ROOT)}")
    print("pause ~2 s on each screen. Ctrl-C to stop.")

    centered, saved, last_warn = set(), [], None
    prev, stable_since, n = None, None, 0
    frame = Path(tempfile.mkdtemp()) / "desk.png"
    try:
        while True:
            t0 = time.time()
            wins = windows()
            anchor, area = pick(wins, screen)
            if not anchor:
                prev = stable_since = None
                time.sleep(ns.interval)
                continue
            if ns.center and anchor["id"] not in centered:
                centered.add(anchor["id"])
                ux0, uy0, ux1, uy1 = usable
                x = round((ux0 + ux1 - anchor["w"]) / 2)
                y = round((uy0 + uy1 - anchor["h"]) / 2)
                if (round(anchor["x"]), round(anchor["y"])) != (x, y):
                    try:
                        driver("set_window_frame", {"pid": anchor["pid"], "window_id": anchor["id"],
                                                    "x": x, "y": y, "width": anchor["w"], "height": anchor["h"]})
                    except RuntimeError as e:
                        print(f"  could not center window {anchor['id']}: {e}")
                    prev = stable_since = None
                    continue
            region = fit(grow(area, ns.pad), usable)
            driver("get_desktop_state", {"screenshot_out_file": str(frame)})
            img = Image.open(frame)
            px = lambda r: tuple(round(v * S) for v in r)
            sig = thumb(img, px(area))
            now = time.time()
            if diff(sig, prev) > ns.still:
                prev, stable_since = sig, now
            elif stable_since and now - stable_since >= ns.hold:
                if all(diff(sig, s) > ns.new for s in saved):
                    bad = intruders(wins, region)
                    if bad:
                        if bad != last_warn:
                            print(f"  waiting: {', '.join(bad)} inside the shot. Move it away.")
                            last_warn = bad
                        time.sleep(ns.interval)
                        continue  # keep this pause armed until the shot is clear
                    else:
                        n += 1
                        name = f"{n:03d}-{dt.datetime.now().strftime('%H%M%S')}.png"
                        img.crop(px(region)).save(out / name)
                        saved.append(sig)
                        last_warn = None
                        rec = {"file": name, "time": dt.datetime.now().isoformat(timespec="seconds"),
                               "version": version, "window_id": anchor["id"], "layer": anchor["layer"],
                               "window": [round(v) for v in rect(anchor)], "area": [round(v) for v in area],
                               "region": list(region), "pad": ns.pad, "scale": S}
                        with open(out / "index.jsonl", "a") as f:
                            f.write(json.dumps(rec) + "\n")
                        print(f"  saved {name}  window {anchor['w']:.0f}x{anchor['h']:.0f}")
                stable_since = None  # one save per pause
            time.sleep(max(0, ns.interval - (time.time() - t0)))
    except KeyboardInterrupt:
        print(f"\n{n} stills in {out.relative_to(ROOT)}")


# ---------- desk ----------

DESK_KEYS = [("com.apple.finder", "CreateDesktop", False, "Finder"),
             ("com.apple.WindowManager", "StandardHideWidgets", True, "WindowManager")]


def read_bool(domain, key):
    r = subprocess.run(["defaults", "read", domain, key], capture_output=True, text=True)
    return None if r.returncode else r.stdout.strip() in ("1", "true", "YES")


def write_bool(domain, key, value):
    if value is None:
        subprocess.run(["defaults", "delete", domain, key], capture_output=True)
    else:
        subprocess.run(["defaults", "write", domain, key, "-bool", "true" if value else "false"], check=True)


def desk(ns):
    if ns.action == "clean":
        if DESK_STATE.exists():
            sys.exit(f"already clean (state in {DESK_STATE}). Run `desk restore` first.")
        state = {f"{d} {k}": read_bool(d, k) for d, k, _, _ in DESK_KEYS}
        DESK_STATE.parent.mkdir(parents=True, exist_ok=True)
        DESK_STATE.write_text(json.dumps(state, indent=2))
        for d, k, v, _ in DESK_KEYS:
            write_bool(d, k, v)
    else:
        if not DESK_STATE.exists():
            sys.exit("nothing to restore")
        state = json.loads(DESK_STATE.read_text())
        for d, k, _, _ in DESK_KEYS:
            write_bool(d, k, state.get(f"{d} {k}"))
        DESK_STATE.unlink()
    for proc in {p for *_, p in DESK_KEYS}:
        subprocess.run(["killall", proc], capture_output=True)
    print("desktop cleaned: icons and widgets hidden" if ns.action == "clean" else "desktop restored: icons and widgets as before")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(required=True)
    r = sub.add_parser("run")
    r.add_argument("--pad", type=int, default=160, help="desktop margin around the window, in points (default 160)")
    r.add_argument("--hold", type=float, default=1.2, help="seconds a screen must hold still (default 1.2)")
    r.add_argument("--interval", type=float, default=0.5, help="seconds between checks (default 0.5)")
    r.add_argument("--still", type=float, default=0.004, help="max change between checks that counts as still")
    r.add_argument("--new", type=float, default=0.01, help="min change from every saved still to save again")
    r.add_argument("--no-center", dest="center", action="store_false", help="leave windows where they are")
    r.set_defaults(f=run)
    d = sub.add_parser("desk")
    d.add_argument("action", choices=["clean", "restore"])
    d.set_defaults(f=desk)
    ns = ap.parse_args()
    ns.f(ns)


if __name__ == "__main__":
    main()
