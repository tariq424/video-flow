"""reference_looks.py - what the story's real places and things LOOK like, from photos of them (owner, 2026-12-13).

Before the shot prompts are written (topic_video.split_shots):
    1. DeepSeek lists the story's specific real subjects whose look matters - named places, buildings, landmarks, vehicles,
       ships, aircraft, machines, objects, species - each with its English Wikipedia title. People are left out: they keep
       their own route (their real photo first, a sketch otherwise), never a photoreal AI likeness.
    2. Each subject's Wikipedia lead image is fetched (Commons search if the page has none).
    3. The local vision model describes that picture: shape, materials, colours, setting, distinctive features. A map, logo,
       flag, diagram, document or painting is skipped.
    4. The descriptions go to the shot writer as REAL LOOKS, so every shot prompt - and through it the stock searches, the
       judge, Cloudflare, Bing and Flow - describes the real thing, not a generic guess.
"""
import base64
import json
import re

import requests

SUBJECTS = """A documentary video, "{title}". Its narration:
{narration}

List the SPECIFIC real-world subjects in this story whose exact LOOK matters for its pictures and is the same in any
photo of them: a named building, landmark, monument, bridge, dam, canal lock, mine, ship, aircraft or vehicle model,
machine, named object or artefact, animal or plant species, a specific product, a natural feature such as a named lake,
mountain or waterfall. NOT people, NOT generic things (a bakery, a car, bread), NOT abstract ideas or events, and NOT
cities, countries, regions, territories or states (a photo of a city shows only one random street of it).
At most {k}, most important first; [] when there are none.
For each give its exact English Wikipedia article title.
Reply with ONLY JSON: {{"subjects": [{{"name": "as the story says it", "wiki": "Wikipedia title", "kind": "place|vehicle|object|species|building"}}]}}"""

LOOK = """This picture should show {name} ({kind}). Describe how {name} ITSELF looks, for a picture maker who has never seen
it, in 40-70 words: its shape and proportions, materials and colours, distinctive features, its surroundings, how it is
usually seen. Describe only {name} - not passing ships, vehicles, people or events that happen to be in this one photo.
Do not read out any text in the picture. Reply with ONLY JSON:
{{"photo": true only if this is a real photograph whose main subject is {name} (false for a map, logo, flag, diagram,
  document, painting, drawing, or a photo mainly of something else), "look": "..."}}"""


def log(msg):
    print(msg, flush=True)


def _json(text):
    t = str(text or "")
    m = re.search(r"```(?:json)?\s*(.*?)```", t, re.S)
    t = m.group(1) if m else t
    return json.loads(t[t.find("{"):t.rfind("}") + 1])


def subjects(p, ask, k=8):
    narration = " ".join(str(s.get("narration", "")) for s in p.get("scenes") or [])
    for _ in range(2):
        try:
            reply = ask(SUBJECTS.format(title=str(p.get("title") or "").replace('"', "'"), narration=narration[:9000], k=k),
                        max_tokens=10000)
            got = [s for s in _json(reply).get("subjects") or [] if isinstance(s, dict) and s.get("name") and s.get("wiki")]
            return got[:k]
        except Exception as e:
            log(f"  looks: subject list not usable ({str(e)[:80]})")
    return []


BAD = re.compile(r"(?i)map|locator|logo|flag|coat_of_arms|diagram|seal|icon|symbol|chart|plan\b|svg")


def images(title, n=4):
    """Photo URLs for a Wikipedia page: its lead image, then the other pictures on the page (maps, logos, flags and
    diagrams left out), at most n."""
    import visual_ladder as vl
    page = requests.utils.quote(title.replace(" ", "_"), safe="")
    out = []
    try:
        r = requests.get("https://en.wikipedia.org/api/rest_v1/page/summary/" + page, headers=vl.UA, timeout=30)
        if r.status_code == 200:
            j = r.json()
            src = (j.get("originalimage") or {}).get("source") or (j.get("thumbnail") or {}).get("source") or ""
            if src and not BAD.search(src):
                out.append(src)
        r = requests.get("https://en.wikipedia.org/api/rest_v1/page/media-list/" + page, headers=vl.UA, timeout=30)
        if r.status_code == 200:
            for it in r.json().get("items") or []:
                if it.get("type") != "image" or BAD.search(str(it.get("title") or "")):
                    continue
                if not re.search(r"(?i)\.(jpe?g|png|webp)$", str(it.get("title") or "")):
                    continue
                ss = it.get("srcset") or []
                src = (ss[-1] if ss else {}).get("src") or ""
                if src:
                    src = ("https:" + src) if src.startswith("//") else src
                    if src not in out:
                        out.append(src)
                if len(out) >= n:
                    break
    except Exception:
        pass
    return out[:n]


def _small(data):
    """The photo at most 1280 px wide as JPEG (the vision model needs no more)."""
    from io import BytesIO
    from PIL import Image
    im = Image.open(BytesIO(data)).convert("RGB")
    im.thumbnail((1280, 1280))
    buf = BytesIO()
    im.save(buf, "JPEG", quality=88)
    return buf.getvalue()


def describe(url, name, kind):
    import interlock
    import visual_ladder as vl
    r = requests.get(url, headers=vl.UA, timeout=60)
    if r.status_code != 200 or len(r.content) < 5000:
        return ""
    b64 = base64.b64encode(_small(r.content)).decode()
    with interlock.gpu("vision: the look of " + name[:40]):
        rr = requests.post(vl.OLLAMA + "/api/chat", timeout=240, json={
            "model": vl.VISION_MODEL, "stream": False, "keep_alive": 0,
            "messages": [{"role": "user", "content": LOOK.format(name=name, kind=kind or "subject"), "images": [b64]}],
            "options": {"temperature": 0.1, "num_predict": 200}})
    j = _json(rr.json()["message"]["content"])
    if not vl._yes(j.get("photo")):
        return ""
    return " ".join(str(j.get("look") or "").split())[:600]


def gather(p, ask, k=8):
    """-> [{"name", "wiki", "kind", "image", "look"}] for the story's real subjects that have a usable photo."""
    out = []
    subs = subjects(p, ask, k)
    if not subs:
        log("looks: no specific real places or things in this story")
        return out
    for s in subs:
        name, wiki, kind = str(s["name"]).strip(), str(s["wiki"]).strip(), str(s.get("kind") or "")
        urls = images(wiki)
        look = url = ""
        for url in urls[:3]:   # the first picture the vision model sees as a real photo of it
            try:
                look = describe(url, name, kind)
            except Exception as e:
                log(f"  looks: {name}: could not be described ({str(e)[:80]})")
            if look:
                break
        if not look:
            log(f"  looks: {name}: no real photo of it on its Wikipedia page ({wiki}; {len(urls)} picture(s) tried)")
            continue
        out.append({"name": name, "wiki": wiki, "kind": kind, "image": url, "look": look})
        log(f"  looks: {name}: {look[:110]}...")
    log(f"looks: {len(out)} of {len(subs)} real subject(s) described from their photos")
    return out


def block(looks):
    """The REAL LOOKS text for the shot writer ("" when there are none)."""
    if not looks:
        return ""
    return ("REAL LOOKS (described from photos of the real things; when a shot shows one of them, describe it LIKE THIS, "
            "not as a generic guess):\n" + "\n".join(f"- {x['name']}: {x['look']}" for x in looks) + "\n")
