(() => {
  'use strict';
  const el = document.querySelector('.crew-ui');
  if (!el || el.dataset.cuReady) return;
  el.dataset.cuReady = 'true';
  const $ = s => el.querySelector(s);
  const tree = $('.cu-tree');
  const nodes = [...el.querySelectorAll('[data-cu]')];
  const motion = matchMedia('(prefers-reduced-motion: reduce)');
  const copy = {
    zh: {
      label:'选择团队成员，查看分工',ask:'帮我找实习，先别投。',reply:'我来分工，提交前问您。',prev:'上一个角色',next:'下一个角色',
      roles:[
        ['我','哪些事由我拍板？','我定求职方向，也决定什么时候投递。碰到签证、身份或有法律效力的声明，资料里没有答案，就停下来问我。'],
        ['CEO','一个人对接整个团队。','CEO 分派任务、汇总结果。卡住时，导师和研究员帮忙找解法，书记员记录耗时。督办已暂停。'],
        ['情报','读懂岗位，再选简历。','比如，岗位叫数据分析实习生，职责却是搭建 SQL 数据管道。读完要求，情报组会推荐我的数据工程版简历。'],
        ['注册','处理不同网站的登录。','招聘网站需要账号时，注册组先看现有账号能否登录，再处理新账号注册。'],
        ['填表','同一段经历，不用反复填。','把简历和已确认的答案填到对应位置。遇到下拉菜单，先读完选项，再匹配我的学校、学历和专业。'],
        ['提速','让独立任务同时进行。','一份申请还在等网页加载，其他任务可以继续。遇到网站限流，访问同一网站的任务会一起暂停。'],
        ['质检','附件传错了？先拦下。','比如，我选了数据工程版简历，上传的却是数据科学版。质检会先暂停提交，等换好附件再复核。'],
        ['投递','最后一步，等我授权。','试填时，投递组会停在提交按钮前。获准正式投递后，它会记录点击时间，并检查页面有没有显示提交成功。'],
        ['秘书','哪家公司有回音了？','经我同意连接邮箱后，秘书会把确认邮件、面试邀请和拒信分别归类，再和投递记录核对。']
      ]
    },
    en: {
      label:'Select a team member to explore their role',ask:'Find internships. Don’t apply yet.',reply:'I’ll ask before I submit.',prev:'Previous role',next:'Next role',
      roles:[
        ['Me','I make the final call.','I set my goals and decide when to apply. If a form asks for visa, identity or legal information I haven’t provided, the team stops and asks me.'],
        ['CEO','One point of contact.','The CEO assigns tasks and reports back. The Mentor and Researcher help resolve issues. The Timekeeper tracks delays. The Monitor is paused.'],
        ['Sourcing','Look beyond the job title.','A data analyst internship might involve building SQL pipelines. After reading the duties, this team would pick my data engineering résumé.'],
        ['Accounts','Handle sign-ins across sites.','When a job portal asks for an account, this team checks whether I can sign in with an existing one and handles registration if needed.'],
        ['Forms','Enter the same details once.','The team reuses answers I’ve approved. For a dropdown, it reads the options first, then matches them to my school, degree and major.'],
        ['Speed','Keep things moving.','While one page loads, other tasks can continue. If a site asks us to slow down, all tasks on that site pause together.'],
        ['QA','A second look at the attachment.','If I picked my data engineering résumé but the form has my data science version, QA pauses the application and checks the replacement.'],
        ['Submit','Wait for my go-ahead.','A trial run stops at the submit button. Once authorized, the team records when it clicks and checks for a confirmation page.'],
        ['Inbox','Keep track of replies.','If I connect my inbox, this team sorts confirmations, interview invitations and rejections, then matches them with my application history.']
      ]
    }
  };
  let current=6, lang='zh', pen=null, raf=0;
  function geometry() {
    const bounds=tree.getBoundingClientRect();
    if(!bounds.width) return;
    // Ratio-corrected coordinates also work if an outer section scales into view.
    const sx=tree.clientWidth/bounds.width, sy=tree.clientHeight/bounds.height;
    const locations=nodes.map(node=>{
      const b=node.getBoundingClientRect();
      return {x:Math.round((b.left+b.width/2-bounds.left)*sx),y:Math.round((b.top-bounds.top)*sy)-6,bottom:Math.round((b.bottom-bounds.top)*sy)+5};
    });
    const [me,ceo,...team]=locations;
    const compact=team[4].y>team[0].y+4;
    const top=compact?team.slice(0,4):team;
    const lower=compact?team.slice(4):[];
    const x=ceo.x, first=Math.round((ceo.bottom+top[0].y)/2);
    const second=compact?Math.round((top[0].bottom+lower[0].y)/2):0;
    function turn(team,y) {
      const dir=Math.sign(team.x-x);
      if(!dir) return 'V'+team.y;
      const r=Math.min(12,Math.floor((team.y-y)/2),Math.abs(team.x-x)/2);
      return 'H'+(team.x-dir*r)+'Q'+team.x+' '+y+' '+team.x+' '+(y+r)+'V'+team.y;
    }
    function fan(row,y) {
      if(!row.length) return '';
      return 'M'+x+' '+y+turn(row[0],y)+'M'+x+' '+y+turn(row[row.length-1],y)+
        row.slice(1,-1).map(node=>'M'+node.x+' '+y+'V'+node.y).join('');
    }
    const joint='M'+x+' '+me.bottom+'V'+ceo.y;
    const trunk='M'+x+' '+ceo.bottom;
    $('.cu-trunk').setAttribute('d',trunk+'V'+(compact?second:first)+fan(top,first)+fan(lower,second));
    $('.cu-join').setAttribute('d',joint);
    $('.cu-lines').setAttribute('viewBox','0 0 '+tree.clientWidth+' '+tree.clientHeight);
    pen=()=>{
      const node=locations[current];
      const level=(compact&&current>=6)?second:first;
      const path=current<2?joint:trunk+'V'+level+turn(node,level);
      $('.cu-branch').setAttribute('d',path);
      $('.cu-trace').setAttribute('d',path);
      $('.cu-point').setAttribute('cx',current<2?x:node.x);
      $('.cu-point').setAttribute('cy',current<2?ceo.y:node.y);
    };
    pen();
  }
  function schedule(){cancelAnimationFrame(raf);raf=requestAnimationFrame(geometry)}
  function select(i,force=false) {
    if(i===current&&!force) return;
    current=i;
    nodes.forEach((n,j)=>{
      n.setAttribute('aria-pressed',String(i===j));
      n.tabIndex=i===j?0:-1;
    });
    const [name,head,body]=copy[lang].roles[i];
    $('.cu-label').textContent=name;
    $('.cu-headline').textContent=head;
    $('.cu-body').textContent=body;
    if(pen) pen();
    if(!force && !motion.matches && !document.body.classList.contains('paused')) {
      for (const t of el.querySelectorAll('.cu-readout p')) {
        t.getAnimations?.().forEach(a=>a.cancel());
        t.animate?.([{opacity:.45,transform:'translateY(3px)'},{opacity:1,transform:'translateY(0)'}],{duration:220,easing:'ease-out'});
      }
    }
  }
  function locale(value){
    lang=value==='en'?'en':'zh';
    el.lang=lang==='zh'?'zh-CN':'en';
    const c=copy[lang];
    el.setAttribute('aria-label',c.label);
    tree.setAttribute('aria-label',lang==='zh'?'AI 团队':'AI team');
    $('.cu-ask').textContent=c.ask;
    $('.cu-reply').textContent=c.reply;
    $('.cu-prev').setAttribute('aria-label',c.prev);
    $('.cu-next').setAttribute('aria-label',c.next);
    nodes.forEach((node,i)=>{node.querySelector('.cu-name').textContent=c.roles[i][0]});
    select(current,true);schedule();
  }
  function adjacent(delta){return (current+nodes.length+delta)%nodes.length}
  nodes.forEach((n,i)=>{
    n.addEventListener('click',()=>select(i));
    n.addEventListener('keydown',e=>{
      if(e.altKey||e.ctrlKey||e.metaKey||e.shiftKey)return;
      const key=e.key;
      if(!['Home','End','ArrowRight','ArrowLeft','ArrowDown','ArrowUp'].includes(key))return;
      e.preventDefault();
      const idx=key==='Home'?0:key==='End'?nodes.length-1:(i+(key==='ArrowLeft'||key==='ArrowUp'?-1:1)+nodes.length)%nodes.length;
      select(idx); nodes[idx].focus();
    });
  });
  $('.cu-prev').addEventListener('click',()=>select(adjacent(-1)));
  $('.cu-next').addEventListener('click',()=>select(adjacent(1)));
  document.addEventListener('pilotlang',e=>locale(e.detail));
  if('ResizeObserver' in window)new ResizeObserver(schedule).observe(tree);
  else window.addEventListener('resize',schedule,{passive:true});
  if(document.fonts)document.fonts.ready.then(schedule);
  locale(document.documentElement.lang.startsWith('en')?'en':'zh');
})();
