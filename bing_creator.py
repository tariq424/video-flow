"""
bing_creator.py - Bing Image Creator (bing.com/images/create) as a picture rung for the factory.

owner, 2026-12-12: "add bing as a rung", as Video Studio has it. Our own code (Video Studio's is never imported or
shared): a free AI still made on Microsoft's site in the factory's OWN signed-in Chrome profile
(video-flow/profiles/bing_creator, git-ignored). No API, nothing billed per picture.

Sign in once (a visible window opens; sign in with the Microsoft account yourself, then close it):
    python bing_creator.py login
Library:
    import bing_creator; data = bing_creator.generate("prompt ...")   # -> JPEG/PNG bytes, or raises Blocker
"""

import re
import sys
import time
from pathlib import Path

import requests

HERE = Path(__file__).resolve().parent
PROFILE = HERE / "profiles" / "bing_creator"
CREATE_URL = "https://www.bing.com/images/create"
WALL = ("login.live.com", "signup.live.com", "login.microsoftonline.com")
BOX = ["textarea[placeholder*='Describe' i]", "input[placeholder*='Describe' i]", "#sb_form_q", "#sb_form_i"]
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"}


class Blocker(Exception):
    """Needs the owner (sign-in, a bot check, or the site refused the prompt) - never worked around."""


def log(msg):
    print(msg, flush=True)


def _clean_exit_flag():
    """An earlier killed run marks the profile 'Crashed' and Chrome then shows a Restore bubble: mark it clean."""
    p = PROFILE / "Default" / "Preferences"
    try:
        raw = p.read_text(encoding="utf-8", errors="ignore")
        fixed = re.sub(r'("exit_type"\s*:\s*)"Crashed"', r'\1"Normal"', raw)
        fixed = re.sub(r'("exited_cleanly"\s*:\s*)false', r"\1true", fixed)
        if fixed != raw:
            p.write_text(fixed, encoding="utf-8")
    except OSError:
        pass


def _open(onscreen=False):
    from playwright.sync_api import sync_playwright
    PROFILE.mkdir(parents=True, exist_ok=True)
    _clean_exit_flag()
    pw = sync_playwright().start()
    args = ["--lang=en-US", "--no-first-run", "--no-default-browser-check", "--disable-sync", "--hide-crash-restore-bubble",
            "--window-size=1400,1000"]
    if not onscreen:   # a real (headed) window parked off screen: headless Chrome meets more bot walls
        args.append("--window-position=-32000,-32000")
    ctx = pw.chromium.launch_persistent_context(str(PROFILE), channel="chrome", headless=False, locale="en-US", args=args)
    page = ctx.pages[0] if ctx.pages else ctx.new_page()
    page.set_default_timeout(20000)
    return pw, ctx, page


def _visible(page, sel, t=1500):
    try:
        return page.locator(sel).first.is_visible(timeout=t)
    except Exception:
        return False


def _box(page):
    for sel in BOX:
        if _visible(page, sel):
            return page.locator(sel).first
    return None


def _signed_in(page):
    """-> (True/False/None, why). False only on strong evidence (an auth page or a password box)."""
    if any(w in page.url.lower() for w in WALL) or _visible(page, "input[type='password']", 800):
        return False, "sign-in page: " + page.url[:90]
    try:   # Microsoft's account cookie (a "Sign in" link stays on the page even when signed in)
        signed = any(c["name"] in ("_U", "MSPAuth") for c in page.context.cookies("https://www.bing.com"))
    except Exception:
        signed = False
    if not signed:
        return False, "no Microsoft sign-in on this profile"
    if _box(page) or _visible(page, "a:has-text('Rewards'), :text('Rewards')", 800):
        return True, "signed in (Microsoft account cookie; the create page is showing)"
    try:
        if any("challenges.cloudflare.com" in (f.url or "") for f in page.frames) or "verify you are human" in page.locator("body").inner_text()[:1500].lower():
            return None, "a 'verify you are human' check is showing (never clicked by the factory)"
    except Exception:
        pass
    return None, "neither the composer nor a sign-in page showed"


def _wide(page):
    """The page's 'Aspect Ratio' menu set to the widest choice it offers (16:9, else 3:2 as it starts)."""
    try:
        menu = page.locator(":text('Aspect Ratio')").first
        if not menu.is_visible(timeout=1500):
            return
        menu.click(timeout=3000)
        page.wait_for_timeout(800)
        for want in ("16:9", "Landscape", "7:4", "3:2"):
            opt = page.get_by_text(want, exact=True)
            for k in range(opt.count()):
                if opt.nth(k).is_visible():
                    opt.nth(k).click(timeout=3000)
                    log(f"    bing creator: aspect {want}")
                    return
        page.keyboard.press("Escape")
    except Exception:
        pass


def _is_image(b):
    return bool(b) and len(b) > 20000 and (b[:3] == b"\xff\xd8\xff" or b[:8] == b"\x89PNG\r\n\x1a\n"
                                           or (b[:4] == b"RIFF" and b[8:12] == b"WEBP"))


