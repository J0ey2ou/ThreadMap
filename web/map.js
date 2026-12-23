'use strict';
// The diagram uses one coordinate system for SVG paths and keyboard-accessible nodes.
let zoom=1, compressed=true, mapKey='', mapRows=[], mapOrigin, layoutWidth=0;
const folded=new Set();
const sectionCache=new WeakMap();
function pointPos(t,point){
  if(!point?.quote)return null;
  for(let i=t.messages.length-1;i>=0;i--){
    const m=t.messages[i];
    if(m.kind!=='answer')continue;
    const j=blocks(m.body).findIndex(line=>line.s.includes(point.quote));
    if(j>=0)return i+'.'+j;
  }
  return null;
}

function sectionsOf(t){
  if(sectionCache.has(t))return sectionCache.get(t);
  const sections=[];
  t.messages.forEach((m,i)=>{
    if(m.kind!=='answer'||!m.body.includes('#'))return;
    blocks(m.body).forEach((block,j)=>{
      if(!block.code&&/^#{1,4} +/.test(block.s)){
        const text=block.s.replace(/^#{1,4} +/,'').replace(/\*\*/g,'').replace(/^[一二三四五六七八九十0-9]+[.、）) ]+\s*/,'');
        if(text)sections.push({text,raw:block.s.replace(/^#{1,4} +/,'').replace(/\*\*/g,'').trim(),pos:i+'.'+j});
      }
    });
  });
  sectionCache.set(t,sections);
  return sections;
}

// Wheel gestures change only the diagram. Keep the same world point under the cursor.
let projectZoom=1;
function anchoredZoom(pane,oldValue,value,apply,event){
  const next=Math.round(Math.max(.5,Math.min(2,value))*100)/100;
  if(next===oldValue)return;
  const rect=pane.getBoundingClientRect();
  const x=event?event.clientX-rect.left:pane.clientWidth/2;
  const y=event?event.clientY-rect.top:pane.clientHeight/2;
  const left=(pane.scrollLeft+x)*next/oldValue-x;
  const top=(pane.scrollTop+y)*next/oldValue-y;
  apply(next);
  pane.scrollLeft=left;pane.scrollTop=top;
}
function wheelZoom(pane,get,apply){
  pane.addEventListener('wheel',e=>{
    if(!(e.ctrlKey||e.metaKey)||e.altKey||!e.deltaY||$('modal').open)return;
    e.preventDefault();
    const delta=e.deltaY*(e.deltaMode===1?32:e.deltaMode===2?100:1);
    const step=Math.max(.01,Math.min(.1,Math.abs(delta)/1000));
    anchoredZoom(pane,get(),get()-Math.sign(delta)*step,apply,e);
  },{passive:false});
}
function graphScale(value){
  zoom=value;
  const surface=$('canvas'),extent=$('extent');
  surface.style.transform='scale('+zoom+')';
  extent.style.width=Math.ceil(surface.offsetWidth*zoom)+'px';
  extent.style.height=Math.ceil(surface.offsetHeight*zoom)+'px';
  $('resetZoom').textContent=Math.round(zoom*100)+'%';
  $('less').disabled=zoom<=.5;
  $('more').disabled=zoom>=2;
}
function projectScale(value){
  projectZoom=value;
  const body=$('projectBody'),scene=$('projectScene');
  if(!scene||!body.clientWidth)return;
  const extent=scene.parentElement;
  scene.style.width=body.clientWidth+'px';
  scene.style.transform='scale('+value+')';
  extent.style.width=Math.ceil(body.clientWidth*value)+'px';
  extent.style.height=Math.ceil(scene.offsetHeight*value)+'px';
  $('projectZoom').textContent=Math.round(value*100)+'%';
}
function startMap(){
  const pane=$('viewport'),project=$('projectBody');
  const scale=v=>anchoredZoom(pane,zoom,v,graphScale);
  const resetProject=()=>anchoredZoom(project,projectZoom,1,projectScale);
  wheelZoom(pane,()=>zoom,graphScale);
  wheelZoom(project,()=>projectZoom,projectScale);
  $('less').onclick=()=>scale(zoom-.1);
  $('more').onclick=()=>scale(zoom+.1);
  $('resetZoom').onclick=()=>scale(1);
  $('projectZoom').onclick=resetProject;
  new ResizeObserver(()=>projectScale(projectZoom)).observe(project);
  document.addEventListener('keydown',e=>{
    if(!(e.ctrlKey||e.metaKey)||e.key!=='0'||$('modal').open||
       e.target.closest?.('input,textarea,select,[contenteditable]'))return;
    if(project.clientWidth){e.preventDefault();resetProject()}
    else if(pane.clientWidth){e.preventDefault();scale(1)}
  });
  $('collapse').onclick=()=>{
    compressed=!compressed;folded.clear();drawGraph(mapRows,mapOrigin);
  };
  let drag;
  pane.addEventListener('pointerdown',e=>{
    if(e.pointerType==='touch'||e.target.closest('button')||e.button!==0)return;
    drag={x:e.clientX,y:e.clientY,left:pane.scrollLeft,top:pane.scrollTop};
    pane.setPointerCapture(e.pointerId);pane.classList.add('dragging');
  });
  pane.addEventListener('pointermove',e=>{
    if(!drag)return;
    pane.scrollLeft=drag.left+drag.x-e.clientX;pane.scrollTop=drag.top+drag.y-e.clientY;
  });
  pane.addEventListener('lostpointercapture',()=>{drag=null;pane.classList.remove('dragging')});
  new ResizeObserver(()=>{
    if(mode==='graph'&&pane.clientWidth&&pane.clientWidth!==layoutWidth)
      drawGraph(mapRows,mapOrigin);
  }).observe(pane);
}

function visibleOutline(rows){
  const q=findText();
  return (state.outline||[]).filter(part=>
    (!q&&filter!=='pin')||(q&&filter!=='pin'&&(part.title+' '+part.summary).toLowerCase().includes(q))
    ||rows.some(t=>t.section===part.title));
}

function graphGroups(rows,index){
  const byId=new Map(rows.map(t=>[t.id,t]));
  const main=visibleOutline(rows).map((s,i)=>({...s,id:'outline:'+i,kind:'main',frame:true,messages:[]}));
  const roots=new Map(main.map(t=>[t.title,t.id]));
  const children=new Map(),independent=[];
  const auxiliary=t=>t.kind==='framework'||t.kind==='background';
  const showAll=filter==='pin'||!!findText();
  for(const t of rows){
    if(!showAll&&auxiliary(t))continue;
    const parent=byId.get(t.parent);
    const key=parent&&index.get(parent.id)<index.get(t.id)&&(showAll||!auxiliary(parent))
      ?parent.id:roots.get(t.section);
    if(key){
      if(!children.has(key))children.set(key,[]);
      children.get(key).push(t);
    }else if(t.kind==='main')main.push(t);
    else independent.push(t);
  }
  return {main,children,independent};
}

function drawGraph(rows,origin){
  mapRows=rows;mapOrigin=origin;
  const pane=$('viewport'),surface=$('canvas');
  if(!pane.clientWidth)return;
  const nextKey=workspace+'|'+state.id+'|'+filter+'|'+findText();
  if(nextKey!==mapKey){
    mapKey=nextKey;pane.scrollTo(0,0);folded.clear();
  }
  const oldLeft=pane.scrollLeft,oldTop=pane.scrollTop;
  layoutWidth=pane.clientWidth;
  const wide=layoutWidth>=735;
  const width=Math.max(306,layoutWidth);
  const index=new Map(state.turns.map((t,i)=>[t.id,i+1]));
  const {main,children,independent}=graphGroups(rows,index);
  const xml='http://www.w3.org/2000/svg';
  const svg=document.createElementNS(xml,'svg');
  svg.setAttribute('class','roads');svg.setAttribute('aria-hidden','true');
  const frag=document.createDocumentFragment();frag.append(svg);
  let maxX=width,maxY=0;
  const point=(x,y,r,cls)=>{
    const c=document.createElementNS(xml,'circle');
    for(const [a,v] of Object.entries({cx:x,cy:y,r,class:cls}))c.setAttribute(a,v);
    svg.append(c);
  };
  const path=(d,cls)=>{
    const p=document.createElementNS(xml,'path');
    p.setAttribute('d',d);p.setAttribute('class',cls);svg.append(p);
  };
  function place(node,x,y,w,h){
    const px=n=>n+'px';
    Object.assign(node.style,{left:px(x),top:px(y),width:px(w),height:px(h)});
    frag.append(node);maxX=Math.max(maxX,x+w+12);maxY=Math.max(maxY,y+h);
    return node;
  }
  const wideStep=350, nodeW=wide?266:Math.min(370,width-77),h=116;
  const inset=wide?Math.max(22,(width-(main.length+independent.length)*wideStep)/2):Math.max(10,(width-475)/2);
  let top=24;
  if(origin&&state.threads.some(x=>x.id===origin)){
    place(btn('回到来源对话',()=>switchTo(origin,state.threads.find(x=>x.id===state.id)?.through),'upstream','back'),inset,8,145,30);
    top=52;
  }
  function leaf(fromX,fromY,x,y,text,onPress,cls=''){
    const w=wide?211:Math.max(174,Math.min(260,width-x-16));
    path('M'+fromX+' '+fromY+' C'+fromX+' '+(y+17)+' '+(x-25)+' '+(y+17)+' '+(x-2)+' '+(y+17),'twig '+cls);
    point(x,y+17,3,'socket '+cls);
    const item=btn('',onPress,'leaf '+cls);
    item.title=text;item.append(tag('span','',text));
    place(item,x+3,y,w,34);
  }
  function group(t,x,y,depth=0){
    const side=t.kind==='branch',live=t.status==='running',waiting=t.kind==='pending';
    const w=side?Math.min(nodeW,wide?247:Math.max(180,width-x-24)):nodeW;
    const relatives=children.get(t.id)||[];
    const focusQuotes=new Set(relatives.map(r=>r.focus?.quote).filter(Boolean));
    const sections=sectionsOf(t);
    const hidden=compressed!==folded.has(t.id);
    const details=(t.points||[]).filter(p=>hidden||!sections.some(s=>s.raw===p.section));
    const head=details.length?72:t.summary?h:73;
    const height=head+(details.length?details.length*24+15:0);
    const targetId=t.frame?t.source:t.id,idx=index.get(targetId);
    const muted=t.kind==='background'||t.kind==='framework';
    const n=btn('',()=>read(targetId),'topic'+(side?' follow':'')+((waiting||muted)?' pending':'')+(live?' ongoing':'')+(selected===targetId?' focus':''));
    n.title=t.title+(t.summary?'\n'+t.summary:'');
    const meta=tag('span','mapMeta');
    meta.append(tag('b','',t.frame?'主线 '+String(main.indexOf(t)+1).padStart(2,'0'):nodeLabel(t)));
    if(side&&(t.focus||t.anchor)){
      const label=t.focus?.text.includes('：')?t.focus.text.split('：')[0]:t.focus?.text||t.anchor;
      meta.append(tag('span','originName','· '+label));
    }
    if(t.pinned)meta.append(icon('pin'));
    meta.append(tag('small','',live?'回答中':(t.frame?'来源第 ':'第 ')+idx+' 轮'));
    n.append(meta,tag('span','mapTitle',live&&t.source==='waiting'?'等待本轮回答完成':t.title));
    if(t.summary&&!details.length)n.append(tag('span','mapSummary',t.summary));
    if(details.length){
      const card=tag('article',n.className+' detailed');
      n.className='cardTop';
      card.append(n);
      for(const p of details){
        const line=btn('',()=>read(t.id,pointPos(t,p)),'cardPoint'+(focusQuotes.has(p.quote)?' linked':''));
        line.title=p.text;
        const split=p.text.indexOf('：');
        if(split>0&&split<10){
          line.append(tag('b','',p.text.slice(0,split)),tag('span','',p.text.slice(split+1)));
        }else line.append(tag('span','',p.text));
        if(focusQuotes.has(p.quote))line.append(icon('branch'));
        card.append(line);
      }
      place(card,x,y,w,height);
    }else place(n,x,y,w,height);
    if(sections.length){
      const fold=btn((hidden?'＋':'−')+sections.length+' 节',()=>{
        if(folded.has(t.id))folded.delete(t.id);else folded.add(t.id);
        drawGraph(rows,origin);
      },'fold');
      fold.setAttribute('aria-expanded',String(!hidden));fold.title=hidden?'展开章节':'收起章节';
      fold.setAttribute('aria-label',fold.title+' · 第 '+idx+' 轮');
      place(fold,x+w-59,y+height-12,60,24);
    }
    const rootX=x+15,rootY=y+height,childX=x+(wide?34:32);
    let next=rootY+17;
    const placed=new Set();
    const placeChild=(child,fromX,fromY)=>{
      const dx=depth>=2?x:childX;
      const bend=depth>=2?x-15:dx-19;
      const target=next+12+(child.summary?39:33);
      path('M'+fromX+' '+fromY+' C'+bend+' '+(fromY+14)+' '+bend+' '+target+' '+dx+' '+target,'twig amber');
      point(dx-2,target,3.4,'socket amber');
      next=group(child,dx,next+12,depth+1);
      placed.add(child.id);
    };
    if(!hidden){
      for(const s of sections){
        const groupPoints=(t.points||[]).filter(p=>p.section===s.raw&&p.text!==s.text);
        if(groupPoints.length){
          const box=tag('section','pointGroup');
          box.append(btn(s.text,()=>read(t.id,s.pos),'pointGroupTitle'));
          for(const p of groupPoints){
            const line=btn('',()=>read(t.id,pointPos(t,p)),'cardPoint'+(focusQuotes.has(p.quote)?' linked':''));
            line.title=p.text;line.append(tag('span','',p.text));box.append(line);
          }
          const size=42+groupPoints.length*25;
          path('M'+rootX+' '+rootY+' V'+(next+5)+' q0 12 12 12 H'+childX,'twig');
          point(childX,next+17,3,'socket');
          place(box,childX+3,next,wide?245:Math.min(nodeW,Math.max(180,width-childX-20)),size);
          next+=size+9;
        }else{
          leaf(rootX,rootY,childX,next,s.text,()=>read(t.id,s.pos),side?'amber':'');
          next+=43;
        }
        for(const c of relatives)if(!placed.has(c.id)&&(c.focus?.section||c.anchor)===s.raw)placeChild(c,childX+12,next-9);
      }
    }
    for(const ref of state.threads.filter(a=>a.fromId===state.id&&a.through===t.id)){
      leaf(rootX,rootY,childX,next,'↗ '+ref.title,()=>switchTo(ref.id),'amber');
      next+=43;
    }
    for(const c of relatives)if(!placed.has(c.id))placeChild(c,rootX,rootY);
    return next+7;
  }
  let y=top,previous=null;
  main.forEach((t,i)=>{
    const x=wide?inset+i*wideStep:inset+32;
    if(wide)y=top+16;
    if(previous){
      if(wide){
        const a=previous.x+nodeW,b=y+h/2;
        path('M'+a+' '+b+' H'+(x-7),'mainline');
        path('M'+(x-12)+' '+(b-5)+' L'+(x-6)+' '+b+' l-6 5','arrowhead');
      }else{
        const a=x-23,b=y+h/2;
        path('M'+a+' '+previous.b+' V'+b,'mainline');
        path('M'+(a-4)+' '+(b-20)+' l4 5 4 -5','arrowhead');
      }
    }
    if(!wide){
      const a=x-23,b=y+h/2;
      path('M'+a+' '+b+' H'+x,'mainline');
      point(a,b,7,'station');point(a,b,3.5,'core');
    }
    previous={x,b:y+h/2};
    y=group(t,x,y)+12;
  });
  let lastExcerpt=null;
  independent.forEach((t,i)=>{
    const x=wide?inset+(main.length+i)*wideStep:inset+32;
    const cy=wide?top+16:y;
    const ax=wide?x:x-23,ay=cy+35;
    if(lastExcerpt&&!t.parent){
      if(wide)path('M'+(lastExcerpt.x+nodeW)+' '+ay+' H'+ax,'sequence');
      else path('M'+ax+' '+lastExcerpt.y+' V'+ay,'sequence');
    }
    if(!wide&&!t.parent){
      path('M'+ax+' '+ay+' H'+x,'sequence');
      point(ax,ay,4,'excerptDot');
    }
    lastExcerpt=t.parent?null:{x,y:ay};
    y=group(t,x,cy)+12;
  });
  if(!main.length&&!independent.length){
    const note=rows.length?'这段对话还没有明确主线。可在上方查看背景设置。':'没有匹配的节点';
    place(tag('p','empty',state.turns.length?note:'此项目暂无本地对话，打开对话后点击刷新。'),8,42,width-16,90);
  }
  const fullHeight=maxY+65;
  svg.setAttribute('width',maxX);svg.setAttribute('height',fullHeight);
  surface.style.width=maxX+'px';surface.style.height=fullHeight+'px';
  surface.replaceChildren(frag);
  graphScale(zoom);
  pane.scrollLeft=oldLeft;pane.scrollTop=oldTop;
  $('collapse').textContent=compressed?'展开章节':'收起章节';
  $('collapse').disabled=!rows.some(t=>sectionsOf(t).length);
}
