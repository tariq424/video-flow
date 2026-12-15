"""
koda_exchange.py - ask Koda (the Gemini desktop agent) for free licensed stock clips, as Video Studio does (our own code).

owner, 2026-12-12: "you can also get koda's help as video studio project does to get stock media."

The portal is the claude-exchange repo (F:/code/claude-exchange, PUBLIC): the factory pushes ONE batch file per video to
stock_requests/<batch>.json (schema stock-request-batch/1); Koda finds a clip whose licence allows commercial use,
downloads it to the request's target_path on this PC (no video goes through git) and pushes stock_results/<request>.json
(schema stock-result/1: delivered / not_found / error). Requests carry only search words, a shot description and the
factory's own ids - never the owner's name, a channel or other personal details. Factory request ids start with
"factory_" so they never collide with Video Studio's.

Library:
    import koda_exchange as kx
    batch = kx.send(video_id, [{"n": 3, "query": "...", "shot": "...", "person": ""}], target_dir)
    got = kx.collect(batch, wait_s=480)   # {n: (path, result)} for verified deliveries
"""

import hashlib
import json
import re
import subprocess
import time
from pathlib import Path

REPO = Path(r"F:\code\claude-exchange")
BATCH = "stock-request-batch/1"
RESULT = "stock-result/1"
MAX_PER_VIDEO = 12   # as Video Studio: never zillions of requests
BATCH_SIZE = 6
LICENCE = ("any licence that allows commercial use: free stock licence, public domain, CC0 or CC BY (credit given); "
           "report its exact name and version (e.g. 'CC BY-SA 4.0') - a clip whose licence does not allow changes is shown unchanged")
NONCOMMERCIAL = re.compile(r"\bNC\b|non-?commercial|personal use only|editorial use only", re.I)
STYLE = re.compile(r"\b(16:9|9:16|photorealistic|cinematic( lighting)?|shallow depth of field|bokeh|4k|8k|hdr|"
                   r"high detail|film grain|dramatic lighting|archival|vintage photograph)\b", re.I)


def log(msg):
    print(msg, flush=True)


def _git(*args, timeout=90):
    return subprocess.run(["git", "-C", str(REPO), *args], capture_output=True, text=True, timeout=timeout)


def available():
    return (REPO / ".git").exists()


def _tidy(t):
    return re.sub(r"\s*,(\s*,)+", ",", re.sub(r"\s+", " ", STYLE.sub("", str(t or "")))).strip(" ,.-")


