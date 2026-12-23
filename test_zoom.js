// No browser dependencies. Exercise both wheel handlers with real size and scroll values.
const assert=require('node:assert/strict');
const vm=require('node:vm');
const fs=require('node:fs');
const objects=new Map();
const $=name=>{
  if(!objects.has(name))objects.set(name,{
    clientWidth:400,clientHeight:500,offsetHeight:1400,offsetWidth:1150,
    scrollLeft:100,scrollTop:250,style:{},parentElement:{style:{}},
    getBoundingClientRect:()=>({left:60,top:90}),
    addEventListener(type,listener,options){
      if(type==='wheel')assert.equal(options.passive,false);
      this[type]=listener;
    }
  });
  return objects.get(name);
};
const document=$('document');
const context=vm.createContext({$,document,ResizeObserver:class{observe(){}}});
vm.runInContext(fs.readFileSync('web/map.js','utf8')+'\nstartMap();',context);
for(const [name,label] of [['viewport','resetZoom'],['projectBody','projectZoom']]){
  const pane=$(name);
  $('projectBody').clientWidth=name==='projectBody'?400:0;
  $('viewport').clientWidth=name==='viewport'?400:0;
  const wheel=(ctrlKey,deltaY)=>{
    let blocked=false;
    pane.wheel({ctrlKey,deltaY,deltaMode:0,clientX:160,clientY:240,preventDefault(){blocked=true}});
    assert.equal(blocked,ctrlKey);
  };
  wheel(false,100);
  assert.equal(pane.scrollTop,250);
  wheel(true,-100);
  assert.equal($(label).textContent,'110%');
  assert(Math.abs(pane.scrollLeft-120)<.001);
  assert(Math.abs(pane.scrollTop-290)<.001);
  wheel(true,100);
  assert.equal($(label).textContent,'100%');
  for(let i=0;i<18;i++)wheel(true,-100);
  assert.equal($(label).textContent,'200%');
  for(let i=0;i<22;i++)wheel(true,100);
  assert.equal($(label).textContent,'50%');
  document.keydown({ctrlKey:true,key:'0',target:{},preventDefault(){}});
  assert.equal($(label).textContent,'100%');
  wheel(true,-100);
  $(label).onclick();
  assert.equal($(label).textContent,'100%');
}
console.log("Wheel, bounds, cursor anchoring and reset passed for both diagrams.");

// A later outline can place turn 6 before turn 2 without inventing turn IDs.
const turns=[
  {id:'1',kind:'background'},{id:'2',kind:'framework'},
  {id:'3',kind:'branch',section:'空间分布'},
  {id:'4',kind:'branch',section:'出行障碍'},
  {id:'5',kind:'branch',parent:'4',section:'出行障碍'},
  {id:'6',kind:'framework'}
];
Object.assign(context,{state:{turns,outline:[{title:'出行障碍',source:'6'},{title:'空间分布',source:'2'}]},
  findText:()=>'',filter:'all',index:new Map(turns.map((t,i)=>[t.id,i]))});
const layout=vm.runInContext('graphGroups(state.turns,index)',context);
assert.equal(layout.main.map(t=>t.source).join(','),'6,2');
assert.equal(layout.children.get(layout.main[0].id)[0].id,'4');
assert.equal(layout.children.get('4')[0].id,'5');
assert.equal(layout.children.get(layout.main[1].id)[0].id,'3');
assert.equal(layout.independent.length,0);
console.log('Framework order, background separation and nested follow-ups passed.');
