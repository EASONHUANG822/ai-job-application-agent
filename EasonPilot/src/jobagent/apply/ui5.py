"""Reading and filling a form drawn with SAP's UI5 web components: SuccessFactors' newer application, a wizard of numbered
steps.

Every control is an element of its own, <ui5-input-xweb-dynamic-content ui5-input>, whose real box sits in its shadow root,
where extract.js doesn't look. The suffix of the tag changes with the version, the bare attribute doesn't. All steps are on the
page from the start; only the current one can be seen. forms.snapshot() adds what read() finds here, forms.fill_field() and
forms.load_dropdown_options() hand the fields marked `ui5` back to this file."""
from __future__ import annotations

import re

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Page

_COMMON = """const clean = (t) => (typeof t === 'string' ? t : '').replace(/\\s+/g, ' ').trim();
  const text = (e) => (e ? clean(e.innerText || e.textContent || '') : '');
  const visible = (e) => { const r = e.getBoundingClientRect(); return r.width > 1 && r.height > 1 && getComputedStyle(e).visibility !== 'hidden'; };
  // the button to press is the one inside: a click on <ui5-button> itself was swallowed three times out of four (Munich Re's Next)
  const inner = (b) => (b.shadowRoot && b.shadowRoot.querySelector('button')) || b;
  const steps = [...document.querySelectorAll('[ui5-wizard-step]')], at = steps.findIndex((s) => s.selected), step = steps[at];"""