def send(video_id, needs, target_dir):
    """needs: [{n, query, shot, person}] -> the batch record {video, requests: {n: entry}} (saved by the caller), or None.
    At most MAX_PER_VIDEO requests, named people first, one search term asked once. Never raises."""
    try:
        if not available() or not needs:
            return None
        seen, people, rest = set(), [], []
        for x in needs:
            k = re.sub(r"\W+", " ", str(x.get("query") or "").lower()).strip()
            if not k or k in seen:
                continue
            seen.add(k)
            (people if x.get("person") else rest).append(x)
        asked = (people + rest)[:MAX_PER_VIDEO]
        target_dir = Path(target_dir)
        target_dir.mkdir(parents=True, exist_ok=True)
        entries = {}
        for x in asked:
            rid = f"factory_{video_id}_s{int(x['n']):02d}"
            q = _tidy(x["query"])[:90]
            e = {"request_id": rid, "beat": f"s{int(x['n']):02d}", "kind": "explainer", "query": q,
                 "shot": _tidy(x.get("shot"))[:300], "orient": "landscape", "min_secs": 5, "min_height": 240,
                 "prefer_height": 1080, "low_res_ok": True, "licence": LICENCE,
                 "ask": f"Find a free stock video of {q} that allows commercial use.", "people_allowed": True,
                 "fallback_used": "planned", "target_path": str(target_dir / f"koda_s{int(x['n']):02d}.mp4")}
            if x.get("person"):
                p = x["person"]
                e.update(person=p, must_show=p, unmodified=True,
                         ask=(f"Find a free video of {p} - {q} - that allows commercial use (public domain, CC0 or CC BY; "
                              f"government / press-pool / archive footage is ideal). It must show {p} themself, never a "
                              f"lookalike or an actor. It will be used with credit."))
            entries[int(x["n"])] = e
        _git("pull", "--rebase", "--autostash")
        stamp, files = time.strftime("%H%M%S"), []
        reqs = list(entries.values())
        for k in range(0, len(reqs), BATCH_SIZE):
            bid = f"factory_{video_id}_{stamp}" + (f"_{k // BATCH_SIZE + 1}" if len(reqs) > BATCH_SIZE else "")
            out = REPO / "stock_requests" / f"{bid}.json"
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(json.dumps({"schema": BATCH, "batch_id": bid, "created_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                                       "job_id": f"factory_{video_id}", "requests": reqs[k:k + BATCH_SIZE]}, indent=1),
                           encoding="utf-8")
            _git("add", f"stock_requests/{out.name}")
            files.append(bid)
        _git("commit", "-m", f"stock requests factory_{video_id}: {len(reqs)} scene(s) in {len(files)} batch(es)")
        p = _git("push")
        if p.returncode != 0:
            _git("pull", "--rebase", "--autostash")
            p = _git("push")
        log(f"Koda: asked for {len(reqs)} stock clip(s) in {len(files)} batch(es)"
            + ("" if p.returncode == 0 else f" - push failed ({(p.stderr or '')[:100]}); Koda will not see them"))
        if p.returncode != 0:
            return None
        return {"video": video_id, "batches": files, "at": time.time(), "requests": {str(k): v for k, v in entries.items()}}
    except Exception as e:
        log(f"Koda: batch not sent ({type(e).__name__}: {str(e)[:120]})")
        return None


def _sha256(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _decodes(p):
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height",
                        "-of", "csv=p=0", str(p)], capture_output=True, text=True)
    return r.returncode == 0 and "," in r.stdout


def verify(e, res):
    """A delivered result -> (ok, why): the file is at our target_path, bytes + sha256 match, it decodes, licence OK."""
    p = Path(res.get("target_path") or "")
    if res.get("schema") != RESULT:
        return False, "not a stock-result/1 file"
    if str(p).lower().replace("/", "\\") != str(e["target_path"]).lower().replace("/", "\\"):
        return False, f"delivered to {p}, not {e['target_path']}"
    if not p.is_file():
        return False, "the file is not at target_path"
    if NONCOMMERCIAL.search(str(res.get("licence") or res.get("license") or "")):
        return False, f"licence does not allow commercial use ({res.get('licence')})"
    if res.get("bytes") and p.stat().st_size != int(res["bytes"]):
        return False, "byte count differs"
    if res.get("sha256") and _sha256(p) != str(res["sha256"]).lower():
        return False, "sha256 differs"
    if not _decodes(p):
        return False, "the clip does not decode"
    return True, "verified"


def credit(res):
    src = str(res.get("source") or "stock").strip()
    lic = str(res.get("licence") or res.get("license") or "").strip()
    return f"Video: {src}" + (f", {lic}" if lic else "") + (f" ({res.get('page_url')})" if res.get("page_url") else "")


def collect(batch, wait_s=480, every=30, got=None, stop=None):
    """Wait (at most wait_s) for Koda's answers to `batch` -> {n: (path, result)} of verified deliveries. Answers that
    are not_found / error / unverifiable are logged and left out. Never raises. `got` (a dict) is filled as answers come,
    and a set `stop` event ends the wait early - so a caller can run it beside other work and take what has come."""
    got, done = ({} if got is None else got), set()
    if not batch:
        return got
    reqs = {int(k): v for k, v in (batch.get("requests") or {}).items()}
    t0 = time.time()
    while True:
        try:
            _git("pull", "--rebase", "--autostash", timeout=60)
        except Exception:
            pass
        for n, e in reqs.items():
            if n in done:
                continue
            rf = REPO / "stock_results" / f"{e['request_id']}.json"
            if not rf.is_file():
                continue
            done.add(n)
            try:
                res = json.loads(rf.read_text(encoding="utf-8"))
            except ValueError:
                log(f"[{n:02d}] Koda: unreadable result")
                continue
            if res.get("status") != "delivered":
                log(f"[{n:02d}] Koda: {res.get('status')} ({str(res.get('notes') or res.get('error') or '')[:80]})")
                continue
            ok, why = verify(e, res)
            log(f"[{n:02d}] Koda: {res.get('source')} {res.get('licence') or res.get('license') or ''} - {why}")
            if ok:
                got[n] = (Path(e["target_path"]), res)
        if len(done) == len(reqs):
            break
        left = wait_s - (time.time() - t0)
        if stop is not None and stop.is_set():
            log(f"Koda: {len(reqs) - len(done)} request(s) still open - the run did not wait for them")
            break
        if left <= 0:
            log(f"Koda: {len(reqs) - len(done)} request(s) still open after {wait_s // 60} min - those scenes go on down the rungs")
            break
        if stop is not None:
            stop.wait(min(every, left))
        else:
            time.sleep(min(every, left))
    return got
