// Snapshot of the application form on the current page, for the planner and the filler.
// Every control gets a stable data-ja-id so Python can target it later.
// Usage: page.evaluate(SOURCE, rootSelector)  ->  {fields, buttons, errors, captcha, url, title, text}
(rootSelector) => {
  const W = window;
  // "kb-apply-dialog >>>": the form stands in the shadow of a window of the site's own making. While that window is
  // open it is read as if it were the page; there are several of it, one per Apply button, and the others hold nothing that shows
  const within = /^\s*([\w-]+) >>>\s*$/.exec(rootSelector || '');
  const shows = (e) => { const r = e.getBoundingClientRect(); return r.width > 1 && r.height > 1; };
  const find = (r, tag) => {
    for (const e of r.querySelectorAll('*')) {
      if (!e.shadowRoot) continue;
      const found = e.localName === tag && Array.from(e.shadowRoot.children).some(shows) ? e.shadowRoot : find(e.shadowRoot, tag);
      if (found) return found;
    }
    return null;
  };
  const shade = within && find(W.document, within[1]);
  if (within) rootSelector = '';
  const document = !shade ? W.document : new Proxy(shade, { get: (r, k) => (k === 'body' ? Array.from(r.children).find(shows) : k === 'title' ? W.document.title
    : k === 'forms' ? r.querySelectorAll('form') : k === 'getElementsByTagName' ? (n) => r.querySelectorAll(n) : typeof r[k] === 'function' ? r[k].bind(r) : r[k]) });
  W.__jaSeq = W.__jaSeq || 0;
  const clean = (t) => (t || '').replace(/\s+/g, ' ').trim();
  // what an accessibility widget (UserWay) writes into the page for screen readers is no word of the form's: Koch's "I Agree" became
  // "Checkbox field" whenever the widget was quicker than we were
  const WIDGET = '[data-uw-reader-element]';
  const text = (el) => {
    let t = el && !(el.matches && el.matches(WIDGET)) ? el.innerText || el.textContent || '' : '';  // by itself in a label around its box as well (labelText)
    if (t && el.querySelectorAll) for (const w of el.querySelectorAll(WIDGET)) t = t.replace(w.innerText || w.textContent, ' ');
    return clean(t);
  };
  const byId = (id) => (id ? document.getElementById(id) : null);
  const tagId = (el, prefix = 'f') => {
    if (!el.dataset.jaId) el.dataset.jaId = prefix + ++W.__jaSeq;
    return el.dataset.jaId;
  };
  const visible = (el) => {
    if (!el || !el.isConnected) return false;
    const s = getComputedStyle(el);
    if (s.display === 'none' || s.visibility === 'hidden') return false;
    const r = el.getBoundingClientRect();
    // parked outside the page (left: -9999px): nobody can see it, so it isn't a question (BambooHR, Breezy)
    if (r.width <= 1 || r.height <= 1 || r.right + W.scrollX <= 0) return false;
    let low = r.bottom + W.scrollY;
    // not parked, only scrolled past in a pane of its own: the first rows of Belden's profile were left out once the last ones had been
    // opened, and the site's own words stayed in them. `top: -9999px` in such a pane stays out
    // and so does one that doesn't move with the pane: `position: absolute` in a pane that is not positioned itself, `position: fixed` in any
    for (let a = el.parentElement, how = s.position; low <= 0 && a && a !== W.document.scrollingElement; a = a.parentElement) {
      const t = getComputedStyle(a);
      if ((how === 'fixed' || how === 'absolute' && t.position === 'static') && t.transform === 'none') continue;
      low += a.scrollTop;
      how = t.position;
    }
    return low > 0;
  };
  // An employer's gender question: "Choose not to disclose" is an answer; "Choose…" and "Select one" are the empty list's prompt
  const DECLINED = /^\W*(choose|select)\s+(not\b|to\s+(not|decline)\b)/i;
  const CONTROL = 'input, select, textarea, button, [role="combobox"], [role="radio"], [role="checkbox"]';

  // A <label> can hold the whole widget, with its current value or placeholder: "Country United States", "State Select a
  // state" (Paylocity). The question is then the part of the label outside the branch that holds the control.
  const labelText = (l, el) => {
    if (!l.contains(el) || el.type === 'checkbox' || el.type === 'radio') return text(l);
    const before = Array.from(l.childNodes).filter((n) => !n.contains(el)).map((n) => (n.nodeType === 3 ? clean(n.textContent) : n.nodeType === 1 ? text(n) : ''));
    return clean(before.join(' ')) || text(l);
  };
  const ownLabel = (el) => {
    const ids = el.getAttribute('aria-labelledby');
    if (ids) {
      // a dropdown button also names itself, for its current value: "Country United States" (Paylocity, BambooHR)
      const named = ids.split(/\s+/).map(byId).filter(Boolean), asks = named.filter((n) => n !== el && !el.contains(n));
      const t = clean((asks.length ? asks : named).map(text).join(' '));
      if (t) return t;
    }
    if (el.id) {
      const l = document.querySelector(`label[for="${CSS.escape(el.id)}"]`);
      if (l && text(l)) return labelText(l, el);
    }
    const wrap = el.closest('label');
    if (wrap && text(wrap)) return labelText(wrap, el);
    if (el.getAttribute('aria-label') && el.getAttribute('aria-label') !== el.dataset.uwHiddenControl) return clean(el.getAttribute('aria-label'));
    // Paylocity's list of races: its words are a <label> right before the widget that points at nothing, and inside the widget
    // "Select an Item", later the choice itself, stands nearer
    // (not a label around a box of its own, nor over two boxes: that is the question before, or a heading)
    const list = el.closest('[type="dropdown-wrapper"]'), before = list?.previousElementSibling;
    if (before?.tagName === 'LABEL' && !before.htmlFor && !before.control && !before.querySelector(CONTROL) && list.querySelectorAll('input:not([type="hidden"]), select, textarea').length === 1
        && text(before)) return text(before);
    // a box followed by its words in a plain <span> (Breezy's text-message consent)
    const next = (el.type === 'checkbox' || el.type === 'radio') && el.nextElementSibling;
    return next && !next.matches(CONTROL) && !next.querySelector(CONTROL) && text(next).length < 600 ? text(next) : '';
  };

  // Button captions that sit next to upload inputs; never the question itself.
  const WIDGET_TEXT = /^(attach|upload|upload file|upload a file|dropbox|google drive|enter manually|or drag and drop here|drag and drop|choose file|browse|select file)$/i;

  // "Apply for this job * indicates a required field": a note about the whole form, and everything above it is about the
  // page too. An employer's three "Current role" boxes took it for their question, and its star for theirs.
  // An employer's bar "This session will expire at ... Last saved at ... Page 1 of 1" is about the page as well.
  const PAGE_NOTE = /session will expire|last saved at|(\*|asterisk)[^a-z]{0,4}(\w+ )?(indicates?|denotes?|means?|=)\b.{0,25}required|indicates? a required field/i;

  // Question text: nearest label-like text that comes before the control inside its ancestors.
  const containerLabel = (el) => {
    let node = el;
    for (let depth = 0; depth < 9 && node && node.parentElement && node !== document.body; depth++) {
      const parent = node.parentElement;
      if (parent.tagName === 'FIELDSET') {
        const lg = parent.querySelector(':scope > legend, :scope > label');
        if (lg && text(lg)) return text(lg);
      }
      const ids = parent.getAttribute('aria-labelledby');
      if (ids && parent !== el) {
        const t = clean(ids.split(/\s+/).map((i) => text(byId(i))).join(' '));
        if (t && !WIDGET_TEXT.test(t)) return t;
      }
      // several questions side by side in one section, each under its own heading (Breezy: <h2>Personal Details</h2>
      // <h3>Full Name</h3><input> <h3>Email Address</h3><input>): the heading right above this one
      if (Array.from(parent.children).filter((c) => c.matches(CONTROL)).length > 1) {
        let near = '';
        for (const sib of parent.children) {
          if (sib === node) break;
          if (sib.matches(CONTROL) || sib.querySelector(CONTROL)) near = '';
          else if (sib.matches('h1, h2, h3, h4, h5, h6, label, legend') && visible(sib)) near = text(sib) || near;
        }
        if (near && near.length < 500 && !WIDGET_TEXT.test(near)) return near;
      }
      for (const sib of parent.children) {
        if (sib === node) break;
        if (sib.matches(CONTROL) || sib.querySelector(CONTROL)) continue;
        if (el.id && sib.matches(`label[for="${CSS.escape(el.id)}"]`) && WIDGET_TEXT.test(text(sib))) continue;
        const t = text(sib);
        if (PAGE_NOTE.test(t) && t.length < 500) return '';
        if (t && t.length < 500 && !WIDGET_TEXT.test(t)) return t;
      }
      node = parent;
    }
    return '';
  };

  const labelElement = (el) =>
    (el.id && document.querySelector(`label[for="${CSS.escape(el.id)}"]`)) ||
    (el.name && document.querySelector(`label[for="${CSS.escape(el.name)}"]`)) || el.closest('label');

  // Ashby marks only the question's title as required (a class; the star is drawn by CSS), never the choices under it:
  // Teza's required "Which stream are you applying for?" was left blank and passed for finished; so did the list under
  // an employer's "Will you require sponsorship ...?", and Submit was clicked
  const ashbyRequired = (el) => {
    const entry = el.closest('.ashby-application-form-field-entry, fieldset');
    const title = entry && entry.querySelector('.ashby-application-form-question-title');
    if (!title || !/required/i.test(title.className || '')) return false;
    if (el.type !== 'radio' && el.type !== 'checkbox') {
      return Array.from(entry.querySelectorAll('input:not([type="hidden"]), select, textarea, [role="combobox"], [aria-haspopup="listbox"]'))
        .every((x) => x === el || x.contains(el) || el.contains(x) || !visible(x) || x.getAttribute('aria-hidden') === 'true');
    }
    // a lone box beside other inputs is a detail of the question, not its answer: "Still Student?" in "Education History"
    return el.type === 'radio' || !!el.closest('.ashby-application-form-input-checkbox-group') ||
      entry.querySelectorAll('input:not([type="hidden"]), select, textarea').length === 1;
  };
  // The disability form (CC-305) pasted into a question's description ends with the real label, "Name*", right above the
  // box, while the title only says "Self Identify"
  const ashbyLastLine = (el) => {
    const entry = el.closest('.ashby-application-form-field-entry');
    const lines = entry ? Array.from(entry.querySelectorAll('p')).map(text).filter(Boolean) : [];
    const last = lines[lines.length - 1] || '';
    return /^[^*]{1,60}\*$/.test(last) && entry.querySelectorAll(CONTROL).length === 1 ? last : '';
  };
  const isRequired = (el, label, container) => {
    const lab = labelElement(el);
    return !!(el.required || el.getAttribute('aria-required') === 'true' ||
       /[*✱]/.test(label) || /\(required\)/i.test(label) ||
       (lab && /required/i.test(lab.className || '')) || ashbyRequired(el) ||
       !!el.closest('.form-group.form-required') ||  // Paylocity: the second box of "Salary Range [ ] to [ ]" has no mark of its own (WEG)
       (container && container.getAttribute && container.getAttribute('aria-required') === 'true') ||
       (container && container.querySelector && container.querySelector('[aria-required="true"], .required, abbr[title="required"]')));
  };
  const hiddenProxy = (el) =>
    el.getAttribute('aria-hidden') === 'true' ||
    (el.tabIndex === -1 && parseFloat(getComputedStyle(el).opacity) < 0.05);
  const stripMarks = (s) => clean(s.replace(/[*✱]/g, ' ').replace(/\(required\)/ig, ' '));

  // rootSelector is a priority list ("a, b, c"): use the first selector that matches, not the first element in the page
  // A bare "form" is the biggest one: an employer's careers page has its newsletter form above the application
  const size = (form) => Array.from(form.querySelectorAll('input:not([type="hidden"]), select, textarea')).length;
  const biggest = () => Array.from(document.forms).sort((a, b) => size(b) - size(a))[0] || null;
  const root = (rootSelector || '').split(',').map((s) => s.trim()).filter(Boolean)
    .map((s) => (s === 'form' ? biggest() : document.querySelector(s))).find(Boolean) || document.body;
  const fields = [];
  const seenGroups = new Set();

  const optionTexts = (members) => {
    const named = members.map(ownLabel);
    if (members.every((m, i) => !named[i] && /^(\d*|on)$/.test(m.value || ''))) {
      // no label, and the words simply follow each button: JazzHR's veteran and disability choices read "1", "2", "0".
      // Words in front of the first one ("Yes ( ) No ( )") may be its own: every button would be called what the next one is, so the values stay
      const words = (n, step) => {
        let t = '';
        for (n = n[step]; n && (n.nodeType === Node.TEXT_NODE || n.nodeType === Node.COMMENT_NODE); n = n[step]) if (n.nodeType === Node.TEXT_NODE) t += n.textContent;
        return clean(t);
      };
      const after = members.map((m) => words(m, 'nextSibling'));
      if (after.every(Boolean) && new Set(after).size === after.length && !words(members[0], 'previousSibling')) return after;
    }
    return members.map((m, i) => named[i] || clean(m.value));
  };
  const groupOf = (input) => {
    const type = input.type || input.getAttribute('role');
    // Ashby names each box of a "select all that apply" question after its own option: read apart, a required "check one
    // of the boxes below" asked for every box at once
    const ashbyGroup = type === 'checkbox' && input.closest('.ashby-application-form-input-checkbox-group');
    if (ashbyGroup) {
      return { scope: ashbyGroup, members: Array.from(ashbyGroup.querySelectorAll('input[type="checkbox"]')),
               key: '|' + (ashbyGroup.dataset.jaId || tagId(ashbyGroup, 'g')) };
    }
    // JazzHR does the same ("How did you hear about this position?" was seven required questions, Direct Agents); the question stands above them.
    // Its two page templates name the question's row differently
    const jazz = type === 'checkbox' && input.matches('.resumator-questionnaire-checkbox') && input.closest('.form-group, .resumator-field-wrapper');
    if (jazz) {
      return { scope: jazz, members: Array.from(jazz.querySelectorAll('.resumator-questionnaire-checkbox')), key: '|' + (jazz.dataset.jaId || tagId(jazz, 'g')) };
    }
    // ApplicantStack too
    const stacked = type === 'checkbox' && input.closest('[data-ja-named]');
    if (stacked) {
      return { scope: stacked, members: Array.from(stacked.querySelectorAll('input[type="checkbox"]')), key: '|' + (stacked.dataset.jaId || tagId(stacked, 'g')) };
    }
    // Oracle's boxes have no name: without their row, every box of the section was one question
    const row = !input.name && input.matches('.input-row__hidden-control') && input.closest('.input-row');
    if (row) {
      return { scope: row, members: Array.from(row.querySelectorAll(`input[type="${type}"]`)), key: '|' + (row.dataset.jaId || tagId(row, 'g')) };
    }
    // Workday's "SMS Opt-in" stands alone, without a name: with "I have a preferred name" it had become one required question called
    // "My Information", after the page
    if (type === 'checkbox' && /-opt-in$/.test(input.getAttribute('data-automation-id') || '')) {
      return { scope: input.parentElement, members: [input], key: '|' + tagId(input) };
    }
    const name = input.name;
    const scope = input.closest('fieldset, [role="radiogroup"], [role="group"]') || input.form || root;
    let members;
    if (name) members = Array.from(scope.querySelectorAll(`input[type="${type}"][name="${CSS.escape(name)}"]`));
    // (one without a name doesn't take in the ones that have: "Present" beside each job made one question of every box of the page, Henderson Products)
    if (!members || members.length === 0) members = Array.from(scope.querySelectorAll(`input[type="${type}"]`)).filter((m) => !m.name);
    return { scope, members, key: (name || '') + '|' + (scope.dataset.jaId || tagId(scope, 'g')) };
  };
  const commonAncestor = (els) => {
    let a = els[0].parentElement;
    while (a && !els.every((e) => a.contains(e))) a = a.parentElement;
    return a || root;
  };

  // Toggle-button questions (Ashby Yes/No): >=2 sibling buttons with aria-pressed, plus a hidden checkbox.
  const consumed = new Set();
  // not an editor's own Bold and Align left
  const toggleParents = new Set(Array.from(root.querySelectorAll('button[aria-pressed]')).filter((b) => !b.closest('[role="toolbar"], .tox')).map((b) => b.parentElement));
  for (const parent of toggleParents) {
    const btns = Array.from(parent.querySelectorAll(':scope > button[aria-pressed]')).filter(visible);
    if (btns.length < 2) continue;
    parent.querySelectorAll('input').forEach((i) => consumed.add(i));
    const hidden = parent.querySelector('input[name]');
    const lab = hidden && document.querySelector(`label[for="${CSS.escape(hidden.name)}"]`);
    const label = (lab && text(lab)) || containerLabel(parent);
    fields.push({
      id: tagId(parent, 'g'), kind: 'buttons', label: stripMarks(label),
      required: /[*✱]/.test(label) || !!(lab && /required/i.test(lab.className || '')),
      options: btns.map((b) => text(b)), option_ids: btns.map((b) => tagId(b, 'o')),
      value: btns.filter((b) => b.getAttribute('aria-pressed') === 'true').map((b) => text(b)),
    });
  }

  // Oracle's pills: a list of <button role="radio"> named by its aria-label. When several may be picked the buttons have no
  // role and carry a "+".
  for (const list of root.querySelectorAll('.cx-select-pills-container')) {
    const btns = Array.from(list.querySelectorAll('button[role], button.cx-select-pill-section')).filter(visible);
    if (!btns.length) continue;
    const row = list.closest('.input-row'), lab = row && row.querySelector('label');
    const label = clean(list.getAttribute('aria-label') || '') || text(lab) || containerLabel(list);
    const on = (b) => b.getAttribute('aria-checked') === 'true' || b.getAttribute('aria-pressed') === 'true';
    fields.push({
      id: tagId(list, 'g'), kind: btns[0].getAttribute('role') === 'radio' ? 'buttons' : 'checkbox', label: stripMarks(label),
      required: /[*✱]/.test(label) || !!(lab && /required/i.test(lab.className || '')) || list.getAttribute('aria-required') === 'true',
      options: btns.map((b) => text(b)), option_ids: btns.map((b) => tagId(b, 'o')), value: btns.filter(on).map((b) => text(b)),
    });
  }

  // SuccessFactors draws its own controls, each in a .RCMFormField named by a label.rcmFormFieldLabel: radios are
  // <span role="radio">, dates SAP's calendar element, and a file is a tile whose dialog holds the input.
  const sfLabel = (el) => {
    const box = el.closest('.RCMFormField');
    return text((el.id && document.querySelector(`label[for="${CSS.escape(el.id)}"]`)) || (box && box.querySelector('label.rcmFormFieldLabel')));
  };
  for (const g of root.querySelectorAll('.radioGroup[role="radiogroup"]')) {
    // "No Selection" is the empty answer drawn as a choice
    const all = Array.from(g.querySelectorAll('[role="radio"]')).filter(visible).map((r) => ({
      r, t: clean((r.getAttribute('aria-labelledby') || '').split(/\s+/).map((i) => text(byId(i))).join(' ')) }));
    const opts = all.filter((o) => !/^no selection$/i.test(o.t));
    if (!opts.length) continue;
    const label = sfLabel(g) || containerLabel(g);
    fields.push({
      id: tagId(g, 'g'), kind: 'buttons', label: stripMarks(label), required: /[*✱]/.test(label) || g.getAttribute('aria-required') === 'true',
      options: opts.map((o) => o.t), option_ids: opts.map((o) => tagId(o.r, 'o')),
      value: opts.filter((o) => o.r.getAttribute('aria-checked') === 'true').map((o) => o.t),
    });
  }
  for (const d of root.querySelectorAll('.datePicker *')) {
    if (!/^ui5-date-picker/.test(d.localName) || !visible(d) || d.disabled) continue;  // closed by another answer: Seagate's End Date after "Did you graduate?" No
    const said = sfLabel(d.closest('.datePicker')) || clean(d.getAttribute('title') || ''), label = said.replace(/ Required$/, '');  // CRH says it in words
    fields.push({
      id: tagId(d, 'd'), kind: 'date_parts', label: stripMarks(label), required: /[*✱]/.test(label) || label !== said || d.hasAttribute('required'),
      format: (d.getAttribute('format-pattern') || 'MM/DD/YYYY').toUpperCase(), typed: true, part_ids: [tagId(d, 'd')],
      value: d.value || d.getAttribute('value') || '',
    });
  }
  for (const w of root.querySelectorAll('.attachWrapper')) {
    const icon = w.querySelector('.addAttachments, .removeAttachments');
    if (!icon || !visible(w)) continue;
    const label = text(byId((icon.getAttribute('aria-labelledby') || '').split(/\s+/)[0])) || text(w.querySelector('.attachmentLabel'));
    const has = icon.matches('.removeAttachments') || !!w.querySelector('.successBtn');  // a required file has a pencil, not a bin (AMETEK)
    fields.push({ id: tagId(icon), kind: 'file', label: stripMarks(label), required: /[*✱]/.test(label), tile: true, accept: '',
                  value: has ? text(w.querySelector('[id$="_attachDownloadLabelLink"]')) || 'file' : '' });
  }
  // SuccessFactors' older form: "Your Resume is not on file. Click here to attach your Resume", then "<name>'s
  // Resume (pdf)" with a pencil. Not on the profile before it, where the site would write a profile from the file
  if (document.getElementById('fbja_apply')) for (const w of root.querySelectorAll('#uploadResume, #uploadCoverLetter')) {
    const link = w.querySelector('[id$=":_uploadButton"]'), row = w.closest('tr'), has = w.querySelector('.resume_exists');
    if (!link || !visible(link)) continue;
    const label = text(row && row.querySelector('th')) || (w.id === 'uploadResume' ? 'Resume' : 'Cover Letter');
    fields.push({ id: tagId(link), kind: 'file', label: stripMarks(label), required: /[*✱]/.test(label) || link.getAttribute('aria-required') === 'true', tile: true,
                  accept: '', value: has ? text(has.querySelector('.openAttach')) || 'file' : '' });
  }
  // The profile before that form, at employers that want a resume there as well. Where it isn't
  // required (Freeman) the site would only write a profile from the file, and it stays as it is
  for (const w of root.querySelectorAll('.candProfileUpperRight .candidate_summary')) {
    const link = w.querySelector('[id$=":_uploadButton"][aria-required="true"]'), has = w.querySelector('.resume_exists');
    const what = link && visible(link) && /(?:^(?:upload|update)|attach your)\s+(.+)$/i.exec(clean(link.getAttribute('aria-label')) || text(link));
    if (what) fields.push({ id: tagId(link), kind: 'file', label: what[1], required: true, tile: true, profile: true, accept: '',
                            value: has ? text(has.querySelector('.openAttach')) || 'file' : '' });
  }

  // Workday date pickers (MM/YYYY, MM/DD/YYYY, YYYY): one hidden spinbutton input per part behind an "MM/YYYY"
  // display, so the loop below never sees them. Report each picker as one date_parts field with its format.
  const PART = { Month: 'MM', Day: 'DD', Year: 'YYYY' };
  const pickers = new Map();
  for (const inp of root.querySelectorAll('input[data-automation-id^="dateSection"]')) {
    const m = (inp.getAttribute('data-automation-id') || '').match(/^dateSection(Month|Day|Year)-input$/);
    const box = m && (inp.closest('[data-automation-id="dateInputWrapper"]') || inp.closest('[role="group"]'));
    if (!box) continue;
    consumed.add(inp);
    if (!pickers.has(box)) pickers.set(box, []);
    pickers.get(box).push({ inp, part: m[1] });
  }
  // An employer titles them "Your Work Experience 2" / "Your Experience 1" / "Your Education 1", an employer "Professional
  // Experience 1", an employer "Work or Other Experience 5", an employer "Work History (Optional) 1" / "Education (Required) 1":
  // all named "Work Experience N" / "Education N" like everywhere else (section headings: forms.WORK_SECTION)
  const ENTRY = new RegExp(String.raw`^((your|my)\s+)?(professional\s+)?(work( or other)? experience|experience|employment|`
    + String.raw`(employment|work) (history|details?)|job history|where have you worked\??|education( history)?|schools? attended)(\s*\((optional|required)\))?\s*\d+$`, 'i');
  const entryLabel = (t) => `${/education|school/i.test(t) ? 'Education' : 'Work Experience'} ${t.match(/\d+$/)[0]}`;
  // SuccessFactors: "Row number 2" of a section named by its bar ("Previous Employment", "Formal Education", "Language Skills")
  const sfRow = (el) => {
    const part = el.closest('.rcmSectionComponent'), sec = part && part.closest('.rcmFormSection');
    const mark = part && byId(part.id.replace(/_sectionComponent$/, '_rowNum'));
    if (!mark || !sec) return '';
    const n = Array.from(sec.querySelectorAll('[id$=":_rowNum"]')).indexOf(mark) + 1;
    const name = text(sec.querySelector('.rcmFormSectionTopBar span:not([id]):not([class])')) || text(sec.querySelector('.rcmFormSectionTitle'));
    return `${/education/i.test(name) ? 'Education' : /employment|work|experience/i.test(name) ? 'Work Experience' : name} ${n}`;
  };
  // The profile's rows have no number, only "Entry 2 of 5", and say "Undo" once they are taken out
  const takenOut = (row) => !!row.querySelector('.undo_button');
  const profileRow = (row) => {
    const sec = row.closest('.sfCollapse[role="region"]'), name = sec ? clean(sec.getAttribute('aria-label')) : '';
    const n = sec ? Array.from(sec.querySelectorAll('.bg_info.bgElem')).filter((r) => !takenOut(r)).indexOf(row) + 1 : 0;
    // the same lists as in ats_successfactors_profile.py: "Volunteer Experience" and "Work Permits" are not the resume's jobs
    return n && name ? `${/education/i.test(name) ? 'Education' : /employment|work|experience/i.test(name) && !/volunt|permit|visa|authori[sz]|eligib|preference|language|licen[cs]|certif|referenc/i.test(name) ? 'Work Experience' : name} ${n}` : '';
  };
  const entryName = (el) => {  // "Work Experience 2": which repeated block a From/To picker belongs to
    if (el.closest('.rcmFormSection')) return sfRow(el);
    if (el.closest('.bg_info.bgElem')) return profileRow(el.closest('.bg_info.bgElem'));
    // Dayforce: in the ids only. Paylocity: a job's address ("State" after "Country" had no name of its own)
    const rec = (el.id || '').match(/_(educationHistory|workHistory|employmentHistory)_(\d+)_/) ||
      (el.id || '').match(/^public-candidate-(work-history|education)-(?:address|history)-(\d+)-/);
    if (rec) return `${/^education/.test(rec[1]) ? 'Education' : 'Work Experience'} ${Number(rec[2]) + 1}`;
    for (let a = el.parentElement, d = 0; a && a !== root && d < 10; a = a.parentElement, d++) {
      const ids = a.getAttribute('aria-labelledby');
      const t = ids ? clean(ids.split(/\s+/).map((i) => text(byId(i))).join(' ')) : '';
      if (ENTRY.test(t)) return entryLabel(t);
      // Paylocity writes "Work History 1" in a plain <div>
      const h = Array.from(a.children).find((c) => (c.matches('h2, h3, h4, h5, [role="heading"]') || !c.querySelector(CONTROL)) && ENTRY.test(text(c)));
      if (h) return entryLabel(text(h));
    }
    return '';
  };
  for (const [box, parts] of pickers) {
    if (!visible(box) || parts.some((p) => p.inp.disabled)) continue;
    const wrap = box.closest('[data-automation-id^="formField"]');
    const lab = (wrap && wrap.querySelector('label, legend')) || labelElement(parts[0].inp);
    const label = (lab && text(lab)) || containerLabel(box);
    const entry = entryName(box);
    const got = parts.map((p) => (p.inp.value || p.inp.getAttribute('aria-valuenow') || '').replace(/\D/g, ''));
    fields.push({
      id: tagId(box, 'd'), kind: 'date_parts', label: stripMarks(entry ? `${entry} — ${label}` : label),
      required: /[*✱]/.test(label) || parts.some((p) => p.inp.getAttribute('aria-required') === 'true'),
      format: parts.map((p) => PART[p.part]).join('/'), part_ids: parts.map((p) => tagId(p.inp)),
      value: got.every(Boolean) ? got.join('/') : '',
    });
  }

  for (const el of root.querySelectorAll('input, select, textarea, [role="combobox"], button[aria-haspopup="listbox"]')) {
    if (el.closest('.react-datepicker')) continue;  // the list of years in an open calendar was a question of its own: "To" (Brooks, 2026-12-30)
    const tag = el.tagName.toLowerCase();
    const type = (el.getAttribute('type') || '').toLowerCase();
    if (tag === 'input' && ['hidden', 'submit', 'button', 'reset', 'image'].includes(type)) continue;
    if (el.disabled || consumed.has(el)) continue;
    if (el.matches('.select2-search__field') && el.closest('.select2-selection--multiple[role="combobox"]')) continue;  // that box is listed itself (Avature's skills)
    // the cookie banner's hidden switches have no name either: they made one question of every check box
    if (el.closest('#onetrust-consent-sdk') || el.matches('.cookiecheckbox')) continue;  // SuccessFactors' own banner (CRH)
    // An employer's job alerts, ticked beforehand: the adapter switches them off (SuccessFactors._account_boxes)
    if (/^fbclc_(campaignE|e)mailEnabled$/.test(el.id)) continue;
    // An employer's "Job Duties": TinyMCE hides the text box and types into a little page of its own beside it
    const frame = tag === 'textarea' && el.id && !visible(el) ? document.getElementById(`${el.id}_ifr`) : null;
    const editor = frame && frame.tagName === 'IFRAME' && visible(frame) && frame.contentDocument && frame.contentDocument.body ? frame : null;
    if (type !== 'file' && type !== 'radio' && type !== 'checkbox' && !editor && hiddenProxy(el)) continue;

    // ClearCompany: "Present" beside each end date, and "Two weeks from accepting terms of an offer letter" beside the start date, none with a name: one required question of them all. The date is what is given (ats_clearcompany._rows sees to the jobs)
    if (el.matches('input.present-date-option')) continue;
    if (tag === 'input' && (type === 'radio' || type === 'checkbox')) {
      const g = groupOf(el);
      if (seenGroups.has(g.key)) continue;
      seenGroups.add(g.key);
      const members = g.members.filter((m) => visible(m) || visible(m.closest('label')) || (m.id && visible(document.querySelector(`label[for="${CSS.escape(m.id)}"]`))));
      if (members.length === 0) continue;
      if (type === 'checkbox' && members.length === 1) {
        const m = members[0];
        const own = ownLabel(m);
        const q = containerLabel(m);
        const label = own && q && own !== q && !/^(Education|Work Experience) \d+ — /.test(own) ? `${q} — ${own}` : own || q;
        fields.push({ id: tagId(m), kind: 'checkbox_single', label: stripMarks(label), required: isRequired(m, label, null), value: m.checked, options: [] });
        continue;
      }
      const anc = g.scope && g.scope !== root && g.scope.contains(members[0]) && g.scope.tagName !== 'FORM' ? g.scope : commonAncestor(members);
      let label = (anc.dataset || {}).jaNamed ? text(byId(anc.getAttribute('aria-labelledby'))) : '';  // ats_applicantstack.py: the star or a "Yes" stood in the group before the first button
      for (const c of label ? [] : anc.children) {
        if (c.matches('legend, label, [class*="label" i], [class*="question" i]') && !c.querySelector(CONTROL)) {
          label = text(c);
          // Paylocity's "Question Required" under the choices is the complaint about them
          if (/^(this )?(question|field|answer)?( is)? ?required\W*$/i.test(label)) label = '';
          if (label) break;
        }
      }
      // the legend only points at the question, or the label is for the box around the choices (Dayforce: every question
      // of a questionnaire was named after the page)
      const legend = Array.from(anc.children).find((c) => c.matches('legend[aria-labelledby]'));
      if (!label && legend) label = clean(legend.getAttribute('aria-labelledby').split(/\s+/).map((i) => text(byId(i))).join(' '));
      for (let a = members[0].parentElement; !label && a; a = a.parentElement) {
        const l = a.id && document.querySelector(`label[for="${CSS.escape(a.id)}"]`);
        if (l) label = text(l);
        if (a === anc) break;
      }
      if (!label) {  // the question is a plain paragraph above the choices, in the same box (Paylocity)
        const above = [];
        for (const c of anc.children) {
          if (c.matches(CONTROL) || c.querySelector(CONTROL)) break;
          if (visible(c)) above.push(text(c));
        }
        const t = clean(above.join(' '));
        if (t.length < 500 && !PAGE_NOTE.test(t) && !WIDGET_TEXT.test(t)) label = t;
      }
      if (!label) {
        const ids = anc.getAttribute && anc.getAttribute('aria-labelledby');
        if (ids) label = clean(ids.split(/\s+/).map((i) => text(byId(i))).join(' '));
      }
      if (!label) label = containerLabel(anc);
      // Avature, where the employer left the question's own title empty (only its star): the words are a block of text of their own
      // right above it. After every other place a title can have
      const told = stripMarks(label) ? null : anc.closest('.fieldSpec--label--hidden')?.previousElementSibling;
      if (told && told.matches('.fieldSpec.TextField') && told.querySelector('.WizardFieldDescription') && !told.querySelector(CONTROL) && visible(told)
          && text(told).length < 1500 && !/^\W*(please )?(choose|select|pick|check|mark)\b.{0,60}$/i.test(text(told))) label = text(told);
      const names = optionTexts(members);
      const opts = members.map((m, i) => ({ id: tagId(m), text: names[i], checked: m.checked })).filter((o) => !/^no selection$/i.test(o.text));
      fields.push({
        id: tagId(anc, 'g'), kind: type === 'radio' ? 'radio' : 'checkbox', label: stripMarks(label),
        required: isRequired(members[0], label, anc) || members.some((m) => m.required),
        options: opts.map((o) => o.text), option_ids: opts.map((o) => o.id),
        value: opts.filter((o) => o.checked).map((o) => o.text),
      });
      continue;
    }

    if (tag === 'input' && type === 'file') {
      const own = ownLabel(el);
      const q = containerLabel(el);
      let label = clean(`${q} ${own && own !== q && !WIDGET_TEXT.test(own) ? own : ''}`) || clean(el.name || el.id);
      // Workday's box says only "Upload a file (5MB max)"; the heading of its section says what for (an employer: the optional
      // "Resume/CV" box was left empty after the draft's old resume had been removed)
      if (/^upload /i.test(label) && !/resume|\bcv\b|cover letter|transcript/i.test(label)) {
        const heads = Array.from(root.querySelectorAll('h1, h2, h3, h4, h5')).filter((h) =>
          visible(h) && (h.compareDocumentPosition(el) & Node.DOCUMENT_POSITION_FOLLOWING));
        const head = heads.length ? text(heads[heads.length - 1]) : '';
        if (/^(resume|cv\b|curriculum)/i.test(head)) label = `${head} — ${label}`;
      }
      // Dayforce: "Attachment:" under a "Resume Upload" title; only the box's own id says what it is for
      const kind = /resume|\bcv\b|cover letter|transcript/i.test(label) ? '' :
        /(^|[^a-z])(resume|cv)([^a-z]|$)/i.test(el.id || el.name) ? 'Resume' : /cover_?letter/i.test(el.id || el.name) ? 'Cover Letter' : '';
      if (kind) label = `${kind} — ${label}`;
      // Jobvite keeps each box in a "Dropbox / File / Paste" popup at the end of the page; the button that opens the
      // popup, in the same order, says what the file is
      let opener = null;
      const popup = el.closest('.jv-add-attachment');
      if (popup) {
        const boxes = Array.from(document.querySelectorAll('.jv-add-attachment')).filter((p) => p.querySelector('input[type="file"]'));
        opener = document.querySelectorAll('button[jv-add-attachment]')[boxes.indexOf(popup)] || null;
        if (opener) label = clean(opener.getAttribute('attachment-label') || '') || label;
      }
      // An employer draws the box anew after the upload: the input is empty again, the file's name stands inside its label. Breezy kept the file of a
      // broken-off visit: the box is empty, and the file's name is the only caption it has. forms.file_there decides whether
      // such words are a file's name, or say what to send ("Resume in .doc or .pdf", "Consent-Form.pdf")
      const wrap = el.closest('label');
      const said = [wrap && text(wrap), stripMarks(label)].filter((t) => t && /\.(pdf|docx?|rtf|txt)$/i.test(t));
      fields.push({ id: tagId(el), kind: 'file', label: stripMarks(label), required: isRequired(opener || el, label, null), value: el.files && el.files.length ? el.files[0].name : '', said, accept: el.accept || '' });
      continue;
    }

    if (!visible(el) && !editor) continue;
    // Workday dropdown buttons announce themselves as "Select One Required": that's a caption, not the question
    const own = ownLabel(el);
    // ...and once picked, as "No Required" / "F-1 OPT Required": the current value, not the question
    const current = clean(tag === 'input' ? el.value : text(el)).toLowerCase();
    const generic = /^(select( one)?|choose( one)?|search|please select)( required)?$/i.test(own) ||
      (!!current && own.replace(/\s*required$/i, '').toLowerCase() === current);
    let asked = (generic ? containerLabel(el) || own : own || containerLabel(el)) ||
      clean(el.getAttribute('placeholder') || el.name || '');
    // BambooHR's dropdown buttons read "State –Select–" / "Country United States": the end is what is picked now
    const picks = ['select', 'textarea', 'input'].includes(tag) ? '' : text(el);
    if (picks && asked.length > picks.length + 1 && asked.endsWith(' ' + picks)) asked = clean(asked.slice(0, -picks.length));
    // a box that turns what is typed into tags: named after its first tag, and empty although the site had filled it from
    // the resume, so every skill was added again (Paylocity)
    const tagBox = el.closest('.react-tagsinput');
    if (tagBox) asked = clean(containerLabel(tagBox) || el.getAttribute('placeholder') || asked);
    let label = ashbyLastLine(el) ? `${asked} — ${ashbyLastLine(el)}` : asked;
    // Recruiterflow: one "Full Name" over two boxes, "First name" and "Last name" only inside them. Both got the whole name.
    const part = clean(el.getAttribute('placeholder') || '');
    if (/^(first|given|middle|last|family) ?name$/i.test(part) && /^(your |legal |full )*name$/i.test(stripMarks(label))) label = part + (isRequired(el, label, null) ? ' *' : '');
    const base = { id: tagId(el), label: stripMarks(label), required: isRequired(el, label, null), placeholder: el.getAttribute('placeholder') || '' };
    if (/^info(Min|Max)imumDesiredSalary$/.test(el.getAttribute('data-automation-id') || '')) base.amount_only = true;

    if (tag === 'select') {
      const unanswered = el.options.length > 1 && /^no answer$/i.test(clean(el.options[0].text)) ? clean(el.options[0].text) : null;
      const placeholder = (t) => t === unanswered || /^((please )?(select|choose)(?!(s|n|d|ed|ing)\b)|--)/i.test(t) && !DECLINED.test(t);
      const opts = Array.from(el.options).map((o) => clean(o.text)).filter((t) => t && !placeholder(t));
      // Zotec (JazzHR): the selected placeholder "-- No answer --" has a value, and "No" in it passed for an answer.
      // Its older forms have a bare "No answer" in first place
      const picked = el.selectedIndex >= 0 && el.value ? clean(el.options[el.selectedIndex].text) : '';
      if (el.multiple) {  // Delta's "select all that apply" is one tall list; read as a drop-down it got a single answer
        const all = Array.from(el.options).filter((o) => opts.includes(clean(o.text)));
        fields.push({ ...base, kind: 'checkbox', options: opts, option_ids: all.map((o) => tagId(o, 'o')), value: all.filter((o) => o.selected).map((o) => clean(o.text)) });
      } else fields.push({ ...base, kind: 'select', options: opts.slice(0, 5000), option_count: opts.length, value: placeholder(picked) ? '' : picked });
    } else if (el.getAttribute('data-uxi-widget-type') === 'selectinput') {
      // Workday search-and-pick prompt; selection is announced as "1 item selected, <value>"
      const box = el.closest('[data-automation-id="multiSelectContainer"]') || el.parentElement;
      const note = text(box && box.querySelector('[data-automation-id="promptAriaInstruction"]'));
      const m = note.match(/selected,\s*(.+)$/i);
      const pills = box ? Array.from(box.querySelectorAll('[data-automation-id="selectedItem"]')).map(text).filter(Boolean) : [];
      fields.push({ ...base, kind: 'combobox', editable: true, prompt: true, options: [], value: m ? m[1] : pills.join(', ') });
    } else if (el.getAttribute('role') === 'combobox' || el.getAttribute('aria-haspopup') === 'listbox' || el.getAttribute('aria-autocomplete')) {
      let value = tag === 'input' ? el.value : text(el);
      const control = el.closest('[class*="control"], [class*="Control"]');
      const shown = control && control.querySelector('[class*="singleValue"], [class*="single-value"], [class*="multiValue"], [class*="multi-value"], .Select-value-label');
      if (shown) value = text(shown);
      const drawn = el.closest('[aria-haspopup="listbox"]');  // Paylocity: the same, inside its own wrapper
      if (drawn && drawn !== el && !value) value = text(drawn.querySelector('[class*="single-value"]'));
      const ant = el.closest('.ant-select');  // Dayforce: the box is empty, the choice is drawn beside it
      if (ant && !value) value = Array.from(ant.querySelectorAll('.ant-select-selection-item')).map(text).join(', ');
      // Phenom's "What is your work style?": read as empty, the pick beside the box was entered a second time, and its words stayed in the box
      const several = el.closest('.rbt-input-multi');
      if (several) value = Array.from(several.querySelectorAll('.rbt-token')).map((t) => clean(Array.from(t.childNodes).filter((n) => n.nodeType === 3 || n.nodeType === 1 && !n.matches('button, .close, .rbt-close, .sr-only, .visually-hidden')).map((n) => n.textContent).join(''))).filter(Boolean).join(', ');
      if (el.matches('.select2-selection--multiple')) value = Array.from(el.querySelectorAll('.select2-selection__choice')).map((c) => c.title || text(c)).join(', ');
      if (/^\W*(select|choose)(?!(s|n|d|ed|ing)\b)/i.test(value) && !DECLINED.test(value)) value = '';
      // a list that can only be picked from has a read-only input (Dayforce's "Preferred Contact Method")
      // an employer (Avature): the list shows ten countries and a search box, and asks the site for the rest once something is typed
      const single = el.matches('.select2-selection--single, .select2-selection--multiple') && el.closest('.select2-container');
      const real = single && single.parentElement.querySelector('select.select2-hidden-accessible');
      const searches = !!real && Array.from(real.options).filter((o) => o.value && !o.selected).length === 0;
      const known = el.dataset.jaOptions ? JSON.parse(el.dataset.jaOptions) : [];  // an adapter has read its list from the page (ats_teamtailor)
      fields.push({ ...base, kind: 'combobox', editable: tag === 'input' && !el.readOnly, options: known, ...(known.length ? { option_count: known.length } : {}), value, ...(searches ? { searches } : {}) });
    } else if (editor) {
      fields.push({ ...base, id: tagId(editor), kind: 'textarea', rich: true, value: editor.contentDocument.body.innerText.replace(/\u00a0/g, ' ').trim(), maxlength: null });
    } else if (tag === 'textarea') {
      fields.push({ ...base, kind: 'textarea', value: el.value, maxlength: el.maxLength > 0 ? el.maxLength : null });
    } else if (tag === 'input') {
      // A new text field or a label containing just "code" could be an address field (ZIP Code).
      // Eightfold puts autocomplete="one-time-code" on phone, city and link boxes to keep the browser from
      // filling them: that mark counts only for a box that is short, unnamed or named after a code.
      const asks = [base.label, base.placeholder].join(' ').trim();
      const oneTime = el.autocomplete === 'one-time-code' && (!asks || (el.maxLength > 0 && el.maxLength <= 10) ||
        (asks.length < 60 && /\b(code|otp|pin|passcode)[\s:*]*$|^\W*(code|digit)\b/i.test(asks) && !/\b(zip|postal|country|area|dial)/i.test(asks)));
      if (['', 'text', 'number', 'tel'].includes(type) && !el.readOnly &&
          (oneTime ||
           /\b(?:(?:security|verification|one[ -]?time|email)[ _-]*code|otp)\b/i.test(
             [base.label, base.placeholder, el.name, el.id].join(' ').replace(/_/g, ' ')))) {
        base.codeField = true;
        base.codeLength = el.maxLength > 0 ? el.maxLength : null;
      }
      if ((el.maxLength >= 60 || el.maxLength >= 15 && /\bjob title\b|(^|— )(position )?title$/i.test(base.label || '')) && ['', 'text'].includes(type)) base.maxlength = el.maxLength;  // short ones are phone parts and codes
      if (el.dataset.jaDate) {  // a plain box for a whole date; the adapter has found out how the page wants it written (Cornerstone)
        fields.push({ ...base, kind: 'date_parts', format: el.dataset.jaDate, typed: true, part_ids: [base.id], value: el.value });
        continue;
      }
      const tags = tagBox ? Array.from(tagBox.querySelectorAll('.react-tagsinput-tag')).map(text) : undefined;
      fields.push({ ...base, kind: ['email', 'tel', 'url', 'number', 'date', 'month'].includes(type) ? type : ['', 'text'].includes(type) && (el.inputMode === 'decimal' || /\(expected a number\)/i.test(el.title)) ? 'number' : 'text', ...(tags ? { tags } : {}),
        value: tags ? tags.join(', ') : type === 'password' ? (el.value ? '••••' : '') : el.value, ...(type === 'password' ? { secret: true } : {}) });  // a password never leaves the page
    }
  }

  // page order (toggle groups and date pickers were collected first), so the planner reads questions in context
  const at = (f) => document.querySelector(`[data-ja-id="${f.id}"]`);
  // fields inside a repeated block carry its name ("Education 1 — Overall Result (GPA)"), so answers go to the right entry
  // SuccessFactors' own names in those blocks, said the way every other site says them
  const SF_NAMES = { type: 'Degree', subject: 'Field of Study', 'from date': 'From', 'summary of work performed': 'Description' };
  for (const f of fields) {
    const el = at(f);
    // An employer's own questions stand in a table row of their own; the list in the next row is only called "Please select one of
    // the options", and the salary box "Please provide a salary range". Colgate's list is only called
    // "Indicate Yes or No.", under "To your knowledge, are you related to a Colgate employee?"; Daiichi Sankyo's, "Please select
    // an option"
    const BOX = 'input:not([type=hidden]), select, textarea, [contenteditable="true"], [role="combobox"], [role="listbox"], [role="radio"], [role="checkbox"]';
    const holds = (s) => [s, ...s.querySelectorAll('*')].some((e) => e.matches(BOX) && visible(e));
    // the vaguer ones only on SuccessFactors' form, where they were seen: elsewhere "Select an option" is any list without a name,
    // and what stands above it may be the question before
    const HINT = el && el.closest('.RCMFormField, .rcmFormSection')
      ? /^(please )?(select (one of the options|an option)|make (a )?selection( here)?|provide a salary range|((indicate|select|choose|answer)( either)? )?yes( or |\/)no)\W*$/i
      : /^(please )?(select one of the options|provide a salary range|(indicate|select|choose|answer)( either)? yes or no)\W*$/i;
    if (el && HINT.test(f.label || '')) {
      const row = el.closest('tr');
      let up = row && row.previousElementSibling;
      if (!(up && visible(up) && text(up))) up = null;
      for (let n = el, depth = 0; !up && n && depth < 8 && !n.matches('form, body'); n = n.parentElement, depth++) {
        let s = n.previousElementSibling;
        // Colgate's label has a help icon behind it: a character of an icon font, no word
        while (s && !holds(s) && !(visible(s) && /\p{L}/u.test(text(s)) && !HINT.test(stripMarks(text(s))))) s = s.previousElementSibling;
        if (s && holds(s)) break;  // another question's box: what stands above it belongs to that one
        if (s && !text(s).includes('?')) break;  // further away only what asks something
        up = s;
      }
      if (up && !up.querySelector('input:not([type=hidden]), select, textarea, button, [role="combobox"]')) {
        const asks = stripMarks(text(up)), short = asks.length > 900 ? `${asks.slice(0, 250)} … ${asks.slice(-600)}` : asks;
        f.label = /salary/i.test(f.label) ? `${short} ${f.label}` : short;
      }
    }
    const entry = el && entryName(el);
    if (entry && /^(Education|Work Experience) /.test(entry) && el.closest('.rcmFormSection, .bg_info.bgElem')) {
      f.label = SF_NAMES[(f.label || '').toLowerCase()] || f.label;
      f.own_row = true;  // the n-th row is the resume's n-th entry: ats_successfactors_form.py made it so
    }
    if (el && el.dataset.jaOwnRow) f.own_row = true;  // an empty form asks for them in the resume's order (ats_paycor.py)
    if (el && el.matches('.rcmpaginatedselectinput')) f.paged = true;
    if (entry && !f.label.startsWith(entry)) f.label = `${entry} — ${f.label}`;
  }
  // a box that opened under a question answered "Other" and is titled only "Additional Details" (Dayforce's source), or one of
  // Dayforce's questionnaires under any answer: "N/A" went under "Other" university and under Yes to sponsorship
  fields.forEach((f) => {
    const comments = /^enter additional comments here$/i.test(f.label);
    if (!(comments || /^(additional )?(details|information)$/i.test(f.label)) || !['text', 'textarea'].includes(f.kind)) return;
    const el = at(f);
    const above = fields.filter((o) => o !== f && at(o) && (at(o).compareDocumentPosition(el) & Node.DOCUMENT_POSITION_FOLLOWING))
      .sort((a, b) => (at(a).compareDocumentPosition(at(b)) & Node.DOCUMENT_POSITION_FOLLOWING ? 1 : -1))[0];
    if (above && /^other\b/i.test(String(above.value || ''))) f.label = `If you selected "Other" above, please specify — ${f.label} (${above.label})`;
    else if (above && comments) f.label = `${f.label} (${above.label})`;
  });
  // Greenhouse repeats its education / employment blocks with numbered ids (school--0, degree--1, …) and no titles
  for (const f of fields) {
    const el = at(f);
    const m = el && !/^(work experience|education) \d+ —/i.test(f.label) && (el.id || '').match(/--(\d+)$/);
    if (!m) continue;
    const n = m[1];
    let kind = null;
    for (let a = el.parentElement, d = 0; a && d < 8 && !kind; a = a.parentElement, d++) {
      if (a.querySelector(`[id="school--${n}"]`)) kind = 'Education';
      else if (a.querySelector(`[id^="company"][id$="--${n}"], [id^="employer"][id$="--${n}"]`)) kind = 'Work Experience';
    }
    if (kind) f.label = `${kind} ${Number(n) + 1} — ${f.label}`;
  }
  fields.sort((a, b) => {
    const x = at(a), y = at(b);
    return x && y && x !== y ? (x.compareDocumentPosition(y) & Node.DOCUMENT_POSITION_FOLLOWING ? -1 : 1) : 0;
  });

  // Controls of the site around the form (search box, site language, job alerts, map switch, "Link to This Job"): on a
  // company's own page they are not part of the application (Adapter.relevant)
  const SITE_PART = 'header, nav, footer, [role="banner"], [role="navigation"], [role="search"], [role="contentinfo"], ' +
    '.rcmUserLangDropDown, .rcmCareerLangDropDown, [class*="jobalert" i], [class*="job-alert" i], [class*="savesearch" i], [id*="savesearch" i], [class*="subscribe" i]';
  const SITE_LABEL = new RegExp('^(skip to main content\\W*)?(search( (for|jobs?|by( (key ?words?|location|job)\\b.*)?))?|key ?words?|show map|' +
    'link to this job|sort( by)?( and filter)?|select how often .* alert.*)$', 'i');
  for (const f of fields) {
    const el = at(f);
    const row = el && el.closest('.bg_info.bgElem');
    f.chrome = !!el && (!!el.closest(SITE_PART) || !!(row && takenOut(row)) || SITE_LABEL.test(f.label || '') ||
      /^lang(uage)?[-_]?(select|switch|pick|choose)/i.test(el.id || el.getAttribute('name') || '') ||
      (el.readOnly && /^https?:/.test(el.value || '') && location.href.startsWith(el.value)));
  }

  // The site's own words under a question, kept apart from the question itself: an employer's signature box says "Please enter
  // your full name and today's date" only there, and got the name alone. Never merged into the label, so
  // what is required and which saved answer fits still go by the question.
  const QUESTION = '.field-wrapper, .ashby-application-form-field-entry, .application-question, .ant-form-item, .jv-form-field, ' +
    '[data-automation-id^="formField-"], .form-group, .fieldSpec, fieldset';
  const HELP = '[class*="question-description" i], [class*="field-description" i], [class*="post-label-description" i], ' +
    '[class*="consent-description" i], [class*="help-text" i], [class*="helptext" i], [class*="help-block" i], .form-text, p.description, ' +
    '.ant-form-item-extra, [data-automation-id="helpText"], [data-automation-id="richText"]';
  const NOT_HELP = '[class*="placeholder" i], [class*="error" i], [class*="counter" i], [role="alert"], [role="option"], [id$="-error"], [id*="placeholder"]';
  const noteOf = (f) => {
    const el = document.querySelector(`[data-ja-id="${(f.option_ids || f.part_ids || [])[0] || f.id}"]`);
    if (!el) return '';
    const group = el.closest('[role="radiogroup"], [role="group"], fieldset');
    const ids = [el, group].filter(Boolean).flatMap((e) => [
      ...(e.getAttribute('aria-describedby') || '').split(/\s+/), ...(e.id ? [`${e.id}-description`, `${e.id}_post_label_description`] : [])]);
    const box = el.closest(QUESTION);
    // a container holding other questions as well can't say which one its words are about
    const others = box && fields.some((o) => o !== f && box.contains(document.querySelector(`[data-ja-id="${(o.option_ids || o.part_ids || [])[0] || o.id}"]`)));
    const parts = [...new Set([...ids.map(byId), ...(box && !others ? box.querySelectorAll(HELP) : [])])]
      .filter((e) => e && visible(e) && !e.matches(NOT_HELP) && !e.closest(NOT_HELP) && !e.contains(el) && !e.querySelector(CONTROL));
    const seen = [];
    for (const t of parts.map(text)) {
      if (t && !PAGE_NOTE.test(t) && !(f.label || '').includes(t) && !seen.some((s) => s.includes(t))) seen.push(t);
    }
    const all = seen.join(' ');
    return all.length > 700 ? `${all.slice(0, 450)} … ${all.slice(-230)}` : all;
  };
  for (const f of fields) f.note = noteOf(f);
  // a statement that stands apart from the box that accepts it and from the signature under it (ats_paycor.py says which)
  for (const f of fields) {
    const box = at(f), told = box && box.dataset.jaTerms ? box.dataset.jaTerms.split(' ').map((id) => text(byId(id))).filter(Boolean).join('\n') : '';
    if (!told) continue;
    f.note = told.slice(0, 3000);
    if (f.kind === 'checkbox_single') f.terms = told.slice(0, 12000);
  }
  // what a consent box says yes to: the text it stands under, when that is a block of its own with no other question in it
  // (Dayforce's last page: "I agree to the Candidate Acknowledgement", worded by each employer). Under a bare "I agree" it is
  // the question itself: nobody could say yes to it unseen, nor take over the yes given to another employer's
  const BARE_YES = /^(\W*\b(yes|i|we|hereby|agree|accept|acknowledge|consent|certify|confirm|understand|have|read|and|to|the|all|of|this|these|above|below|following|terms|conditions|statement|disclaimer|agreement)\b)+\W*$/i;
  for (const f of fields) {
    if (f.kind !== 'checkbox_single' || f.terms || !/agree|accept|acknowledg|consent|certif/i.test(f.label || '')) continue;
    const box = at(f), bare = BARE_YES.test(f.label), long = (f.label || '').length + 150;
    let said = '';
    for (let a = box && box.parentElement; a && a !== document.body && said.length < long; a = a.parentElement) {
      if (Array.from(a.querySelectorAll('input:not([type=hidden]), select, textarea, [role=combobox]')).some((x) => x !== box && visible(x))) break;
      said = text(a);
    }
    if (said.length < (bare ? long - 125 : long)) continue;
    f.terms = said.slice(0, 12000);
    if (bare && !f.note) f.note = f.terms.slice(0, 3000);
  }

  // UKG's <ukg-button>, ADP's <sdf-button>: buttons of the site's own making
  const custom = [...new Set(Array.from(document.getElementsByTagName('*'), (e) => e.localName).filter((n) => /-button$/.test(n)))];
  // a guided tour or a survey laid over the page: its Next is not the form's
  // never the whole page: Koch's questions stand in a <body class="... body--tax_survey">
  const OVERLAY = '[class^="tour-"], [class*=" tour-"], [class*="introjs" i], [class*="shepherd" i], [class*="joyride" i], ' +
    '[class*="driver-popover" i], [class*="walkthrough" i], [id*="survey" i], [class*="survey" i]';
  const buttons = [];
  for (const b of document.querySelectorAll(['button', '[role="button"]', 'input[type="submit"]', 'input[type="button"]', 'a', ...custom].join(', '))) {
    if (!visible(b)) continue;
    // <kb-button> has its words in a shadow of its own: read afresh each time, "Next" is "Apply" on the last page
    const own = shade && b.shadowRoot ? Array.from(b.shadowRoot.children).filter((e) => e.localName !== 'style').map(text).join(' ') : '';
    const t = clean(own || b.innerText || b.value || b.getAttribute('aria-label') || '');
    if (!t || t.length > 60) continue;
    buttons.push({ id: tagId(b, 'b'), text: t, tag: b.tagName.toLowerCase(), auto: b.getAttribute('data-automation-id') || '',
                   href: b.localName === 'a' ? b.href || '' : '', dom: b.id || '', overlay: !['', 'body', 'html'].includes((b.closest(OVERLAY) || {}).localName || '') });
  }

  const errors = [];
  for (const e of document.querySelectorAll('[role="alert"], [aria-live="assertive"], [class*="error" i], [data-automation-id*="error" i]')) {
    if (!visible(e) || e.matches('input, select, textarea')) continue;
    // a posting pasted from Word keeps its marks for doubtful spelling: "SpellingErrorV2Themed"
    if (e.matches('span[class*="SpellingError"], span[class*="GrammarError"]')) continue;
    const t = text(e);
    // SuccessFactors' cover while it sends: taken for red text, an employer,
    // Cintas and an employer went down as "failed"
    if (/^((loading|please wait|processing|submitting|sending|saving|one moment)\W*)+$/i.test(t)) continue;
    if (t && t.length < 300 && !errors.includes(t)) errors.push(t);
  }

  // A challenge popup is a large visible captcha iframe; the small invisible-mode badge (~60px tall) doesn't count.
  const frames = Array.from(document.querySelectorAll('iframe')).filter(visible).map((f) => {
    const r = f.getBoundingClientRect();
    let host = '';
    // Google shows its pictures from www.google.com: without the word, runner._pictures took them for some other window over the form
    try { const u = new URL(f.src); host = u.hostname + (/^\/recaptcha\//.test(u.pathname) ? '/recaptcha' : ''); } catch (e) { /* about:blank etc. */ }
    return { src: f.src || '', host, w: Math.round(r.width), h: Math.round(r.height) };
  });
  // A visible "I'm not a robot" checkbox (~78px) is one too: Zotec's JazzHR form required it ("Please verify.")
  const checkbox = (f) => f.h >= 70 && /recaptcha\/api2\/anchor|recaptcha\/enterprise\/anchor|hcaptcha\.com\/.*checkbox/.test(f.src)
    && !/size=invisible/.test(f.src);
  const captcha = frames.some((f) => (f.h > 100 && /recaptcha|hcaptcha|challenges\.cloudflare\.com|turnstile|arkoselabs|funcaptcha/.test(f.src))
    || checkbox(f)) || fields.some((f) => /\bcaptcha\b/i.test(f.label)) ||
    /just a moment|verify you are human|security check\b[\s\S]{0,200}\b(support id|client ip|ray id)|additional security check is required|are you a robot|access (is temporarily restricted|denied)|unusual activity from your (device|network)|automated \(bot\) activity/i
      .test(document.title + ' ' + text(document.body).slice(0, 800));

  // An "I'm not a robot" box that belongs to the form: only a person may tick it. 'open' until it is
  // answered; the runner then waits for the person, or stops before Submit.
  let captchaBox = '';
  for (const e of document.querySelectorAll('[name="g-recaptcha-response"], [name="h-captcha-response"], [name="cf-turnstile-response"]')) {
    const form = e.closest('form');
    const invisible = e.closest('.grecaptcha-badge') || e.closest('[data-size="invisible"]') || document.querySelector('.g-recaptcha[data-size="invisible"]');
    if (!form || invisible || Array.from(form.querySelectorAll('input, select, textarea')).filter(visible).length < 3) continue;
    if (/^[gh]-/.test(e.name) && !Array.from(form.querySelectorAll('iframe')).some((f) => visible(f) &&
        f.getBoundingClientRect().height >= 70 && /captcha/.test(f.src))) continue;
    captchaBox = e.value ? 'done' : 'open';
    if (captchaBox === 'open') break;
  }

  // head + tail of the page: confirmations and code prompts often sit below a long job description
  const body = text(document.body);
  const excerpt = body.length > 8000 ? body.slice(0, 4000) + ' … ' + body.slice(-4000) : body;
  return { fields, buttons, errors: errors.slice(0, 15), captcha, captcha_box: captchaBox, url: location.href, title: document.title, text: excerpt, form_step: !!document.querySelector('input[name="currentStepIndex"]'),
           frames: frames.filter((f) => f.h > 40).map((f) => `${f.host} ${f.w}x${f.h}`).slice(0, 6) };
}
