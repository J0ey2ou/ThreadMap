'use strict';
const $ = id => document.getElementById(id);
const paths = {
  list:'M4 6h1m4 0h11M4 12h1m4 0h11M4 18h1m4 0h11',
  folder:'M3 6a2 2 0 0 1 2-2h5l3 3h6a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2Z',
  open:'M15 3h6v6 M21 3 10 14 M10 5H5a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-5',
  down:'m6 9 6 6 6-6',back:'M20 12H4m7-7-7 7 7 7',
  latest:'M12 3v13m-6-6 6 6 6-6M5 21h14',
  search:'M17 17l4 4M18 10.5a7.5 7.5 0 1 1-15 0 7.5 7.5 0 1 1 15 0Z',
  pin:'M6 21V5q3-3 7-1t7 0v11q-3 2-7 0t-7 0',
  gear:'M3 7h5m4 0h9M3 17h10m4 0h4M12 7a2 2 0 1 1-4 0 2 2 0 1 1 4 0Zm5 10a2 2 0 1 1-4 0 2 2 0 1 1 4 0Z',
  edit:'m4 16-1 5 5-1L21 7l-4-4ZM13 7l4 4',
  sync:'M3 10a9 9 0 0 1 15-5l3 3m0-6v6h-6 M21 14a9 9 0 0 1-15 5l-3-3m0 6v-6h6',
  close:'m6 6 12 12M18 6 6 18',
  branch:'M6 5v12m0 0c0-8 12-2 12-10M8.5 19.5a2.5 2.5 0 1 1-5 0 2.5 2.5 0 1 1 5 0Zm12-15a2.5 2.5 0 1 1-5 0 2.5 2.5 0 1 1 5 0Z',
  quote:'M4 7h6v6q0 4-5 5l3-5H4ZM14 7h6v6q0 4-5 5l3-5h-4Z',
  file:'M5 3h10l4 4v14H5ZM14 3v5h5M9 12h6m-6 4h4',
  arrow:'M4 12h16m-7-7 7 7-7 7'
};
function icon(name){
  const svg=document.createElementNS('http://www.w3.org/2000/svg','svg');
  Object.entries({viewBox:'0 0 24 24',fill:'none',stroke:'currentColor','stroke-linecap':'round','stroke-linejoin':'round','stroke-width':'1.8','aria-hidden':'true'}).forEach(([k,v])=>svg.setAttribute(k,v));
  const path=document.createElementNS(svg.namespaceURI,'path');
  path.setAttribute('d',paths[name]);svg.append(path);return svg;
}
document.querySelectorAll('[data-ico]').forEach(x=>x.prepend(icon(x.dataset.ico)));
function tag(name,cls='',s=''){
  const n=document.createElement(name);n.className=cls;n.textContent=s;return n;
}
function btn(label,action,cls='',symbol='',hint=''){
  const b=tag('button',cls,label);
  if(symbol)b.prepend(icon(symbol));
  if(hint){b.title=hint;b.setAttribute('aria-label',hint)}
  b.onclick=action;return b;
}
function info(s){return tag('p','info',s)}
function modal(title,...nodes){
  $('modalTitle').textContent=title;$('body').replaceChildren(...nodes);
  if(!$('modal').open)$('modal').showModal();
}
function closeModal(){$('modal').close()}
$('close').onclick=closeModal;
let toastTimer;
function toast(s){
  clearTimeout(toastTimer);$('toast').textContent=s;$('toast').hidden=false;
  toastTimer=setTimeout(()=>$('toast').hidden=true,3500);
}
function warning(s){$('notice').textContent=s;$('notice').hidden=!s}
const [launchToken,launchView]=location.hash.slice(1).split('/');
const token=launchToken||sessionStorage.getItem('threadmap');
if(launchToken)sessionStorage.removeItem('workspace');
if(token){sessionStorage.setItem('threadmap',token);history.replaceState(null,'',location.pathname)}
let workspace=sessionStorage.getItem('workspace')||null;
function request(url,payload,signal){
  return fetch('/'+url,{method:'POST',signal,headers:{'Content-Type':'application/json','X-ThreadMap':token||''},body:JSON.stringify({workspace,...payload})});
}
async function post(url,payload={}){
  const r=await request(url,payload);
  const body=await r.json();
  if(!r.ok)throw Error(body.error||'无法完成请求');return body;
}
let state={threads:[],turns:[]},filter='all',selected=null,at=null,closed=false,requestNo=0;
let requested=null,scrollBefore=0;
const positions=new Map();
const pendingRoute=new Set();
const processing=()=>pendingRoute.has(workspace+'/'+state.id);
function routingStatus(){
  const r=state.routing,el=$('routing');
  el.disabled=!state.id;
  el.textContent=processing()||r?.busy?'归类中…':r?.error||r?.watchError?'归类待检查':
    r?.project?r.muted?'此对话暂停':'追踪中':r?.paused?'追踪已暂停':r?.enabled?'单聊归类':'开启追踪';
  el.setAttribute('aria-pressed',String(!!r?.enabled));
  el.title=r?.watchError||r?.error||'项目追踪与历史归类';
  const hint=$('routeHint');
  hint.hidden=!(r?.missing||r?.legacy)||!state.id;
  if(!hint.hidden){
    $('routeMessage').textContent=r.busy||processing()?'Codex 正在归类…':
      r.error?'归类未完成，已保留原记录':r.legacy?'旧版归类可按最新框架重整':r.missing+' 轮仅显示本地摘录';
    $('historyButton').disabled=processing()||r.busy;
    $('historyButton').textContent=r.legacy?'重整主线':'整理历史';
  }
}
async function routeAction(op){
  const id=state.id,key=workspace+'/'+id;
  if(!id||pendingRoute.has(key))return;
  pendingRoute.add(key);routingStatus();
  const turn=state.routing?.auto;
  try{
    const project=['resume','pause'].includes(op);
    const targets=op==='history'?state.routing.targets:undefined;
    const revision=op==='rebuild'?state.routing.revision:undefined;
    const r=await post(project?'tracking':'routing',{id,op,turn,targets,revision,confirm:op!=='auto'});
    if(key!==workspace+'/'+state.id)return;
    if(op==='history'||op==='rebuild')toast('已整理 '+r.count+' 轮问答');
    if(op==='enable')toast('这条对话的新回复将自动归类');
    if(op==='disable')toast('已暂停此对话');
    if(project)toast(r.error||(r.enabled?'本项目新回复将自动归类':'已暂停本项目的自动归类'));
    await sync(true);
  }catch(e){
    if(key===workspace+'/'+state.id){toast(e.message);await sync(true)}
  }finally{
    pendingRoute.delete(key);routingStatus();
    if(key===workspace+'/'+state.id&&!state.routing?.project&&state.routing?.auto&&state.routing.auto!==turn)routeAction('auto');
  }
}
function routingDialog(){
  const r=state.routing,list=[],id=state.id,ws=workspace;
  if(!r||!id)return;
  const action=(text,op,primary=false)=>btn(text,()=>{
    closeModal();
    if(ws!==workspace||state.id!==id||(['history','rebuild'].includes(op)&&state.routing!==r)){toast('对话已更新，请重新核对');return}
    routeAction(op);
  },primary?'primary':'sub');
  list.push(info('「'+state.project+'」'+(r.project?'已开启项目追踪。':'未开启项目追踪。')+
    '服务运行时，本目录已有和新建对话的每轮新回复完成后，额外调用 Codex 1 次。不会生成跨对话项目汇总。'));
  list.push(info('自动归类只发送本轮提问、最终回答及同一对话的框架、节点摘要和章节。问答可能包含私人信息。结果保存在本机。'));
  if(r.watchError||r.error)list.push(info(r.watchError||r.error));
  if(processing()||r.busy)list.push(info('正在整理当前对话，完成后会自动显示。'));
  if(!r.project)list.push(action(r.paused?'恢复本项目追踪':'开启本项目追踪','resume',true));
  if(r.project)list.push(action('暂停整个项目的自动归类','pause'));
  if(!r.busy&&!processing()){
    if(r.project||r.enabled)list.push(action(r.enabled?'仅暂停当前对话':'恢复当前对话归类',r.enabled?'disable':'enable'));
    list.push(info('当前对话已归类 '+r.processed+' 轮，'+r.missing+' 轮完整问答未整理。缺少提问、未完成和中断的记录不计入。'));
    if(r.missing)list.push(action('整理前 '+r.targets.length+' 轮未归类问答 · 额外 1 次调用','history',!r.legacy));
    if(r.processed){
      const count=r.processed+r.missing;
      list.push(info('重整主线会把当前对话全部 '+count+' 轮完整问答分批交给 Codex，按最新框架重新归类。保留手工标记，整次成功才替换原图。'));
      list.push(action('重整主线 · 额外 '+Math.ceil(count/4)+' 次调用','rebuild',!!r.legacy));
    }
  }
  modal('项目追踪与历史归类',...list);
}
$('routing').onclick=routingDialog;
$('historyButton').onclick=routingDialog;
function nodeLabel(t){
  if(t.kind==='framework')return '框架调整';
  if(t.kind==='background')return '背景设置';
  if(t.parent)return '追问第 '+numbered(t.parent)+' 轮';
  if(t.kind==='main')return '主线';
  if(t.section)return '分支';
  if(t.status==='running')return '生成中';
  if(t.status==='interrupted')return '已中断';
  if(t.source==='incomplete')return t.messages.some(m=>m.kind==='user')?'缺少回复':'缺少提问';
  if(t.source==='local')return '本地摘录';
  return '归属待确认';
}
let mode=localStorage.getItem('mode')==='list'?'list':'graph';
if(launchView)mode='graph';
let channel=null,reconnect=null;
function disconnect(){
  clearTimeout(reconnect);
  if(channel)channel.abort();
  channel=null;
}
async function listen(){
  disconnect();
  if(closed||!state.id){
    $('health').textContent=closed?'已停止':'等待会话';return;
  }
  const stream=channel=new AbortController();
  try{
    const response=await request('events',{id:state.id,marker:state.marker},stream.signal);
    if(!response.ok){channel=null;$('health').textContent='手动刷新';warning('文件通知不可用，可手动刷新项目。');return}
    const reader=response.body.pipeThrough(new TextDecoderStream()).getReader();
    let rest='';
    for(;;){
      const {value,done}=await reader.read();
      if(done)throw Error('连接断开');
      if(channel!==stream)return;
      const lines=(rest+value).split('\n');rest=lines.pop();
      for(const line of lines){
        if(!line)continue;
        const e=JSON.parse(line).event;
        if(e==='ready'){$('health').textContent='监听中';$('health').className='ok'}
        if(e==='reply')await sync();
        if(e==='unavailable')throw Error('会话已变更');
      }
    }
  }catch(err){
    if(stream.signal.aborted||closed)return;
    channel=null;
    $('health').textContent='重新连接';$('health').className='';
    reconnect=setTimeout(()=>sync(true),4500);
  }
}
const current=()=>state.turns.find(t=>t.id===selected);
const titleOf=id=>state.turns.find(t=>t.id===id)?.title;
const numbered=id=>state.turns.findIndex(t=>t.id===id)+1;
const date=(s)=>new Date(s).toLocaleString('zh-CN',{month:'numeric',day:'numeric',hour:'2-digit',minute:'2-digit',hour12:false});
async function sync(force=false){
  if(closed)return;
  const n=++requestNo;
  try{
    const r=await post('sync',{id:requested,rev:force?null:state.rev});
    if(n!==requestNo||closed)return;
    $('health').textContent='监听中';$('health').className='ok';
    if(!r.unchanged){
      const first=state.id!==r.id||workspace!==r.workspace;
      const prev=current(),prevCount=state.turns.length;
      const rail=$('route'),follow=rail.scrollHeight-rail.clientHeight-rail.scrollTop<60;
      state=r;requested=r.id;workspace=r.workspace;sessionStorage.setItem('workspace',workspace);
      document.dispatchEvent(new Event('reply-ready'));
      if(!$('portfolio').hidden&&!projectDemo&&!updatingProjects.has(workspace)&&!$('modal').open){
        projectScroll=$('projectBody').scrollTop;
        loadProject();
      }
      routingStatus();
      $('projectName').textContent=r.project;
      $('project').title=r.location+' · 选择对话';
      $('native').disabled=!r.id;
      if(first){selected=at=null;$('reader').hidden=true;document.querySelector('main').classList.remove('reading')}
      drawRoute();
      if(first||(!selected&&follow&&state.turns.length>prevCount))rail.scrollTop=rail.scrollHeight;
      if(selected&&!current())back();
      if(current()&&JSON.stringify(prev)!==JSON.stringify(current())){
        if(!window.getSelection()?.toString()&&!$('modal').open)drawReader(true);
        else $('new').hidden=false;
      }else if(selected&&r.turns.length>prevCount)$('new').hidden=false;
      if(first&&mode==='list'&&innerWidth>=780&&r.turns.length)read(r.turns.at(-1).id);
      if(first||!channel||channel.signal.aborted)listen();
      if(r.routing?.auto&&!r.routing.project&&!processing())routeAction('auto');
    }
    warning(state.skipped?'有 '+state.skipped+' 条本地事件未能解析。':'');
  }catch(err){
    if(n!==requestNo||closed)return;
    $('health').textContent='未连接';$('health').className='';
    if(workspace&&!state.id){workspace=null;sessionStorage.removeItem('workspace');return sync(true)}
    warning(err.message==='Failed to fetch'?'连接中断，点击刷新重新连接。若服务已关闭，请重新启动。':err.message);
  }
}
function findText(){return $('search').value.trim().toLowerCase()}
function contextLinks(){
  const nav=$('contextLinks');
  nav.replaceChildren();
  for(const [kind,title] of [['framework','框架沿革'],['background','背景设置']]){
    const items=state.turns.filter(t=>t.kind===kind);
    if(!items.length)continue;
    nav.append(btn(title+' · '+items.length,()=>modal(title,...items.map(t=>{
      const link=btn('',()=>{closeModal();read(t.id)},'contextItem');
      link.append(tag('small','','第 '+numbered(t.id)+' 轮'),tag('b','',t.title),tag('span','',t.summary));
      return link;
    }))));
  }
  nav.hidden=!nav.childElementCount;
}
function drawRoute(){
  const root=$('route'),q=findText(),frag=document.createDocumentFragment();
  const oldTop=root.scrollTop;
  const count=state.turns.length,branches=state.turns.filter(t=>t.kind==='branch').length;
  const mains=state.turns.filter(t=>t.kind==='main').length+(state.outline||[]).length;
  $('total').textContent=mains+' 主线 · '+branches+' 分支 · '+count+' 轮';
  contextLinks();
  const active=state.threads.find(x=>x.id===state.id);
  const origin=active?.fromId||state.parent;
  if(origin&&state.threads.some(x=>x.id===origin)){
    frag.append(btn('返回来源对话',()=>switchTo(origin,active?.through),'sub','back'));
  }
  const rows=state.turns.filter(t=>(filter!=='pin'||t.pinned)&&(filter!=='main'||t.kind==='main')
    &&(!q||[t.title,t.summary,t.section||'',...t.files,...t.messages.map(m=>m.body)].some(s=>s.toLowerCase().includes(q))));
  document.querySelectorAll('[data-filter]').forEach(b=>b.setAttribute('aria-pressed',String(filter===b.dataset.filter)));
  $('graphMode').setAttribute('aria-pressed',String(mode==='graph'));
  $('listMode').setAttribute('aria-pressed',String(mode==='list'));
  document.querySelector('main').classList.toggle('mapping',mode==='graph');
  $('route').hidden=mode==='graph';$('map').hidden=mode!=='graph';
  if(mode==='graph'){
    drawGraph(rows,origin);
    return;
  }
  if(filter==='main'){
    for(const part of visibleOutline(rows)){
      const link=btn('',()=>read(part.source),'contextItem');
      link.append(tag('small','','主线 · 来源第 '+numbered(part.source)+' 轮'),tag('b','',part.title),tag('span','',part.summary));
      frag.append(link);
    }
  }
  if(!rows.length&&!frag.childElementCount)frag.append(tag('p','empty',count?'没有匹配的节点':'当前项目还没有可读的本地对话。打开 Codex 在此目录提问后会自动更新。'));
  for(const t of rows){
    const n=numbered(t.id),live=t.status==='running';
    const entry=tag('article','entry'+(t.parent?' side':'')+(live?' live':'')+(t.id===selected?' selected':''));
    const box=tag('div','box');
    const summary=btn('',()=>read(t.id),'summary');
    const status=tag('div','status'+(live?' running':''));
    status.append(tag('span','type',nodeLabel(t)));
    if(t.section)summary.append(tag('small','sectionPath',t.section));
    status.append(tag('span','',live?'处理中':t.status==='completed'?'已完成':'已中断'),tag('time','',date(t.when)));
    if(t.pinned)status.append(icon('pin'));
    summary.append(status,tag('h3','',t.title));
    const sections=sectionsOf(t);
    if(t.summary)summary.append(tag('p','',t.summary));
    if(t.files.length){
      const files=tag('div','files',t.files.length+' 个文件有变更');files.prepend(icon('file'));summary.append(files);
    }
    const bar=tag('div','jump');
    const pin=btn('',()=>mark(t,!t.pinned),'icon','pin',t.pinned?'取消标记':'标记这轮对话');
    pin.setAttribute('aria-pressed',String(t.pinned));
    bar.append(btn('查看原文',()=>read(t.id),'','arrow'),btn('',()=>edit(t),'icon','edit','重命名或调整归属'),pin);
    box.append(summary);
    if(sections.length>=2){
      const list=tag('div','sections');
      sections.forEach((section,index)=>{
        const a=btn(section.text,()=>read(t.id,section.pos),'section');
        a.prepend(tag('span','',String(index+1).padStart(2,'0')));
        if(index>=4)a.hidden=true;
        list.append(a);
      });
      if(sections.length>4){
        const show=btn('其余 '+(sections.length-4)+' 段',()=>{
          const expanded=show.getAttribute('aria-expanded')==='true';
          show.setAttribute('aria-expanded',String(!expanded));
          [...list.querySelectorAll('.section')].slice(4).forEach(x=>x.hidden=expanded);
          show.lastChild.textContent=expanded?'其余 '+(sections.length-4)+' 段':'收起';
        },'more','down');
        show.setAttribute('aria-expanded','false');list.append(show);
      }
      box.append(list);
    }
    box.append(bar);
    for(const c of state.threads.filter(x=>x.fromId===state.id&&x.through===t.id)){
      box.append(btn(c.title,()=>switchTo(c.id),'hint','branch'));
    }
    entry.append(tag('span','node',String(n)),box);frag.append(entry);
  }
  root.replaceChildren(frag);root.scrollTop=oldTop;
}
function blocks(s){
  const rows=s.replace(/[^]*|:*(?:codex-file-citation|file-citation)\s*\{[^}\r\n]*(?:\}|$)/gim,'').split(/\r?\n/);
  let code=false,buf=[],out=[];
  const flush=()=>{if(buf.length)out.push({s:buf.join('\n'),code});buf=[]};
  for(const line of rows){
    if(line.trim().startsWith(String.fromCharCode(96).repeat(3))){
      flush();code=!code;continue;
    }
    if(code){buf.push(line);continue}
    if(!line.trim()){flush();continue}
    if(/^\s*\|[-: |]+\|\s*$/.test(line))continue;
    if(/^\s*(?:#{1,6} |[-*+] |\d+[.)] |\|)/.test(line))flush();
    buf.push(line);
    if(/^#{1,6} /.test(line))flush();
  }
  flush();return out.filter(x=>x.s.trim());
}
function selectParagraph(p){
  if(!p)return;
  $('text').querySelector('[aria-pressed=true]')?.setAttribute('aria-pressed','false');
  p.setAttribute('aria-pressed','true');at=p.dataset.pos;
  positions.set(selected,at);
  $('where').textContent='已选第 '+p.dataset.number+' 段 · '+p.textContent.slice(0,75);
  $('quote').disabled=false;selectionText='';$('quote').textContent='批注回复';$('quote').prepend(icon('quote'));
}
function drawReader(keep=false){
  const t=current();if(!t)return;
  const el=$('text'),scroll=el.scrollTop,nearEnd=el.scrollHeight-el.clientHeight-scroll<55;
  const q=findText(),frag=document.createDocumentFragment();
  const opened=keep?[...el.querySelectorAll('details')].map(x=>x.open):[];
  $('detailTitle').textContent='第 '+numbered(t.id)+' 轮 · '+t.title;
  $('pin').setAttribute('aria-pressed',String(t.pinned));
  $('pin').title=t.pinned?'取消标记':'标记这轮对话';
  $('returnProject').hidden=!projectOrigin;
  if(t.section){
    const part=state.outline?.find(s=>s.title===t.section);
    if(part)frag.append(btn('所属主线 · '+t.section,()=>read(part.source),'hint sourceLink','branch'));
  }
  if(t.parent&&titleOf(t.parent)){
    const parent=state.turns.find(x=>x.id===t.parent);
    const section=sectionsOf(parent).find(h=>t.anchor&&h.raw===t.anchor);
    const focusPos=pointPos(parent,t.focus);
    frag.append(btn('回到第 '+numbered(t.parent)+' 轮 · '+(t.focus?.text||section?.text||parent.title),
      ()=>read(t.parent,focusPos||section?.pos||null),'hint sourceLink','back'));
  }
  if(t.summary)frag.append(tag('p','nodeSummary',t.summary));
  if(t.points?.length){
    const pts=tag('div','readerPoints');
    for(const p of t.points)pts.append(btn('•  '+p.text,()=>read(t.id,pointPos(t,p)),'pointLink'));
    frag.append(pts);
  }
  if(t.files.length){
    const files=tag('details');files.append(tag('summary','',t.files.length+' 个项目文件有变更'));
    t.files.forEach(f=>files.append(tag('div','files',f)));
    if(q&&t.files.some(f=>f.toLowerCase().includes(q)))files.open=true;
    frag.append(files);
  }
  let progress=null,hit=null,prior=null,last=null,number=0;
  const lastMsg=t.messages.length-1;
  t.messages.forEach((msg,i)=>{
    const section=tag('div','message '+msg.kind);
    const h=tag('div','hint');
    h.append(tag('b','',({user:'你',progress:'进展',answer:'Codex'})[msg.kind]),tag('time','',date(msg.when)));
    section.append(h);
    blocks(msg.body).forEach((block,j)=>{
      const heading=!block.code&&/^#{1,6} /.test(block.s);
      const content=block.code?block.s:block.s.replace(/^#{1,6} /,'').replace(/\*\*([^*]+)\*\*/g,'$1')
        .replace(/!?\[([^\]]+)\]\([^)\n]+\)/g,'$1').replace(/^\|\s*|\s*\|$/g,'').replace(/\s+\|\s+/g,'  ·  ');
      const p=btn(content,()=>{if(!getSelection()?.toString())selectParagraph(p)},'paragraph'+(heading?' heading':'')+(block.code?' code':''));
      p.dataset.pos=i+'.'+j;p.dataset.number=String(++number);p.dataset.raw=block.s;p.dataset.msg=String(i);
      p.setAttribute('aria-pressed','false');
      if(q&&!hit&&content.toLowerCase().includes(q))hit=p;
      if(at===p.dataset.pos)prior=p;
      if(i===lastMsg&&!last)last=p;
      section.append(p);
    });
    if(msg.kind==='progress'&&i!==lastMsg){
      if(!progress){progress=tag('details');progress.append(tag('summary'));frag.append(progress)}
      progress.append(section);
      progress.firstChild.textContent='展开 '+(progress.children.length-1)+' 条进展';
    }else{progress=null;frag.append(section)}
  });
  el.replaceChildren(frag);
  el.querySelectorAll('details').forEach((x,i)=>{if(opened[i])x.open=true});
  const target=prior||hit||last||el.querySelector('.paragraph');
  if(target?.closest('details'))target.closest('details').open=true;
  $('quote').disabled=true;
  $('where').textContent='点击一段原文后继续';
  selectParagraph(target);
  if(keep){
    el.scrollTop=scroll;
    $('new').hidden=nearEnd&&last===prior;
  }else{
    $('new').hidden=true;
    if(target)target.scrollIntoView({block:'center'});
    else el.scrollTop=0;
  }
}
function read(id,pos=null){
  if(!selected)scrollBefore=$('route').scrollTop;
  selected=id;at=pos||(!findText()?positions.get(id):null);
  $('reader').hidden=false;document.querySelector('main').classList.add('reading');
  drawRoute();drawReader();
}
function back(){
  if(projectOrigin){goProject();return}
  $('reader').hidden=true;document.querySelector('main').classList.remove('reading');
  selected=at=null;drawRoute();$('route').scrollTop=scrollBefore;
}
$('back').onclick=back;
$('new').onclick=()=>{if(state.turns.length)read(state.turns.at(-1).id)};
$('latest').onclick=()=>{if(state.turns.length){$('search').value='';read(state.turns.at(-1).id)}};
$('search').oninput=drawRoute;
$('returnProject').onclick=()=>goProject();
$('chatView').onclick=()=>{showScope(false);back()};
$('projectView').onclick=()=>goProject();
$('projectRefresh').onclick=()=>loadProject();
$('refresh').onclick=()=>sync(true);
$('graphMode').onclick=()=>changeView('graph');
$('listMode').onclick=()=>changeView('list');
function changeView(next){mode=next;localStorage.setItem('mode',mode);drawRoute()}
$('edit').onclick=()=>edit(current());
$('pin').onclick=()=>mark(current(),!current().pinned);
document.querySelectorAll('[data-filter]').forEach(b=>b.onclick=()=>{filter=b.dataset.filter;drawRoute()});
document.addEventListener('keydown',e=>{
  if($('modal').open)return;
  if(!$('portfolio').hidden)return;
  if((e.metaKey||e.ctrlKey)&&e.key.toLowerCase()==='k'){
    e.preventDefault();if(innerWidth<780&&current())back();$('search').focus();
  }else if(e.key==='Escape'&&selected)back();
});
async function mark(t,pinned,name=undefined,mode=t.mode){
  try{
    await post('mark',{id:state.id,turn:t.id,pinned,name,mode});
    closeModal();await sync(true);toast('已更新节点');
  }catch(e){toast(e.message)}
}
function edit(t){
  const name=tag('input');name.value=t.title;name.maxLength=90;
  const title=tag('label','','节点标题');title.append(name);
  const mode=tag('select');mode.add(new Option('自动归类','auto'));mode.add(new Option('独立主线','main'));
  mode.add(new Option('背景设置','background'));
  for(const part of state.outline||[])mode.add(new Option('归入 · '+part.title,'section:'+part.title));
  for(const prev of state.turns){
    if(prev===t)break;
    mode.add(new Option('追问第 '+numbered(prev.id)+' 轮 · '+prev.title,prev.id));
  }
  mode.value=t.mode;
  if(mode.selectedIndex<0)mode.value='auto';
  const group=tag('label','','归属');group.append(mode);
  modal('整理节点',title,group,info('更改只保存在本机，不修改 Codex 对话。'),
    btn('保存',()=>mark(t,t.pinned,name.value===t.title?undefined:name.value,mode.value),'primary'));
}
async function switchTo(id,through){
  showScope(false);
  disconnect();closeModal();requested=id;filter='all';$('search').value='';
  await sync(true);
  if(!channel)listen();
  if(state.id===id&&through&&titleOf(through))read(through);
}
$('project').onclick=async()=>{
  await sync(true);
  const choices=state.threads.map(t=>{
    const b=btn('',()=>switchTo(t.id),'choice');
    b.setAttribute('aria-pressed',String(t.id===state.id));
    b.append(tag('strong','',t.title),tag('small','',(t.fromId?'分支 · ':'')+date(t.updated*1000)));
    b.title=t.title;return b;
  });
  modal(state.project||'项目对话',info('只显示当前目录下的本地 Codex 会话。'),btn('切换项目',projects,'sub','folder'),...choices);
};
$('changeProject').onclick=projects;
async function projects(){
  try{
    const {items}=await post('projects');
    const input=tag('input');input.placeholder='粘贴完整项目目录，例如 D:\\Projects\\Demo';
    input.autocomplete='off';
    const caption=tag('label','','项目文件夹');caption.append(input);
    const error=info('');
    async function pick(key){
      if(key===workspace){closeModal();return}
      const wasProject=!$('portfolio').hidden;
      projectData=null;projectScroll=0;projectDemo=false;
      workspace=key;requested=null;state={threads:[],turns:[]};selected=null;
      positions.clear();disconnect();await switchTo(null);
      if(wasProject)goProject();
    }
    const open=btn('打开项目',async()=>{
      if(!input.value.trim()){input.focus();return}
      open.disabled=true;
      try{const r=await post('projects',{path:input.value.trim()});await pick(r.active)}
      catch(e){error.textContent=e.message}finally{open.disabled=false}
    },'primary','folder');
    input.onkeydown=e=>{if(e.key==='Enter')open.click()};
    const list=items.map(item=>{
      const b=btn('',()=>pick(item.key),'choice');
      b.setAttribute('aria-pressed',String(item.key===workspace));
      b.append(tag('strong','',item.name+(item.key===workspace?' · 当前':'')),tag('small','',item.path));return b;
    });
    modal('切换项目',caption,open,error,info('本次打开过的项目'),...list);
    input.focus();
  }catch(e){toast(e.message)}
}
async function openThread(id){
  try{await post('open',{id});return true}
  catch(e){toast(e.message);return false}
}
$('native').onclick=()=>openThread(state.id);
let selectionText='';
function pickSnippet(){
  const sel=window.getSelection();
  if(!sel||sel.isCollapsed||!sel.rangeCount)return;
  const p=sel.anchorNode?.parentElement?.closest('.paragraph');
  if(!p||!p.contains(sel.focusNode)||!$('text').contains(p))return;
  const snippet=sel.toString().trim();
  if(!snippet)return;
  selectParagraph(p);
  selectionText=snippet;
  $('where').textContent='已选文字 · '+snippet.slice(0,75);
  $('quote').lastChild.textContent='批注选中文字';
}
$('text').addEventListener('mouseup',pickSnippet);
$('text').addEventListener('keyup',pickSnippet);
$('quote').onclick=()=>{
  const t=current(),id=state.id,p=$('text').querySelector('[aria-pressed=true]');
  if(!t||!p)return;
  const quote=(selectionText||p.textContent).trim();
  const where=state.threads.find(x=>x.id===id)?.title||state.project;
  const source=tag('blockquote','annotation',quote);
  const label=tag('label','','我的批注');
  const field=tag('textarea');field.placeholder='针对这段原文继续提问…';field.maxLength=6000;label.append(field);
  const pending=state.turns.at(-1)?.status==='running';
  const feedback=info(pending?'原对话正在回复，等它结束后可发送。也可以先复制批注。':'确认后将引用和批注发送到原对话末尾，保留后续消息。');
  const nonce=crypto.randomUUID(),latest=state.turns.at(-1).id;
  const target=workspace;
  const act=btn('发送到原对话',async()=>{
    if(target!==workspace||state.id!==id)return;
    act.disabled=true;copy.disabled=true;field.disabled=true;
    feedback.textContent='正在连接原对话，请勿重复提交…';
    try{
      const r=await post('reply',{id,turn:t.id,latest,request:nonce,message:Number(p.dataset.msg),
        quote,question:field.value.trim(),confirm:true});
      if(!r.sent)throw Error(r.error||'请到原对话核对发送状态。');
      if($('body').contains(act))closeModal();
      if(target===workspace&&state.id===id)await sync(true);
      toast('批注已发到原对话');
    }catch(e){
      feedback.textContent=e.message;copy.disabled=false;field.disabled=false;
    }
  },'primary','arrow');
  const copy=btn('复制并打开原对话',async()=>{
    const draft=quote.split('\n').map(line=>'> '+line).join('\n')+'\n\n'+field.value.trim();
    try{
      await navigator.clipboard.writeText(draft);
      if(target===workspace&&await openThread(id)){closeModal();toast('批注已复制，请在原对话粘贴后发送。')}
    }catch{feedback.textContent='无法使用剪贴板，请手动复制。';const out=tag('textarea');out.value=draft;out.readOnly=true;$('body').append(out);out.select()}
  },'sub');
  const actions=tag('div','actions');actions.append(copy,act);
  const disabled=pending||quote.length>6000;
  if(quote.length>6000)feedback.textContent='引用过长，请在一个段落内划选较短的内容。';
  act.disabled=true;
  field.oninput=()=>{act.disabled=disabled||!field.value.trim()};
  modal('批注回复',info('第 '+numbered(t.id)+' 轮 · '+(t.summary?t.title:where)),source,label,feedback,actions);
  const updateComposer=()=>{
    if(!pending||workspace!==target||id!==state.id)return;
    const last=state.turns.at(-1);
    if(last?.id===latest&&last.status==='completed'){
      feedback.textContent='原回答已完成。确认后将引用和批注发送到原对话末尾。';
      field.oninput=()=>{act.disabled=quote.length>6000||!field.value.trim()};
      field.oninput();
    }
  };
  $('modal').onclose=()=>{document.removeEventListener('reply-ready',updateComposer)};
  if(pending)document.addEventListener('reply-ready',updateComposer);
  field.focus();
};
async function configureLauncher(){
  try{
    const prefs=await post('launcher');
    if(!prefs.installed){
      modal('唤起词与默认视图',info('先解压完整安装包，双击「安装追踪技能.cmd」。安装一次后即可跨项目使用 $track-project。'),btn('知道了',closeModal,'primary'));
      return;
    }
    const names=tag('input');
    names.value=prefs.phrases.join('，');names.maxLength=150;
    const field=tag('label','','唤起词 · 最多 5 个，用逗号分隔');field.append(names);
    const view=tag('select');view.add(new Option('项目图谱','project'));view.add(new Option('对话图谱','chat'));
    view.value=prefs.view;
    const target=tag('label','','默认打开');target.append(view);
    const rule=tag('select');rule.add(new Option('启用自然语言唤起','on'));rule.add(new Option('只使用 Skill','off'));
    rule.value=prefs.rule?'on':'off';
    const policy=tag('label','','用户级唤起规则');policy.append(rule);
    const example=info(''),feedback=info('');
    const labels=()=>names.value.split(/[,，、\n]/).map(s=>s.trim().replace(/[:：]+$/,'')).filter(Boolean);
    const preview=()=>{
      const phrase=labels()[0]||'追踪项目';
      example.textContent=rule.value==='on'?'说「'+phrase+'」或「帮我继续跟踪这个项目」即可打开'+view.selectedOptions[0].text+'。也能直接说「再打开对话图谱」。只看图不会新增自动归类授权。':'可以用 $track-project 明确调用。自然语言能否被识别取决于 Codex。';
    };
    names.oninput=rule.onchange=view.onchange=preview;
    preview();
    const save=btn('保存唤起设置',async()=>{
      save.disabled=true;
      try{
        await post('configure-launcher',{confirm:true,phrases:labels(),view:view.value,rule:rule.value==='on'});
        closeModal();toast('已保存。若当前聊天未识别新词，请重开 Codex。');
      }catch(e){feedback.textContent=e.message;save.disabled=false}
    },'primary');
    const reset=btn('恢复默认',()=>{names.value='追踪项目';view.value='project';preview()},'sub');
    const controls=tag('div','actions');controls.append(reset,save);
    modal('唤起词与默认视图',field,target,policy,example,
      info('对所有项目生效。开启或修改规则会备份全局约定并更新其中的 ThreadMap 段落，关闭则移除该段。不会自动汇总。'),feedback,controls);
  }catch(e){toast(e.message)}
}
$('settings').onclick=()=>modal('项目与同步设置',
  info('监听本地文件通知，空闲时不轮询对话。点击节点阅读原文，拖动画布调整位置。两张图都可按 Ctrl 加滚轮缩放，Ctrl + 0 恢复原始大小。'),
  btn('项目追踪与历史归类',routingDialog,'sub','branch'),
  btn('唤起词与默认视图',configureLauncher,'sub','gear'),
  btn('停止本地服务',async()=>{try{await post('quit');closed=true;disconnect();closeModal();$('health').textContent='已停止';$('health').className='';warning('服务已停止，请关闭此页。')}catch(e){toast(e.message)}},'sub'));
startMap();
sync(true).then(()=>{if(launchView==='project'&&state.id)goProject()});
window.addEventListener('hashchange',()=>{
  if(location.hash.startsWith('#'+token+'/'))location.reload();
});
