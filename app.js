(() => {
'use strict';
const $=s=>document.querySelector(s), $$=s=>Array.from(document.querySelectorAll(s));
const root=document.documentElement, body=document.body;
const content={
  "zh": {
    "title": "EasonPilot · AI 求职助手",
    "description": "EasonPilot 是开源的 AI 求职助手。筛岗位、选简历、填表、检查，最后由您决定是否投递。",
    "skip": "跳到正文",
    "overview": "概览",
    "results": "实测数据",
    "team": "AI 团队",
    "why": "为什么做",
    "begin": "开始使用",
    "lang": "切换到英文",
    "target": "EN",
    "menu": "页面导航",
    "videoLanguage": "视频语言",
    "headlineA": "我雇了一群 AI，",
    "headlineB": "替我找工作。",
    "subtitleA": "筛岗位、选简历、填申请。",
    "subtitleB": "把时间还给找工作的人。",
    "start": "开始使用",
    "watch": "观看演示",
    "planeAlt": "EasonPilot 的 AI 驾驶橙色小飞机，带着简历飞过云端的城市。",
    "more": "查看六天实测数据",
    "pause": "暂停动画",
    "resume": "继续播放动画",
    "resultLabel": "实测数据",
    "resultTitle": "六天，一个人，一台 Mac。",
    "resultLine": "2026 年 12 月 22 日至 27 日，我用 EasonPilot 找美国实习。这是它的工作记录。",
    "approx": "约",
    "unit": "万",
    "scanned": "扫过的公开岗位",
    "saved": "进入岗位总表",
    "sent": "成功投出的申请",
    "held": "提交前拦下的申请",
    "method": "查看完整数据和统计方法",
    "data": [
      [
        "扫过的全球公开岗位",
        "约 269 万"
      ],
      [
        "其中的美国实习岗位",
        "约 2.8 万"
      ],
      [
        "放进岗位总表",
        "6,151"
      ],
      [
        "逐条核对硬性条件",
        "约 5,500"
      ],
      [
        "排除的岗位",
        "2,397"
      ],
      [
        "因硬性条件不符被排除且能找到原文依据",
        "2,214 / 2,214"
      ],
      [
        "留给我判断的岗位",
        "约 370"
      ],
      [
        "成功投出的申请",
        "990"
      ],
      [
        "提交前拦下的申请",
        "174"
      ],
      [
        "其中，修改后投出",
        "58"
      ],
      [
        "其中，截至 27 日仍未投出",
        "116"
      ],
      [
        "单份申请用时中位数",
        "94 秒"
      ],
      [
        "提交后看到确认页",
        "97%"
      ]
    ],
    "estimate": "约 5,500 个岗位和约 370 个待判断的岗位，是根据 27 日下午及 28 日上午的记录推算的。修改后成功投出的 58 份已计入 990 份。",
    "accuracy": "用时和确认页比例为初步统计，重试和计时范围尚未完整记录。看到确认页不代表收到确认邮件。",
    "teamTitle": "我只和 CEO 对话。",
    "teamLine": "我定目标，CEO 负责分工。\n点选成员，看看它们怎么配合。",
    "whyLabel": "为什么做 EasonPilot",
    "whyA": "公司有 AI，",
    "whyB": "求职者也该有。",
    "whyText": "花两个小时填一张表，证明不了我更适合这份工作。我想把这两个小时留给面试。",
    "letter": "读一读我的故事",
    "letterTitle": "把时间还给找工作的人。",
    "startTitle": "轮到您了。",
    "startLine": "打开 Claude Code 或 Codex，把下面这段话和简历交给它。",
    "promptTitle": "安装提示词",
    "copy": "复制提示词",
    "copied": "已复制",
    "selected": "已选中，请复制",
    "next": "第一次只试填一个岗位，提交前停下来，和您逐项核对。",
    "readme": "查看安装说明",
    "faq": "常见问题",
    "prepQ": "适合哪些人？需要准备什么？",
    "costQ": "要花多少钱？",
    "privacyQ": "哪些资料会离开我的电脑？",
    "consentQ": "它会自动提交申请吗？",
    "replicate": "上面展示的是我自己的团队。开源版主要提供填表引擎，完整的个人岗位看板需要另行配置。",
    "license": "MIT 许可",
    "contactTitle": "很高兴认识您。",
    "contactIntro": "我是 Eason，EasonPilot 的开发者。",
    "contactInvite": "有建议，或者想聊聊 AI 和求职？欢迎联系我。",
    "wish": "愿下一封飞来的邮件，就是面试邀请。",
    "close": "关闭",
    "demoTitle": "48 秒运行实录",
    "prompt": "帮我安装并设置这个项目：\nhttps://github.com/EASONHUANG822/ai-job-application-agent\n\n先读根目录的 AGENTS.md，照着做。\n\n我的简历在：（写上文件位置，或者直接把文件拖进来）\n\n每一步用大白话告诉我在做什么，缺什么就问我。\n\n先只试填。没有我同意，不要提交任何申请。",
    "cost": "EasonPilot 免费开源。我用 Claude Code 的订阅额度。使用 Codex 等助手时，还要另配按量计费的 API。以我用的 Opus 5.6 填表、Fable 5.2 检查为例，按最初估算的四分之一计算，每投成一份申请约 0.1025 美元，100 份约 10.25 美元，不含订阅费。实际用量会随表格长短和重试次数变化。",
    "privacy": "投递记录保存在您的电脑上。您选择的 AI 服务商可能收到岗位、表格问题、个人资料和简历文字。授权连接邮箱后，还可能收到相关求职邮件。即使只试填，招聘网站也可能收到附件或保存草稿。",
    "prerequisite": "适合在美国找实习的人。准备好简历，打开能在电脑上运行命令的 AI 助手，例如 Claude Code 或 Codex。我用的是 Mac。Linux 和 Windows（需 WSL）尚未完整测试。",
    "permission": "签证、身份、工作许可和法律声明由您本人确认。遇到人机验证，助手会停下来交给您处理。连接邮箱前也会先征得您的同意。",
    "point": "简历改了很多遍，上传以后，同样的经历还得再填一遍。花两个小时填一张表，证明不了我更适合这份工作。我宁愿把这两个小时留给面试。",
    "consent": "第一次先选一个岗位试填，停在提交前逐项核对。正式投递需要您的明确授权。请留意，运行 daily 命令会真的提交申请。",
    "dataNote": "2026 年 12 月 22 日至 27 日，我在一台 Mac 上的个人记录。27 日，程序按标题、地点和方向扫过约 269 万个全球公开岗位。六天里，AI 逐条核对了约 5,500 个岗位的硬性条件。",
    "letterBody": [
      "找工作不该是一件这么花时间的事。",
      "简历我改了很多遍，到了网申页面，同样的经历还得再填一遍。交出去以后，可能很快就被程序筛掉，也没有人告诉我为什么。",
      "我不反对公司用 AI。我不能接受的是，用 AI 省时间的是他们，搭进去时间的是我们。",
      "我认为求职者该做好两件事，把自己真实、完整地展示出来，再让更多公司看到。",
      "更多公司看到我，我就多一些机会。公司看到更多人，也更可能找到真正合适的那一个。",
      "有人会说，大家都用 AI 投简历，公司哪里看得过来？",
      "那就该让匹配变得更准。花两个小时填一张表，证明不了一个人更适合这份工作。",
      "AI 时代最大的好处，是技术平权。以前只有大公司才有的能力，现在普通人也能用上。",
      "所以我做了 EasonPilot，让它替我读岗位、选简历、填表、检查。",
      "它不能替我编造经历。如果它因硬性条件不符排除一个岗位，就得指出招聘原文里哪一句写了这项要求。",
      "我希望有一天，公司的系统拒绝一个人时，也能说清楚理由。",
      "我相信网申表格不该留在 AI 时代。以后，求职者的 agent 会直接和公司的 agent 对话，说清楚彼此合不合适。",
      "现在还做不到。",
      "在那之前，先把时间还给找工作的人。"
    ]
  },
  "en": {
    "title": "EasonPilot · AI job application assistant",
    "description": "An open-source AI assistant for job seekers. Screen roles, match résumés and check applications before you submit.",
    "skip": "Skip to content",
    "overview": "Overview",
    "results": "Results",
    "team": "AI team",
    "why": "Why I built it",
    "begin": "Get started",
    "lang": "Switch to Chinese",
    "target": "中文",
    "menu": "Page navigation",
    "videoLanguage": "Video language",
    "headlineA": "I hired an AI team ",
    "headlineB": "to find me a job.",
    "subtitleA": "They screen jobs, pick a résumé and fill out forms. ",
    "subtitleB": "I get time back for interviews.",
    "start": "Get started",
    "watch": "Watch demo",
    "planeAlt": "EasonPilot’s orange plane carries a résumé above the clouds and city skyline.",
    "more": "Explore the six-day results",
    "pause": "Pause animation",
    "resume": "Resume animation",
    "resultLabel": "Results",
    "resultTitle": "One person. One Mac. Six days.",
    "resultLine": "I used EasonPilot to look for a U.S. internship from December 22 to 27, 2026. Here’s what it did.",
    "approx": "≈",
    "unit": "M",
    "scanned": "Public listings scanned",
    "saved": "Jobs added to my board",
    "sent": "Applications submitted",
    "held": "Paused before submission",
    "method": "See all results and how I counted",
    "data": [
      [
        "Public listings scanned worldwide",
        "≈ 2.69 million"
      ],
      [
        "U.S. internships among them",
        "≈ 28,000"
      ],
      [
        "Jobs added to my board",
        "6,151"
      ],
      [
        "Checked for hard requirements",
        "≈ 5,500"
      ],
      [
        "Jobs ruled out",
        "2,397"
      ],
      [
        "Exclusions for unmet requirements with evidence in the posting",
        "2,214 / 2,214"
      ],
      [
        "Left for me to review",
        "≈ 370"
      ],
      [
        "Applications submitted",
        "990"
      ],
      [
        "Paused at final review",
        "174"
      ],
      [
        "Submitted after a fix",
        "58"
      ],
      [
        "Still unsent on December 27",
        "116"
      ],
      [
        "Median time per application",
        "94 seconds"
      ],
      [
        "Confirmation page seen",
        "97%"
      ]
    ],
    "estimate": "The 5,500 individual checks and 370 uncertain cases are estimates based on records from the afternoon of December 27 and the morning of December 28. The 990 submissions include 58 sent after fixes.",
    "accuracy": "Timing and confirmation figures are preliminary. Retry counts and timing boundaries aren’t fully documented. A confirmation page and an email receipt are counted separately.",
    "teamTitle": "I only talk to the CEO.",
    "teamLine": "I set the goals and rules. The CEO coordinates the team. Select a member to see what they do.",
    "whyLabel": "Why I built EasonPilot",
    "whyA": "Companies have AI.",
    "whyB": "Job seekers should too.",
    "whyText": "Spending two hours filling out a form doesn’t make me a better candidate. I’d rather spend those hours preparing for the interview.",
    "letter": "Read my story",
    "letterTitle": "Give job seekers their time back.",
    "startTitle": "Your turn.",
    "startLine": "Open Claude Code or Codex. Give it your résumé and the prompt below.",
    "promptTitle": "Setup prompt",
    "copy": "Copy prompt",
    "copied": "Copied",
    "selected": "Selected. Copy now.",
    "next": "Start with one trial run. Review each answer before you submit.",
    "readme": "Setup guide",
    "faq": "Before you start",
    "prepQ": "Who is it for and what do I need?",
    "costQ": "How much does it cost?",
    "privacyQ": "What data leaves my computer?",
    "consentQ": "Will it submit applications automatically?",
    "replicate": "This is the team I use personally. The open-source setup centers on the form engine. My full job board requires separate configuration.",
    "license": "MIT License",
    "contactTitle": "Nice to meet you.",
    "contactIntro": "I’m Eason, the developer behind EasonPilot.",
    "contactInvite": "Have feedback or want to talk about AI and job hunting? I’d love to hear from you.",
    "wish": "May your next interview invite land soon.",
    "close": "Close",
    "demoTitle": "48-second demo",
    "prompt": "Install and set up this project for me:\nhttps://github.com/EASONHUANG822/ai-job-application-agent\nRead AGENTS.md in the main folder first and follow it.\nMy resume is at: (the file's location, or drag the file in)\nTell me in plain words what you are doing, and ask me when you need something.\nTrial runs only. Don't submit any application without my OK.",
    "cost": "EasonPilot is free and open source. I use my Claude Code allowance. Codex and other assistants also need a metered API key. For Opus 5.6 on forms and Fable 5.2 on final checks, a budget of one quarter of my original API estimate comes to $0.1025 per submission, or $10.25 per 100. This excludes subscriptions. Usage varies with form length and retries.",
    "privacy": "Your application history stays on your computer. Your AI provider may receive job postings, form questions, personal details, résumé text and, if you connect your inbox, relevant emails. Even a trial run can upload a file or save a draft on a hiring site.",
    "prerequisite": "Looking for a U.S. internship? Bring your résumé and an AI assistant that can run commands on your computer, like Claude Code or Codex. I use a Mac. Linux and Windows with WSL haven’t been fully tested.",
    "permission": "You confirm answers about identity, visas, work authorization and legal terms. The assistant leaves CAPTCHAs to you and asks before connecting to your inbox.",
    "point": "I rewrote my résumé, uploaded it and had to type it all over again. Two hours filling out a form won’t prove I’m a better fit. I’d rather spend those hours preparing for the interview.",
    "consent": "Start with one trial application and review each answer before submitting. A live submission needs your explicit approval. The daily command sends real applications.",
    "dataNote": "My own search on one Mac, December 22–27, 2026. On December 27, the program scanned about 2.69 million public listings worldwide by title, location and field. Over six days, AI checked the hard requirements of roughly 5,500 postings individually.",
    "letterBody": [
      "Looking for a job shouldn't take this much time.",
      "I rewrote my résumé again and again. Then every application page asked me to type the same history once more. After I sent it, a program could screen it out within moments, and nobody would tell me why. AI saves the company's time. We are the ones who spend ours.",
      "I think a job seeker should do two things well: show who they are, truthfully and in full, and be seen by more companies. The repeated form filling should go to AI.",
      "A good market needs real competition, and real competition needs open information. When more companies see me, I have more chances. When a company sees more people, it is more likely to find the right one. Time spent retyping forms helps neither side.",
      "Some will say that more applications only make hiring harder. Then matching should get better. Wasting applicants' time is no way to keep the numbers down.",
      "The best thing about the AI era is that it evens out who gets to use technology. What only large companies could do, ordinary people can now do too. So I built EasonPilot to read postings, choose résumés, fill in forms and check them for me.",
      "I believe the web application form has no place in the AI era. One day a job seeker's agent will talk directly with a company's agent and work out whether the two are a fit.",
      "We aren't there yet. Until then, let's give people looking for work their time back."
    ]
  }
};
const motion=matchMedia('(prefers-reduced-motion: reduce)');
let lang='zh', lastOpener=null, copyTimer, countFrame=0, counted=false;
const trans=k=>content[lang][k];
const allSections=$$('main>section'), tabLinks=$$('#sections a');
const videoList=$$('#film video');
function stopFilm(){videoList.forEach(v=>v.pause())}
function playFilm(code,restart=false) {
 const next=$('#'+code+'-film'),last=videoList.find(v=>!v.hidden);
 const time=restart||!last?0:last.currentTime;
 const shouldPlay=restart||!last||!last.paused;
 if(!restart&&last===next)return;
 stopFilm();
 videoList.forEach(v=>{v.hidden=(v!==next)});
 $$('[data-track]').forEach(el=>el.setAttribute('aria-pressed',String(el.dataset.track===code)));
 if(!restart && last){next.volume=last.volume;next.muted=last.muted}
 if(next.readyState>=1)next.currentTime=time;
 else{
   next.addEventListener('loadedmetadata',()=>{if(!next.hidden)next.currentTime=Math.min(time,next.duration-.1)}, {once:true});
   next.load()
 }
 if(shouldPlay)next.play().catch(()=>{});
}
function show(el){
 lastOpener=el;
 closeMenu();
 const d=$('#'+el.dataset.open);
 d.showModal();
 d.scrollTop=0;
 const article=d.querySelector('article');
 if(article)article.scrollTop=0;
 if(d.id==='film')playFilm(lang,true)
}
$$('[data-open]').forEach(el=>el.addEventListener('click',()=>show(el)));
$$('[data-track]').forEach(el=>el.addEventListener('click',()=>playFilm(el.dataset.track)));
$$('dialog').forEach(d=>{
 d.querySelector('.close').addEventListener('click',()=>d.close());
 d.addEventListener('click',e=>{
   if(e.target!==d)return;
   const r=d.getBoundingClientRect();
   if(e.clientX<r.left||e.clientX>r.right||e.clientY<r.top||e.clientY>r.bottom)d.close()
 });
 d.addEventListener('close',()=>{stopFilm();if(lastOpener)lastOpener.focus({preventScroll:true})})
});
function closeMenu(){body.classList.remove('menu-open');$('.burger').setAttribute('aria-expanded','false')}
$('.burger').addEventListener('click',()=>{
 const open=body.classList.toggle('menu-open');
 $('.burger').setAttribute('aria-expanded',String(open));
 if(open)tabLinks[0].focus({preventScroll:true});
});
document.addEventListener('focusin',e=>{
 if(body.classList.contains('menu-open')&&!e.target.closest('.bar'))closeMenu()
});
document.addEventListener('keydown',e=>{if(e.key==='Escape' && body.classList.contains('menu-open')){closeMenu();$('.burger').focus()}});
document.addEventListener('click',e=>{if(!e.target.closest('.bar')||e.target.closest('.bar a'))closeMenu()});
const targets=()=>[lang==='en'?2.69:269,6151,990,174];
function metrics(frac){
 $$('.figures b').forEach((el,i)=>{
    const decimal=lang==='en'&&i===0;
    const n=targets()[i]*frac;
    el.textContent=decimal?n.toFixed(2):Math.round(n).toLocaleString('en-US')
 })
}
function count(){
 if(counted)return;
 counted=true;
 if(motion.matches||body.classList.contains('paused')){metrics(1);return}
 const start=performance.now();
 const run=now=>{
   const x=Math.max(0,Math.min((now-start)/1050,1));
   metrics(1-(1-x)**3);
   if(x<1)countFrame=requestAnimationFrame(run)
 };
 countFrame=requestAnimationFrame(run);
}
function toggleMotion(){
 const paused=body.classList.contains('paused');
 $('.motion use').setAttribute('href',paused?'#i-play':'#i-pause');
 $('.motion').setAttribute('aria-label',trans(paused?'resume':'pause'));
 $('.motion').setAttribute('aria-pressed',String(paused));
 const gif=paused?$('.signoff source').srcset:footerGIF;
 if($('.signoff img').getAttribute('src')!==gif)$('.signoff img').src=gif;
 if(paused){cancelAnimationFrame(countFrame);metrics(1)}
}
const footerGIF=$('.signoff img').getAttribute('src');
$('.motion').addEventListener('click',()=>{body.classList.toggle('paused');toggleMotion()});
const cbtn=$('.copy');
function copyState(k='copy'){
 cbtn.classList.toggle('ok',k==='copied');cbtn.querySelector('use').setAttribute('href',k==='copied'?'#i-ok':'#i-copy');
 cbtn.querySelector('span').textContent=trans(k)
}
cbtn.addEventListener('click',async()=>{
 clearTimeout(copyTimer);
 let ok=false;
 const code=trans('prompt');
 const from=lang;
 try{await navigator.clipboard.writeText(code);ok=true}catch{
  if(lang!==from)return;
  const block=$('.install pre');const range=document.createRange();
  block.focus({preventScroll:true});range.selectNodeContents(block);
  const selection=getSelection();selection.removeAllRanges();selection.addRange(range);
  try{ok=document.execCommand('copy')}catch{}
  if(ok){selection.removeAllRanges();cbtn.focus({preventScroll:true})}
 }
 if(lang!==from)return;
 copyState(ok?'copied':'selected');
 copyTimer=setTimeout(()=>copyState(),2600)
});
function setLang(next){
 lang=next==='en'?'en':'zh';
 root.lang=lang==='zh'?'zh-CN':'en';
 const alternate=document.querySelector('link[hreflang="'+root.lang+'"]');
 if(alternate)document.querySelector('link[rel=canonical]').href=alternate.href;
 document.title=trans('title');
 $('meta[name="description"]').content=trans('description');
 $$('[data-t]').forEach(el=>{el.textContent=trans(el.dataset.t)});
 $$('[data-alt]').forEach(el=>{el.alt=trans(el.dataset.alt)});
 $$('[data-aria]').forEach(el=>el.setAttribute('aria-label',trans(el.dataset.aria)));
 const rows=trans('data');
 $('#metric-list').replaceChildren(...rows.map(([title,value])=>{
   const row=document.createElement('div'),dt=document.createElement('dt'),dd=document.createElement('dd');
   dt.textContent=title;dd.textContent=value;row.append(dt,dd);return row
 }));
 $('#prose').replaceChildren(...trans('letterBody').map(line=>{
   const p=document.createElement('p');p.textContent=line;return p
 }));
 $('.after-install a').href='https://github.com/EASONHUANG822/ai-job-application-agent'+(lang==='en'?'/blob/main/README.en.md#get-started':'#怎么开始');
 clearTimeout(copyTimer);copyState();metrics(1);toggleMotion();
 document.dispatchEvent(new CustomEvent('pilotlang',{detail:lang}));
 update()
}
$$('.language').forEach(btn=>btn.addEventListener('click',()=>{
 const current=allSections.filter(el=>el.getBoundingClientRect().top<innerHeight*.35).pop();
 const wasBottom=scrollY+innerHeight>=body.scrollHeight-20;
 const offset=current?.getBoundingClientRect().top;
 setLang(lang==='zh'?'en':'zh');
 if(location.protocol==='https:'||location.protocol==='http:'){
   const url=new URL(lang==='en'?'en.html':'./',location.href);
   const params=new URLSearchParams(location.search);
   params.delete('lang');
   url.search=params.toString();
   url.hash=location.hash;
   history.replaceState(history.state,'',url);
 }
 closeMenu();
 if(wasBottom)window.scrollTo({top:document.documentElement.scrollHeight,behavior:'instant'});
 else if(current&&current.id!=='overview')window.scrollBy({top:current.getBoundingClientRect().top-offset,behavior:'instant'});
}));
let queued=false;
function update(){
 queued=false;
 body.classList.toggle('scrolled',scrollY>10);
 let active=0;
 allSections.forEach((s,i)=>{if(s.getBoundingClientRect().top<=innerHeight*.36)active=i});
 tabLinks.forEach((link,i)=>{if(i===active)link.setAttribute('aria-current','location');else link.removeAttribute('aria-current')});
 if(!motion.matches&&!body.classList.contains('paused') && scrollY<innerHeight*1.6){
    const shift=Math.max(scrollY,0);
    $('.hero').style.setProperty('--fly',(shift*.115)+'px');
    $('.hero').style.setProperty('--drift',(-shift*.064)+'px')
 }
}
function queue(){if(!queued){queued=true;requestAnimationFrame(update)}}
window.addEventListener('scroll',queue,{passive:true});
window.addEventListener('resize',()=>{queue();if(innerWidth>860)closeMenu()});
if('IntersectionObserver' in window){
 body.classList.add('animated');
 const watcher=new IntersectionObserver(entries=>{
   for(const e of entries)if(e.isIntersecting){
      e.target.classList.add('shown');
      if(e.target.classList.contains('figures'))count();
      watcher.unobserve(e.target)
   }
 },{threshold:.055,rootMargin:'0px 0px 4% 0px'});
 $$('.reveal').forEach(s=>watcher.observe(s))
}
function addressLanguage(){
 const requested=new URLSearchParams(location.search).get('lang');
 if(['zh','en'].includes(requested))return requested;
 return location.pathname.endsWith('/en.html')?'en':'zh';
}
window.addEventListener('popstate',()=>{
 closeMenu();
 const next=addressLanguage();
 if(next!==lang)setLang(next);
 queue();
});
setLang(addressLanguage());
})();
