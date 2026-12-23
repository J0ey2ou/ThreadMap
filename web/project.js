'use strict';
let projectOrigin=false,projectData=null,projectScroll=0,projectDemo=false,projectEpoch=0,projectFilter='';
const updatingProjects=new Set();
const projectGroups=[
  {title:'项目进度',key:'progress',symbol:'list',kinds:['working','done']},
  {title:'已做决策',key:'decisions',symbol:'branch',kinds:['decision']},
  {title:'未解决问题',key:'issues',symbol:'pin',kinds:['open']}
];
const sampleMap={
  graph:{overview:'导入与校验已通过，预览功能正在联调。上线前还需确认重复数据的处理方式。',nodes:[
    {kind:'working',title:'联调导入预览',detail:'表头和前三行已能预览，空文件提示仍在调试。',refs:['f']},
    {kind:'done',title:'修复空日期导致的导入失败',detail:'缺失日期可正常导入，回归用例已通过。',refs:['b','a']},
    {kind:'decision',title:'保留空值，不填默认日期',detail:'避免把未知日期误作真实日期，影响后续统计。',refs:['c','b']},
    {kind:'open',title:'重复编号要覆盖还是跳过？',detail:'用同一批数据重复导入，确定去重规则后补充测试。',refs:['d']}
  ]},
  chats:[{id:'x',label:'导入流程'},{id:'y',label:'数据校验'},{id:'z',label:'界面联调'}],
  sources:{
    a:{id:'x',number:2,body:'导入样本时第 7 行日期为空，读取失败。'},
    b:{id:'y',number:3,body:'改为允许空日期后，该样本已通过回归，包括日期缺失和日期正常的两种情况。'},
    c:{id:'x',number:5,body:'按讨论结果，未知日期统一保留为空，不写默认日期。'},
    d:{id:'y',number:4,body:'重复编号处理规则未确认。请决定覆盖还是跳过相同编号。'},
    f:{id:'z',number:1,body:'导入预览现在能展示表头和前三行。空文件提示还在联调。'}
  },completed:5,pending:0
};

