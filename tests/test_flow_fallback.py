"""owner 2026-12-15: Flow moved its New project button; and Flow is one tool among several - a shot it does not
deliver climbs the AI still rungs before the last nets."""
import inspect
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import flow_automation as fa  # noqa: E402
import topic_video as tv  # noqa: E402


class Loc:
    def __init__(self, page, sel):
        self.page, self.sel = page, sel
        self.first = self

    def count(self):
        return 1 if self.sel in self.page.shown else 0

    def click(self, timeout=0):
        self.page.clicked.append(self.sel)
        if "Projects" in self.sel:
            self.page.shown |= self.page.after_projects


class Page:
    def __init__(self, shown, after_projects=()):
        self.shown, self.after_projects, self.clicked = set(shown), set(after_projects), []

    def locator(self, sel):
        return Loc(self, sel)

    def wait_for_timeout(self, ms):
        pass


def _vis(page, sel, ms):
    return sel in page.shown


def test_new_project_found_on_home(monkeypatch):
    monkeypatch.setattr(fa, "_visible", _vis)
    pg = Page({"button:has-text('New project')"})
    assert fa.new_project_button(pg).sel == "button:has-text('New project')"
    assert pg.clicked == []


def test_new_project_found_in_projects_view(monkeypatch):
    monkeypatch.setattr(fa, "_visible", _vis)
    nav = "button:has-text('Projects'), a:has-text('Projects')"
    pg = Page({nav, "button:has-text('add')"}, after_projects={"button:has-text('New project')"})
    assert fa.new_project_button(pg).sel == "button:has-text('New project')"
    assert pg.clicked == [nav]


def test_never_falls_back_to_upload_add_button(monkeypatch):
    monkeypatch.setattr(fa, "_visible", _vis)
    assert fa.new_project_button(Page({"button:has-text('add')"})) is None


def test_flow_misses_climb_the_ai_rungs_before_last_nets():
    src = inspect.getsource(tv.cmd_visuals)
    fb = src.index("Flow fallback:")
    assert src.find("ai_batch(items)", fb) > fb                            # the fallback really calls the rungs
    assert fb > src.index("_stage_ahead_take(t, ahead_stage, meta)")       # after Flow (and its STAGE stand-ins)
    assert fb > src.index("becomes a still scene")                         # undelivered Veo shots are stills by then
    assert fb < src.index("the last net: a STAGE scene")                   # before STAGE / stylized / Cloudflare / card
    assert "s[\"n\"] not in ai_climbed" in src                             # shots that already climbed are not redone