_READ_JS = "() => {" + _COMMON + """
  if (!step) return null;
  window.__jaSeq = window.__jaSeq || 0;
  const tag = (e, p) => { if (!e.dataset.jaId) e.dataset.jaId = p + ++window.__jaSeq; return e.dataset.jaId; };
  const CONTROLS = ['ui5-input', 'ui5-textarea', 'ui5-select', 'ui5-combobox', 'ui5-date-picker', 'ui5-checkbox', 'ui5-radio-button', 'ui5-file-uploader',
    // not met yet: named, so that a required one is not taken for "no such question"
    'ui5-multi-combobox', 'ui5-multi-input', 'ui5-datetime-picker', 'ui5-daterange-picker', 'ui5-time-picker', 'ui5-step-input', 'ui5-switch', 'ui5-rating-indicator', 'ui5-slider', 'ui5-segmented-button'];
  const ANY = CONTROLS.map((c) => `[${c}]`).join(', ');
  const items = [...step.querySelectorAll('[ui5-form-item]')].filter((i) => !i.querySelector('[ui5-form-item]'));
  // "Education 2": the title above the small form of each job or school
  const named = (o) => clean(o.text) || clean(o.textContent);  // an option's .text is its text node, not a string
  const entry = (e) => {
    for (let a = e.closest('[ui5-form]'); a && a !== step; a = a.parentElement)
      for (let s = a.previousElementSibling; s; s = s.previousElementSibling) {
        const m = [...s.querySelectorAll('[ui5-title]'), ...(s.matches('[ui5-title]') ? [s] : [])].map(text).map((t) => t.match(/^(.+?) (\\d+)$/)).find(Boolean);
        if (m) return `${/education/i.test(m[1]) ? 'Education' : /employment|work|experience/i.test(m[1]) ? 'Work Experience' : m[1]} ${m[2]}`;
      }
    return '';
  };
  // words that stand between the question before and this one: headings, and what a consent box says yes to
  const above = (item) => {
    const out = [];
    for (let i = items.indexOf(item) - 1; i >= 0 && !items[i].querySelector(ANY + ', [ui5-label]'); i--) out.unshift(clean(items[i].textContent));
    return out.filter(Boolean).join(' ');
  };
  const fields = [], strange = [], radios = new Map();
  for (const e of step.querySelectorAll(ANY)) {
    if (!visible(e) || e.disabled || e.readonly || e.parentElement.closest(ANY)) continue;
    const kind = CONTROLS.find((c) => e.hasAttribute(c)), item = e.closest('[ui5-form-item]'), lab = item && item.querySelector('[ui5-label]');
    const words = item ? above(item) : '', upload = kind === 'ui5-file-uploader';
    let label = text(lab) || clean(e.getAttribute('accessible-name'));
    if (upload && !text(lab)) {  // its name stands in the item before the one that lists the file formats
      const before = items.slice(0, items.indexOf(item)).reverse().map((i) => clean((i.querySelector('[ui5-label]') || i).textContent)).filter((t) => t && !/^(automatically prefill|supported formats?|maximum file)/i.test(t));
      label = before[0] || label;
    }
    label = clean(label.replace(/\\*/g, ' '));
    const of = entry(e), required = !!(e.required || (lab && lab.hasAttribute('required')));
    const f = { ui5: kind, label: of ? `${of} — ${label}` : label, required, chrome: false, options: [],
                note: words.length > 700 ? `${words.slice(0, 450)} … ${words.slice(-230)}` : words };
    if (kind === 'ui5-input' || kind === 'ui5-textarea') {
      const list = kind === 'ui5-input' && (e.showSuggestions || !!e.querySelector('[ui5-button]'));
      Object.assign(f, { id: tag(e, 'f'), kind: list ? 'combobox' : kind === 'ui5-textarea' ? 'textarea' : 'text', value: e.value || '' });
      if (e.maxlength) f.maxlength = e.maxlength;
    } else if (kind === 'ui5-select' || kind === 'ui5-combobox') {
      const opts = [...e.children].filter((o) => o.matches('[ui5-option], [ui5-option-custom], [ui5-cb-item]')).map(named);
      const on = e.selectedOption;
      Object.assign(f, { id: tag(e, 'f'), kind: 'combobox', options: opts.filter((o) => !/^(select|please select|no selection|--)?\\W*$/i.test(o)),
                         value: on ? named(on) : kind === 'ui5-combobox' ? clean(e.value) : '' });
    } else if (kind === 'ui5-date-picker') {
      const id = tag(e, 'd');
      Object.assign(f, { id, kind: 'date_parts', format: 'MM/DD/YYYY', pattern: e.formatPattern || e.getAttribute('format-pattern') || 'MM/dd/yyyy', part_ids: [id], value: e.value || '' });
    } else if (kind === 'ui5-checkbox') {
      // Munich Re stars "Opt in to receive SMS communications", and goes on without it all the same
      if (/\\bopt[ -]?in\\b|\\bsms\\b|text messag|marketing|newsletter/i.test(label)) f.required = false;
      Object.assign(f, { id: tag(e, 'f'), kind: 'checkbox_single', value: !!e.checked });
      if (words) f.terms = words.slice(0, 12000);
    } else if (kind === 'ui5-radio-button') {
      const key = e.name || (item && tag(item, 'g')) || '';
      const o = { id: tag(e, 'o'), t: clean(e.text), on: !!e.checked };
      if (radios.has(key)) { radios.get(key).push(o); continue; }
      const opts = [o]; radios.set(key, opts);
      Object.assign(f, { id: tag(item || e.parentElement, 'g'), kind: 'buttons', _opts: opts });
    } else if (upload) {
      const box = e.closest('[ui5-upload-collection]'), has = box ? [...box.querySelectorAll('[ui5-upload-collection-item]')].map((i) => i.fileName || i.getAttribute('file-name')) : [];
      Object.assign(f, { id: tag(e, 'f'), kind: 'file', accept: e.getAttribute('accept') || '', value: has.join(', ') });
    } else { strange.push(`${f.label}${required ? '（必填）' : ''}：${kind}`); continue; }
    fields.push(f);
  }
  for (const f of fields) if (f._opts) { f.options = f._opts.map((o) => o.t); f.option_ids = f._opts.map((o) => o.id); f.value = f._opts.filter((o) => o.on).map((o) => o.t); delete f._opts; }
  const buttons = [...document.querySelectorAll('[ui5-button]')].filter((b) => visible(b) && !b.closest('[ui5-input], [ui5-label], [ui5-file-uploader]') && text(b))
    .map((b) => ({ id: tag(inner(b), 'b'), text: text(b), tag: b.localName, auto: '', href: '', dom: b.dataset.testid || '', overlay: false, disabled: !!b.disabled, ui5: true }));
  const errors = [...step.querySelectorAll(ANY)].filter((e) => visible(e) && e.valueState === 'Negative').map((e) =>
    clean(`${e.getAttribute('accessible-name') || ''}: ${text(e.querySelector('[slot="valueStateMessage"]')) || 'invalid'}`));
  for (const m of document.querySelectorAll('[ui5-message-strip]')) if (visible(m) && /negative|critical/i.test(m.design || '')) errors.push(text(m));
  return { fields, buttons, errors, strange, step: { at: at + 1, of: steps.length, title: clean((step.titleText || '').replace(/\\*/g, '')),
    // every message the site may show is on the page from the start, closed (Munich Re, Barton Malow): only an open one is said
    said: [...document.querySelectorAll('[ui5-dialog]')].filter((d) => d.open).map(text).join(' ') } };
}"""


def here(url: str) -> bool:
    return "/portalcareer" in url