function showScope(project){
  projectOrigin=false;
  $('returnProject').hidden=true;
  $('portfolio').hidden=!project;
  document.querySelector('main').hidden=project;
  $('projectView').setAttribute('aria-pressed',String(project));
  $('chatView').setAttribute('aria-pressed',String(!project));
  $('routing').hidden=false;
  $('native').hidden=project;
  if(!project)projectEpoch++;
}
function goProject(){
  const returning=projectOrigin;
  if(!returning){projectScroll=0;projectFilter='';projectDemo=false}
  showScope(true);
  if(projectDemo){drawProject();return}
  loadProject();
}
async function loadProject(){
  if(projectDemo){drawProject();return}
  const index=++projectEpoch,ws=workspace;
  if(!projectData)$('projectBody').replaceChildren(tag('div','empty','正在读取本地项目记录…'));
  $('projectStatus').textContent='核对记录中…';
  try{
    const r=await post('project-map');
    if(projectEpoch!==index||ws!==workspace)return;
    projectData=r;drawProject();
  }catch(e){
    if(projectEpoch!==index)return;
    $('projectStatus').textContent='记录不可用';
    $('projectBody').replaceChildren(info(e.message),btn('重试',loadProject,'sub'));
  }
}
function approveProject(){
  const d=projectData,ws=workspace;
  if(!d||projectDemo||!d.batches||updatingProjects.has(ws))return;
  modal('更新项目图谱',
    info('项目「'+state.project+'」共 '+d.chats.length+' 条本地对话。本次将整理 '+d.pending+' 轮完整问答，预计额外调用 Codex '+d.batches+' 次。'),
    info('只提交这个目录内未归档用户对话的新增提问、最终回答和已有项目摘要。超长正文保留首尾，不附加图片、工具日志或项目文件。'),
    info('结果保存在本机。项目汇总不会自动运行，也不会发送消息到原对话。'),
    btn('确认更新 · '+d.batches+' 次调用',async()=>{
      closeModal();
      if(workspace!==ws||updatingProjects.has(ws))return;
      updatingProjects.add(ws);projectEpoch++;drawProject();
      let error='';
      try{
        const r=await post('project-update',{confirm:true,revision:d.revision});
        if(workspace===ws)projectData=r;
      }catch(e){error=e.message}
      finally{
        updatingProjects.delete(ws);
        if(workspace===ws&&!$('portfolio').hidden&&!projectDemo){
          if(error)await loadProject();else drawProject();
          if(error)modal('项目图谱未完成更新',info(error));
          else toast('已更新项目图谱');
        }
      }
    },'primary','sync'),btn('取消',closeModal,'sub'));
}
async function jumpToSource(s,excerpt=''){
  if(!s)return;
  if(projectDemo){modal('示例原文 · 第 '+s.number+' 轮',tag('blockquote','annotation',s.body),
      info('这是独立的模拟项目。真实节点会打开原始问答，可选中文字批注回复。'),btn('返回图谱',closeModal,'sub'));return}
  projectScroll=$('projectBody').scrollTop;
  const ws=workspace;
  await switchTo(s.id);
  if(ws!==workspace)return;
  const row=state.turns.find(t=>t.id===s.turn);
  if(state.id!==s.id||!row){await goProject();toast('来源记录已变化，请检查项目记录。');return}
  projectOrigin=true;
  let pos=pointPos(row,{quote:excerpt});
  if(!pos&&excerpt){
    row.messages.forEach((m,i)=>{
      if(m.kind!=='user')return;
      const n=blocks(m.body).findIndex(b=>b.s.includes(excerpt));
      if(n>=0)pos=i+'.'+n;
    });
  }
  if(!pos){
    for(let i=row.messages.length-1;i>=0;i--){
      if(row.messages[i].kind==='answer'){pos=i+'.0';break}
    }
  }
  read(s.turn,pos);
}
function projectNode(node,d){
  const s=d.sources[node.refs[0]],item=tag('article','projectItem '+node.kind);
  const button=btn('',()=>jumpToSource(s,node.excerpt),'projectItemMain');
  const header=tag('span','projectItemTitle');
  if(['done','working'].includes(node.kind))header.append(tag('small','badge',node.kind==='done'?'已完成':'进行中'));
  header.append(tag('b','',node.title),icon('arrow'));
  button.append(header,tag('span','projectDetail',node.detail));item.append(button);
  const links=tag('div','evidence');
  for(const [i,r] of node.refs.entries()){
    const ref=d.sources[r];if(!ref)continue;
    const chat=d.chats.find(c=>c.id===ref.id);
    const chip=btn('',()=>jumpToSource(ref,i?'':node.excerpt),'refLink','quote');
    chip.title=(chat?.label||'原对话')+' · 第 '+ref.number+' 轮';
    chip.append(tag('span','',chat?.label||'原对话'),tag('b','','第 '+ref.number+' 轮'));
    links.append(chip);
  }
  item.append(links);return item;
}
function drawProject(){
  const d=projectDemo?sampleMap:projectData;
  if(!d)return;
  const body=$('projectBody'),tree=tag('div','projectTree'),banner=tag('section','projectHero');
  const busy=updatingProjects.has(workspace);
  const name=tag('div','projectName');
  name.append(icon('folder'),tag('strong','',projectDemo?'示例 · 数据导入工具':state.project),
    tag('small','',d.chats.length+' 条对话 · '+d.completed+' 轮问答'));
  banner.append(name);
  const action=tag('div','projectActions');
  if(!projectDemo){
    const update=btn(busy?'正在汇总…':'更新项目图谱',approveProject,'primary','sync');
    update.disabled=busy||!d.batches||!!d.unavailable;
    action.append(update);
    if(!d.updated)action.append(btn('看多对话示例',()=>{
      projectFilter='';projectDemo=true;projectScroll=0;drawProject()
    },'sub'));
  }else action.append(btn('退出示例',()=>{projectDemo=false;projectFilter='';projectScroll=0;loadProject()},'sub','back'));
  banner.append(tag('p','',d.graph.overview||(d.updated?'暂未发现有明确依据的项目事项。':
    '把同一项目里的问答整理成进度、决策和待解决的问题。点击事项可回到对应的原文。')));
  if(!projectDemo&&d.reset)banner.append(info('历史记录有撤回或变更。为防止引用错位，下次更新将重新整理。'));
  if(d.unavailable)banner.append(info(d.unavailable+' 条记录暂时无法读取。请恢复本地记录后再检查。'));
  banner.append(action);
  if(!projectDemo){
    const tips=busy?'请保持服务运行。已完成的批次会自动保存。':
        (d.batches?d.pending+' 轮待整理 · 预计 '+d.batches+' 次额外调用':'暂无新增完整问答')+
        (d.running?' · '+d.running+' 轮回答中':'');
    banner.append(tag('small','projectHint',tips));
  }
  tree.append(banner);
  if(d.updated||projectDemo){
    const branches=tag('div','projectBranches');
    for(const group of projectGroups){
      const section=tag('section','projectGroup '+group.key);
      const matches=d.graph.nodes.filter(n=>group.kinds.includes(n.kind));
      const toggle=btn('',()=>{projectFilter=projectFilter===group.key?'':group.key;drawProject()},'projectGroupTitle',group.symbol);
      toggle.append(tag('b','',group.title),tag('small','',String(matches.length)),icon('down'));
      toggle.setAttribute('aria-expanded',String(projectFilter!==group.key));section.append(toggle);
      if(projectFilter!==group.key){
        for(const node of matches)section.append(projectNode(node,d));
        if(!matches.length)section.append(tag('p','projectNone',group.key==='issues'?'未发现明确未解决的问题':'暂无有依据的记录'));
      }
      branches.append(section);
    }
    tree.append(branches);
  }
  if(!projectDemo){
    const sources=tag('details','projectSources');sources.open=!d.updated;
    sources.append(tag('summary','','来源对话 · '+d.chats.length));
    d.chats.forEach(c=>{
      const line=btn('',()=>jumpToSource({id:c.id,turn:c.last}),'chatLine','list');
      line.title=c.native;
      line.append(tag('span','',c.label),tag('small','',c.failed?'读取失败':c.count+' 轮'),icon('arrow'));
      line.disabled=!c.last;sources.append(line);
      if(!d.updated&&c.topics?.length){
        const list=tag('div','localTopics');
        for(const t of c.topics.slice(-6)){
          const topic=btn('',()=>jumpToSource(t),'localTopic');
          topic.append(tag('small','','第 '+t.number+' 轮'),tag('span','',t.title));
          list.append(topic);
        }
        sources.append(list);
      }
    });
    if(d.duplicates)sources.append(info('历史记录中有 '+d.duplicates+' 轮相同内容，汇总时只计算一次。'));
    tree.append(sources);
  }
  const extent=tag('div','projectExtent'),scene=tag('div');
  scene.id='projectScene';
  scene.append(tree);extent.append(scene);body.replaceChildren(extent);
  projectScale(projectZoom);
  // Opening the source list also changes the diagram's scrollable height.
  const sources=tree.querySelector('.projectSources');
  if(sources)sources.ontoggle=()=>projectScale(projectZoom);
  body.scrollTop=projectScroll;
  $('projectRefresh').hidden=projectDemo;
  $('projectRefresh').disabled=busy;
  $('projectStatus').textContent=projectDemo?'演示数据 · 不访问真实对话':d.updated?'上次更新 '+date(d.updated):'仅手动汇总 · 尚未生成';
}