def _results(page, before):
    """Full-size URLs of new Bing-made images (th.bing.com/th/id/OIG...) that were not on the page before submitting."""
    try:
        srcs = page.evaluate("""() => [...document.images].filter(i => i.complete && i.naturalWidth >= 150)
                                  .map(i => i.currentSrc || i.src)""")
    except Exception:
        return []
    out = []
    for s in srcs:
        if not s or s in before or s.startswith("data:"):
            continue
        if "/th/id/OIG" in s:   # Image Creator's own outputs (OIG, OIG1, OIG2 ...)
            full = s.split("?")[0]
            if full not in out:
                out.append(full)
    return out


def generate(prompt, timeout_s=300):
    """One picture for `prompt` -> image bytes (the first of the set Bing makes). Raises Blocker when the owner is
    needed (signed out, a bot check, or Bing refused the prompt)."""
    pw, ctx, page = _open()
    try:
        page.goto(CREATE_URL, wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(4000)
        ok, why = _signed_in(page)
        if ok is not True:
            raise Blocker(f"Bing Image Creator: {why} - run `python bing_creator.py login` and sign in once")
        _wide(page)
        before = set(page.evaluate("() => [...document.images].map(i => i.currentSrc || i.src)"))
        box = _box(page)
        box.click()
        box.fill("")
        page.keyboard.type(prompt[:900], delay=15)
        clicked = False
        for sel in ("button:has-text('Create')", "button:has-text('Generate')", "#create_btn_c", "a#create_btn_c"):
            if _visible(page, sel, 800):
                try:
                    page.locator(sel).first.click(timeout=5000)
                    clicked = True
                    break
                except Exception:
                    continue
        if not clicked:
            page.keyboard.press("Enter")
        t0 = time.time()
        while time.time() - t0 < timeout_s:
            page.wait_for_timeout(5000)
            try:
                body = page.locator("body").inner_text()[:4000].lower()
            except Exception:
                body = ""
            if any(k in body for k in ("content warning", "this prompt has been blocked", "can't create", "unsafe image content",
                                       "against our content policy")):
                raise Blocker("Bing Image Creator refused this prompt (content policy)")
            urls = _results(page, before)
            for u in urls:
                try:
                    data = requests.get(u, headers=UA, timeout=60).content
                except Exception:
                    continue
                if _is_image(data):
                    log(f"    bing creator: picture after {int(time.time() - t0)} s")
                    return data
        raise Blocker(f"Bing Image Creator made no picture in {timeout_s} s")
    finally:
        _close(pw, ctx, page)


def _kill_profile_chrome():
    import subprocess
    subprocess.run(["powershell", "-NoProfile", "-Command",
                    "Get-CimInstance Win32_Process -Filter \"Name='chrome.exe'\" | Where-Object { $_.CommandLine -like '*profiles\\bing_creator*' } "
                    "| ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"],
                   capture_output=True, timeout=60)


def _close(pw, ctx, page):
    """Leave the page first (Bing's create page can hold the window open), then close - never waiting forever.
    2026-12-13: the close runs on THIS thread (sync Playwright stopped from another thread leaves its event loop behind,
    and every later Playwright start - the next Bing still, the Flow batch - fails "Sync API inside the asyncio loop").
    A watchdog thread only ends this profile's Chrome when the close hangs, which lets ctx.close() return."""
    import threading
    done = threading.Event()
    def watchdog():
        if not done.wait(45):
            _kill_profile_chrome()
            log("    bing creator: the browser did not close - ended it")
    threading.Thread(target=watchdog, daemon=True).start()
    try:
        try:
            page.goto("about:blank", timeout=10000)
        except Exception:
            pass
        try:
            ctx.close()
        except Exception:
            pass
    finally:
        done.set()
        try:
            pw.stop()
        except Exception:
            pass


def login():
    """A visible window on the create page for the owner to sign in; closes itself once signed in (or after 10 min)."""
    pw, ctx, page = _open(onscreen=True)
    try:
        page.goto(CREATE_URL, wait_until="domcontentloaded", timeout=60000)
        print("Sign in with your Microsoft account in the window that opened (the factory never types passwords).", flush=True)
        t0 = time.time()
        while time.time() - t0 < 600:
            page.wait_for_timeout(5000)
            try:
                if "images/create" in page.url and _signed_in(page)[0] is True:
                    print("signed in - Bing Image Creator is ready for the factory", flush=True)
                    page.wait_for_timeout(3000)
                    return True
            except Exception:
                if not ctx.pages:
                    break
        print("not signed in yet - run this again when you are ready", flush=True)
        return False
    finally:
        try:
            ctx.close()
        except Exception:
            pass
        pw.stop()


def status():
    pw, ctx, page = _open()
    try:
        page.goto(CREATE_URL, wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(4000)
        ok, why = _signed_in(page)
        print(("signed in" if ok else "NOT signed in" if ok is False else "unknown") + ": " + why)
        return ok
    finally:
        _close(pw, ctx, page)


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "login":
        login()
    elif cmd == "status":
        status()
    elif cmd == "try" and len(sys.argv) > 3:
        Path(sys.argv[3]).write_bytes(generate(sys.argv[2]))
        print("saved", sys.argv[3])
    else:
        raise SystemExit(__doc__)
