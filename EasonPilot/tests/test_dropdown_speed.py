"""Reading a dropdown must find every option, whatever way the list is drawn, and without fixed waits. Local pages only."""
import time

import pytest
from jobagent.apply import forms
from playwright.sync_api import sync_playwright

PAGE = """<input id="box" data-ja-id="1" role="combobox"><div id="list" style="height:100px;overflow-y:auto;display:none"></div><script>{
const all=[...Array(N)].map((_,i)=>"Option "+i),list=document.getElementById("list"),kind="KIND";let have=kind==="pages"?100:N;
const row=(t,top)=>`<div role="option" style="height:20px;${top===undefined?"":"position:absolute;top:"+top+"px"}">${t}</div>`;
function draw(){if(kind==="view"){const a=Math.floor(list.scrollTop/20);list.innerHTML=`<div style="position:relative;height:${N*20}px">`+all.slice(a,a+7).map((t,i)=>row(t,(a+i)*20)).join("")+"</div>"}
else list.innerHTML=all.slice(0,have).map(t=>row(t)).join("")}
list.onscroll=()=>{if(kind==="view")setTimeout(draw,40);if(kind==="pages"&&have<N&&list.scrollTop+list.clientHeight>=list.scrollHeight-5){setTimeout(()=>{const y=list.scrollTop;have=Math.min(N,have+100);draw();list.scrollTop=y},150)}};
document.getElementById("box").onclick=()=>setTimeout(()=>{list.style.display="block";draw()},DELAY);
document.onkeydown=e=>{if(e.key==="Escape")list.style.display="none"}}</script>"""


@pytest.fixture(scope="module")
def page():
    with sync_playwright() as p:
        browser = p.chromium.launch()
        yield browser.new_page()
        browser.close()


@pytest.mark.parametrize("kind, n, delay, label, found, most", [
    ("all", 3, 0, "Veteran Status", 3, 1.5), ("all", 244, 100, "Country", 244, 3), ("view", 60, 0, "Discipline", 60, 12), ("pages", 250, 0, "Discipline", 250, 5),
    ("pages", 900, 0, "School", 200, 3), ("all", 5, 500, "Slow one", 5, 2)])
def test_every_option_is_found_fast(page, kind, n, delay, label, found, most):
    page.set_content(PAGE.replace("KIND", kind).replace("DELAY", str(delay)).replace("(N)", f"({n})").replace("N*20", f"{n}*20").replace(":N;", f":{n};").replace("<N&&", f"<{n}&&").replace("min(N,", f"min({n},"))
    f = {"id": "1", "kind": "combobox", "label": label, "options": [], "value": ""}
    t = time.time()
    forms.load_dropdown_options(page, [f])
    assert len(f["options"]) == found and f["options"][0] == "Option 0" and time.time() - t < most


@pytest.mark.parametrize("more, found", [(["White", "Asian", "I do not wish to answer"], 4), ([], 1)])
def test_a_list_that_shows_its_head_first_is_waited_for(page, more, found):
    """Workday drew "Select One" and the races nearly a second later: the question was read with no answer to pick."""
    page.set_content("""<button id=box data-ja-id=1 role=combobox aria-expanded=false>Select One</button><div id=list role=listbox hidden><div role=option>Select One</div></div>
      <script>box.onclick = () => { list.hidden = false; box.setAttribute('aria-expanded', 'true');
        setTimeout(() => { for (const t of MORE) list.insertAdjacentHTML('beforeend', `<div role=option>${t}</div>`); }, 900); };</script>""".replace("MORE", str(more)))
    f = {"id": "1", "kind": "combobox", "label": "Race", "options": [], "value": ""}
    forms.load_dropdown_options(page, [f])
    assert len(f["options"]) == found
