"""Breezy (*.breezy.hr): one plain page, read like any other. It copies the resume into rows of jobs and schools by itself and
makes some up: the resume's line "STEM extension: ..." became a third school."""
from __future__ import annotations

import logging

from playwright.sync_api import Page

from .adapters import Adapter, Failed
from .forms import Snapshot, norm, same_school

log = logging.getLogger("jobagent")

# the name of the school or employer is the first box of each row; the row is what holds one of them and a "Delete" link
_ROWS_JS = """(model) => { document.querySelectorAll('[data-ja-drop]').forEach((b) => b.removeAttribute('data-ja-drop'));
  return [...document.querySelectorAll(`input[ng-model="${model}"]`)].filter((e) => e.getClientRects().length).map((e, i) => {
  let row = e, drop = null;
  while ((row = row.parentElement) && row.querySelectorAll(`input[ng-model="${model}"]`).length === 1)
    if ((drop = [...row.querySelectorAll('a, button, [role="button"]')].find((b) => /^(delete|remove)$/i.test((b.innerText || '').trim())))) break;
  if (drop) drop.setAttribute('data-ja-drop', `${model} ${i}`);
  return [e.value, !!drop]; }); }"""
_KINDS = {"education": ("candidateSchool.school_name", "school"), "experience": ("candidatePosition.company_name", "company")}


def _known(name: str, real: list[str]) -> bool:
    return bool(same_school(name, real)) or any(norm(r) in norm(name) or norm(name) in norm(r) for r in real if norm(name) and norm(r))


class Breezy(Adapter):
    HOSTS = ("breezy.hr",)

    def prepare(self, page: Page, ctx) -> bool:
        changed = super().prepare(page, ctx)
        return self._drop_made_up(page, ctx) or changed

    def _made_up(self, page: Page, ctx) -> list[tuple[str, int, str]]:
        """(name box, row, what it says) of the rows beyond what the resume lists that are blank or whose school or employer isn't on it."""
        from ..resume import structured
        data, out = structured(dict(ctx.row).get("resume")) or {}, []
        for part, (model, key) in _KINDS.items():
            real = [e.get(key) or "" for e in data.get(part) or []]
            rows = page.evaluate(_ROWS_JS, model)
            extra = [(model, i, v) for i, (v, drop) in enumerate(rows) if drop and not _known(v, real)]
            if real and len(rows) > len(real):  # never fewer rows than the resume has: a real one may be misread, and is put right
                out += extra[-(len(rows) - len(real)):]
        return out

    def _drop_made_up(self, page: Page, ctx) -> bool:
        changed = False
        while found := self._made_up(page, ctx):
            model, i, said = found[-1]
            n = len(page.evaluate(_ROWS_JS, model))
            page.locator(f'[data-ja-drop="{model} {i}"]').first.click(timeout=8000)
            for _ in range(20):
                page.wait_for_timeout(200)
                if len(page.evaluate(_ROWS_JS, model)) < n:
                    break
            else:
                raise Failed(f"网站从简历里多认出来一段「{said[:40] or '空的'}」，删不掉")
            log.info("   删掉网站自己多认出来的一段：%s", said[:60] or "（空的）")
            changed = True
        return changed

    def check(self, page: Page, snap: Snapshot, ctx) -> list[str]:
        return super().check(page, snap, ctx) + [f"网站从简历里多认出来一段：{said[:40]}" for *_, said in self._made_up(page, ctx)]
