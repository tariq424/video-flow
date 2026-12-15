"""
grok_profile.py - the factory's own signed-in Chrome profile for Grok (grok.com).

owner, 2026-12-14: "start chrome login for grok". Like bing_creator's profile: a separate Chrome profile
(video-flow/profiles/grok, git-ignored) that the owner signs in to once, by hand; the factory never types passwords.

    python grok_profile.py login    # a visible window on grok.com: sign in yourself, then close the window
    python grok_profile.py status   # signed in or not (a window parked off screen)
    python grok_profile.py try "<prompt>" out.jpg   # one picture by hand
Library (the picture ladder's Grok rung, owner 2026-12-14 "add the rung"):
    import grok_profile; data = grok_profile.generate("prompt ...")   # -> image bytes, or raises Blocker
"""

import re
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
PROFILE = HERE / "profiles" / "grok"
URL = "https://grok.com/"
SIGN_IN = re.compile(r"^\s*(sign in|log in|sign up)\s*$", re.I)


def _open(onscreen=False):
    from playwright.sync_api import sync_playwright
    PROFILE.mkdir(parents=True, exist_ok=True)
    pw = sync_playwright().start()
    args = ["--lang=en-US", "--no-first-run", "--no-default-browser-check", "--disable-sync", "--hide-crash-restore-bubble",
            "--window-size=1400,1000"]
    if not onscreen:
        args.append("--window-position=-32000,-32000")
    ctx = pw.chromium.launch_persistent_context(str(PROFILE), channel="chrome", headless=False, locale="en-US", args=args)
    page = ctx.pages[0] if ctx.pages else ctx.new_page()
    page.set_default_timeout(20000)
    return pw, ctx, page


def _signed_in(page):
    """True when grok.com shows no Sign in / Log in button, False when it does, None when it cannot tell."""
    try:
        if "accounts.x.ai" in page.url or "/sign-in" in page.url:
            return False
        for el in page.locator("a, button").all()[:200]:
            if SIGN_IN.match(el.inner_text(timeout=500) or ""):
                return False
        return True
    except Exception:
        return None


def _chrome():
    import os, shutil
    for p in (os.path.expandvars(r"%ProgramFiles%\Google\Chrome\Application\chrome.exe"),
              os.path.expandvars(r"%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe"),
              os.path.expandvars(r"%LocalAppData%\Google\Chrome\Application\chrome.exe")):
        if Path(p).is_file():
            return p
    return shutil.which("chrome") or "chrome"


def login():
    """Plain Chrome (no automation attached) on grok.com in this profile, for the owner to sign in; returns when they
    close the window (or after 20 min). Google / X sign-in refuses a browser driven by automation, so none is attached
    here (2026-12-14: the first two tries under Playwright never kept a sign-in)."""
    import subprocess
    PROFILE.mkdir(parents=True, exist_ok=True)
    proc = subprocess.Popen([_chrome(), f"--user-data-dir={PROFILE}", "--no-first-run", "--no-default-browser-check",
                             "--window-position=80,60", "--window-size=1300,900", "--new-window", URL])   # on screen: a status check parks its window off screen and Chrome remembers it
    print("Sign in to Grok in the window that opened (the factory never types passwords). Close it when done.", flush=True)
    try:
        proc.wait(timeout=1200)
    except subprocess.TimeoutExpired:
        print("20 minutes are up - checking anyway (the window stays open)", flush=True)
    for _ in range(30):   # Chrome holds the profile for a few seconds after its window closes
        if not (PROFILE / "lockfile").exists():
            break
        time.sleep(1)
    time.sleep(2)
    ok = status()   # checked afresh once the page has settled
    print("signed in - the Grok profile is ready" if ok else "not signed in yet - run this again when you are ready",
          flush=True)
    return bool(ok)


def status():
    pw, ctx, page = _open()
    try:
        page.goto(URL, wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(8000)
        ok = _signed_in(page)
        print("signed in" if ok else "NOT signed in" if ok is False else "unknown")
        return ok
    finally:
        try:
            ctx.close()
        except Exception:
            pass
        pw.stop()


class Blocker(Exception):
    """Grok cannot be used now (signed out, refused, limit reached): the run stops asking it."""


def generate(prompt, timeout=150):
    """One picture from Grok in the factory's signed-in profile -> image bytes. The picture comes as a file under
    assets.grok.com/users/.../generated/ (not an <img>), so it is taken from the page's own download; the last and
    largest one wins (the page fetches smaller previews first). Asked in a Private chat when that is offered, so the
    owner's chat list is not filled with factory requests."""
    pw, ctx, page = _open()
    got = []

    def on_resp(r):
        try:
            if "/generated/" in r.url and r.headers.get("content-type", "").startswith("image/"):
                got.append((time.time(), r.body()))
        except Exception:
            pass
    page.on("response", on_resp)
    try:
        page.goto(URL, wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(5000)
        if _signed_in(page) is False:
            raise Blocker("Grok is signed out - run: python grok_profile.py login")
        try:
            page.get_by_role("button", name=re.compile(r"^\s*Private\s*$", re.I)).first.click(timeout=4000)
            page.wait_for_timeout(1500)
        except Exception:
            pass
        box = page.locator("[contenteditable=true], textarea").first
        box.click()
        page.keyboard.type("Generate one image (no text in it): " + " ".join(str(prompt).split())[:1500]
                           + " Landscape 16:9.", delay=2)
        page.keyboard.press("Enter")
        t0, last = time.time(), 0
        while time.time() - t0 < timeout:
            page.wait_for_timeout(3000)
            if got:
                last = got[-1][0]
                if time.time() - last > 10:   # no newer version for 10 s: done
                    break
            else:
                try:
                    txt = (page.locator("body").inner_text(timeout=3000) or "").lower()
                except Exception:
                    txt = ""
                if any(k in txt for k in ("rate limit", "limit reached", "reached your", "upgrade to", "try again later")):
                    raise Blocker("Grok: image limit reached for now")
                if any(k in txt for k in ("can't generate", "cannot generate", "unable to generate", "against our")):
                    raise Blocker("Grok: content policy - refused this prompt")
        if not got:
            raise RuntimeError(f"no picture from Grok in {timeout} s")
        return max((b for _, b in got[-4:]), key=len)
    finally:
        try:
            ctx.close()
        except Exception:
            pass
        pw.stop()


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "login":
        login()
    elif cmd == "status":
        status()
    elif cmd == "try" and len(sys.argv) >= 4:
        Path(sys.argv[3]).write_bytes(generate(sys.argv[2]))
        print("saved", sys.argv[3])
    else:
        raise SystemExit(__doc__)