def read(page: Page, snap) -> None:
    """Add this step's questions and buttons to what extract.js saw."""
    if not (got := page.evaluate(_READ_JS)):
        return
    ours = {b["id"] for b in got["buttons"]}
    snap.fields = got["fields"]  # the only plain boxes on such a page are the search in its header
    snap.buttons = [b for b in snap.buttons if b["id"] not in ours] + got["buttons"]
    snap.errors = list(dict.fromkeys([*got["errors"], *snap.errors]))[:15]
    snap.wizard = {**got["step"], "strange": got["strange"]}


_ITEMS = "e => [...e.querySelectorAll('[ui5-suggestion-item], [ui5-suggestion-item-custom]')].map((i) => (i.text || i.textContent || '').replace(/\\s+/g, ' ').trim())"


def press(page: Page, button, ms: int = 8000) -> None:
    """The "Skip to main content" link holds the focus after a step is drawn. It goes away when the mouse goes down, all below it
    moves up 30px, and the mouse comes up beside the button: a press that did nothing. So take the focus first."""
    button.evaluate("e => e.focus()")
    page.wait_for_timeout(200)
    button.click(timeout=ms)


def _box(page: Page, f: dict):
    return page.locator(f'[data-ja-id="{f["id"]}"]').first


def _shown(page: Page, box, ms: int = 6000, was: list[str] | None = None) -> list[str]:
    """The open list's entries, once they have stopped changing. They come from the server."""
    last, same = None, 0
    for _ in range(ms // 200):
        page.wait_for_timeout(200)
        now = box.evaluate(_ITEMS)
        busy = box.evaluate("e => { const b = e.closest('[ui5-busy-indicator]'); return !!(b && b.active); }")
        same = same + 1 if now and now == last and not busy and now != was else 0
        if same >= 2:
            return now
        last = now
    return last or []


def _open(page: Page, box) -> list[str]:
    box.evaluate("e => e.scrollIntoView({block: 'center'})")
    page.wait_for_timeout(150)
    if not box.evaluate("e => !!e.open"):
        box.locator("[ui5-button] button").first.click(timeout=5000)
    return _shown(page, box)


def _shut(page: Page, box) -> None:
    if box.evaluate("e => !!e.open"):
        page.keyboard.press("Escape")
        page.wait_for_timeout(200)


def load_options(page: Page, f: dict, limit: int = 1000) -> None:
    if f["ui5"] != "ui5-input" or f.get("options"):
        return  # the others carry their options
    box = _box(page, f)
    try:
        texts = [t for t in _open(page, box) if t]
        f["options"], f["option_count"] = texts[:limit], len(texts)
    finally:
        _shut(page, box)


def pick(page: Page, f: dict, value: str, school: bool, choose=None) -> str | None:
    """One entry of the list that opens under the box; forms._fill_combobox decides what may be chosen. A long list (schools)
    shows its first entries only: typing searches it."""
    from . import forms
    if f["ui5"] != "ui5-input":
        return _pick_option(page, f, value, choose)
    box = _box(page, f)
    inner = box.locator("input").first
    if (now := box.evaluate("e => e.value || ''")) and forms.norm(now) == forms.norm(value):
        return None
    if now:  # leave it empty first: the very entry it held, picked again, was shown but not taken
        inner.fill("", timeout=5000)
        inner.press("Tab", timeout=3000)
        page.wait_for_timeout(400)
    choose = choose or (lambda texts: forms.best_option(value, texts, fuzzy=False) or forms.same_school(value, texts) if school else forms.best_option(value, texts))
    try:
        first = texts = _open(page, box)
        opt = choose(texts)
        for term in forms._search_terms(value) if opt is None else ():
            inner.fill(term, timeout=5000)
            texts = _shown(page, box, was=texts)
            if (opt := choose(texts)) is not None:
                break
        if opt is None:
            inner.fill("", timeout=5000)  # what was typed would stay in the box
            return f"下拉框里找不到 {value!r}（看到的选项：{'、'.join((first or texts)[:6]) or '无'}）"
        box.locator("[ui5-suggestion-item], [ui5-suggestion-item-custom]").nth(texts.index(opt)).click(timeout=5000)
        page.wait_for_timeout(300)
        inner.press("Tab", timeout=3000)
        page.wait_for_timeout(300)
        if forms.norm(got := box.evaluate("e => e.value || ''")) != forms.norm(opt):
            return f"点了 {opt!r}，网页上是 {got or '空'}"
        if forms.norm(opt) != forms.norm(value):
            f["picked"] = opt
        return None
    finally:
        _shut(page, box)


def _pick_option(page: Page, f: dict, value: str, choose=None) -> str | None:
    from . import forms
    if (opt := choose(f["options"]) if choose else forms.best_option(value, f["options"])) is None:
        return f"下拉框里找不到 {value!r}（看到的选项：{'、'.join(f['options'][:6]) or '无'}）"
    box = _box(page, f)
    box.click(timeout=5000)
    # marked where it was read, not found by its words: an employer's currencies show "USD" twice in a row, and "USD" alone matched none
    if not box.evaluate("""(e, want) => { const clean = (t) => (typeof t === 'string' ? t : '').replace(/\\s+/g, ' ').trim();
      const all = [...e.children].filter((o) => o.matches('[ui5-option], [ui5-option-custom], [ui5-cb-item]'));
      all.forEach((o) => o.removeAttribute('data-ja-pick'));
      const one = all.find((o) => (clean(o.text) || clean(o.textContent)) === want);
      if (one) one.setAttribute('data-ja-pick', '1'); return !!one; }""", opt):
        return f"下拉框里的 {opt!r} 不见了"
    box.locator("[data-ja-pick]").click(timeout=5000)
    page.wait_for_timeout(300)
    if forms.norm(opt) != forms.norm(value):
        f["picked"] = opt
    return None


def written_date(pattern: str, month: int, day: int, year: int) -> str:
    """A date the way the box shows it: "MMM d, y" is "Apr 1, 2026"."""
    name = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December")[month - 1]
    word = {"yyyy": str(year), "yy": f"{year % 100:02d}", "y": str(year), "MMMM": name, "MMM": name[:3], "MM": f"{month:02d}", "M": str(month), "dd": f"{day:02d}", "d": str(day)}
    return re.sub(r"y+|M+|d+", lambda m: word.get(m[0], word[m[0][0] if m[0][0] != "M" else "MM"]), pattern.replace("Y", "y").replace("D", "d"))


_UPLOADED_JS = """([id, name]) => { const e = document.querySelector(`[data-ja-id="${id}"]`), c = e && e.closest('[ui5-upload-collection]');
  const busy = [...document.querySelectorAll('[ui5-dialog]')].some((d) => d.open && /please wait/i.test(d.innerText || ''));
  const rows = [...(c || document.querySelector('[ui5-wizard-step][selected]') || document).querySelectorAll('[ui5-upload-collection-item]')];
  return !busy && rows.some((i) => (i.fileName || i.getAttribute('file-name')) === name && i.uploadState === 'Complete'); }"""


def fill(page: Page, f: dict, value, resolve_file) -> str | None:
    """Set one control that isn't a list. An error message when it can't be set, like forms.fill_field()."""
    from . import forms
    kind, box = f["kind"], _box(page, f)
    if kind == "file":
        if (path := resolve_file(str(value))) is None:
            return f"没有这份文件：{value}"
        again = bool(f.get("value"))  # a draft holds one already; the new one takes its place, after a question
        box.locator('input[type="file"]').first.set_input_files(str(path), timeout=15000)
        for _ in range(120):
            page.wait_for_timeout(500)
            asked = page.locator("[ui5-dialog][open]").filter(has_text=re.compile(r"overwrite|upload\w* .{0,30}again", re.I))
            if asked.count():
                asked.locator("[ui5-button]").filter(has_text=re.compile(r"^\s*(yes|ok|continue)\s*$", re.I)).locator("button").first.click(timeout=5000)
                again = False
                page.wait_for_timeout(1000)  # until the old one is off the list
            elif not again and page.evaluate(_UPLOADED_JS, [f["id"], path.name]):
                return None
        return "传了文件，网页上没有显示出来"
    if kind == "date_parts":
        if (parts := forms.date_parts(value, "MM/DD/YYYY")) is None:
            return f"日期格式不对：{value!r}"
        text = written_date(f["pattern"], *map(int, parts))
    if kind == "checkbox_single":
        want = value is True or str(value).strip().lower() in ("true", "yes", "checked", "勾选")
        if box.evaluate("e => !!e.checked") != want:
            box.click(timeout=5000)
        return None if box.evaluate("e => !!e.checked") == want else "点了，勾没有变"
    if kind == "buttons":
        if (opt := forms.best_option(value[0] if isinstance(value, list) and value else value, f["options"])) is None:
            return f"找不到选项 {value!r}"
        radio = page.locator(f'[data-ja-id="{f["option_ids"][f["options"].index(opt)]}"]').first
        radio.click(timeout=5000)
        if radio.evaluate("e => !!e.checked"):
            return None
        page.wait_for_timeout(500)
        if not radio.evaluate("e => !!e.checked"):
            # The button is as wide as the form and its middle is empty: click the circle itself
            circle = radio.locator('.ui5-radio-inner, [role="radio"], input[type="radio"]').first
            circle.click(timeout=5000) if circle.count() and circle.is_visible() else radio.click(position={"x": 12, "y": (radio.bounding_box() or {"height": 24})["height"] / 2}, timeout=5000)
            page.wait_for_timeout(300)
        return None if radio.evaluate("e => !!e.checked") else "点了，没有选上"
    inner = box.locator("input, textarea").first
    if kind != "date_parts":
        text = str(value) if kind == "textarea" else " ".join(str(value).split())
    if f.get("maxlength") and len(text) > f["maxlength"]:
        return f"太长：网页最多收 {f['maxlength']} 个字"
    inner.fill(text, timeout=8000)
    inner.press("Tab", timeout=3000)
    page.wait_for_timeout(200)
    if box.evaluate("e => e.valueState === 'Negative'"):
        return f"网页不收 {text[:40]!r}"
    got = box.evaluate("e => e.value || ''")
    return None if got == text or forms.norm(got) == forms.norm(text) else f"填了 {text[:40]!r}，网页上是 {got[:40] or '空'}"


# ---- rows of jobs and schools ----
_ROWS_JS = "() => {" + _COMMON + """
  if (!step) return null;
  const name = step.titleText || '', kind = /education/i.test(name) ? 'edu' : /employment|work|experience/i.test(name) ? 'work' : '';
  const adds = [...step.querySelectorAll('[ui5-button]')].filter((b) => visible(b) && /^add$/i.test(text(b)));
  // the button stands above the entries, named after them, and once more below; two lists in one step haven't been met
  if (!kind || !adds.length || new Set(adds.map((b) => b.getAttribute('accessible-name')).filter(Boolean)).size > 1) return null;
  const drop = [...step.querySelectorAll('[ui5-button]')].filter((b) => visible(b) && /^delete$/i.test(text(b)) && /\\d+$/.test(b.getAttribute('accessible-name') || ''));
  [...step.querySelectorAll('[ui5-button]')].map(inner).forEach((b) => b.removeAttribute('data-ja-row'));
  inner(adds[0]).setAttribute('data-ja-row', 'add');
  drop.forEach((b, i) => inner(b).setAttribute('data-ja-row', i + 1));
  return [kind, drop.length]; }"""


def rows(page: Page) -> tuple[str, int] | None:
    """The kind of entries this step lists, and how many; their buttons are tagged for add_row() and drop_row()."""
    got = page.evaluate(_ROWS_JS)
    return (got[0], got[1]) if got else None


def add_row(page: Page) -> None:
    press(page, page.locator('[data-ja-row="add"]').first)
    page.wait_for_timeout(700)


def drop_row(page: Page, n: int) -> None:
    press(page, page.locator(f'[data-ja-row="{n}"]').first)
    page.wait_for_timeout(500)
    sure = page.locator("[ui5-dialog][open] [ui5-button]").filter(has_text=re.compile(r"^\s*(ok|yes|delete|remove)\s*$", re.I)).locator("button").first
    if sure.count() and sure.is_visible():
        sure.click(timeout=5000)
    page.wait_for_timeout(700)


# ---- the last step reads everything back ----
_REVIEW_JS = "() => {" + _COMMON + """
  if (!step) return [];
  return [...step.querySelectorAll('[ui5-panel]')].flatMap((p) => [...p.querySelectorAll('[ui5-form-item]')].filter((i) => !i.querySelector('[ui5-form-item]')).map((i) => {
    const l = i.querySelector('[ui5-label]'); if (!l) return null;
    const said = [...i.children].filter((c) => c !== l && !c.contains(l)).map(text).join(' ');
    return [clean((p.headerText || '').replace(/^\\d+\\.\\s*/, '')), clean(text(l).replace(/\\*/g, '')), clean(said)]; }).filter(Boolean)); }"""


def review(page: Page) -> list[tuple[str, str, str]]:
    """(step, question, what the site will send) for every question of the application."""
    return [tuple(r) for r in page.evaluate(_REVIEW_JS)]


def open_details(page: Page) -> bool:
    """Ready to read the step: let go of the "Skip to main content" link (press()), and unfold the statements (<details>: an employer's "IMPORTANT - PLEASE READ BEFORE CHECKING THIS BOX"): what can't be seen isn't in the text that is searched for binding
    clauses either."""
    try:
        return page.evaluate("""() => { const a = document.activeElement; if (a && a.matches('a[href^="#"]')) a.blur();
          let n = 0; for (const d of document.querySelectorAll('[ui5-wizard-step] details:not([open])')) { d.open = true; n++; } return n > 0; }""")
    except PlaywrightError:
        return False
