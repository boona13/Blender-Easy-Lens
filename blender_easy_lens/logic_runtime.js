// Data-only 24 Hz controller for the recipe-compatible subset of Easy Lens Logic.
function BELMachine(graph) {
 var nodes=graph.nodes, roots=[], due=[], gates=[], last=[], frame=-1, since=0, work=0;
 var state=graph.initial, score=0, changes={};
 for(var i=0;i<nodes.length;++i)if(nodes[i].type==='ON'&&nodes[i].src==='START')roots.push(i);
 for(var i=0;i<nodes.length;++i)if(nodes[i].type==='ON'&&nodes[i].src!=='START')roots.push(i);
 function compare(a,b,op){
  if(op==='EQ')return a===b;
  if(op==='NE')return a!==b;
  if(op==='GE')return a>=b;
  if(op==='LE')return a<=b;
  if(op==='LT')return a<b;
  return a>b;
 }
 function send(source){
  var queue=nodes[source].out[0].slice(), position=0;
  while(position<queue.length){
   if(++work>512)throw new Error('Too many events per frame');
   var pair=queue[position++],i=pair[0],n=nodes[i],port=0;
   if(n.type==='IF'){
    var x=n.test==='STATE'?state:n.test==='SCORE'?score:n.test==='TIME'?frame/24:(frame-since)/24;
    port=compare(x,n.value,n.op)?0:1;
   }else if(n.type==='STATE'){
    state=n.name;since=frame;
   }else if(n.type==='SCORE'){
    score=Math.max(-999999,Math.min(999999,(n.add?score:0)+n.amount));
   }else if(n.type==='TIMER'){
    if(pair[1]===1)due[i]=null;
    else if(n.restart||!due[i])due[i]=[frame+n.wait,n.count];
    continue;
   }else if(n.type==='GATE'){
    if(frame<gates[i])continue;
    gates[i]=frame+n.wait;
   }else if(n.type==='ACT'){
    for(var j=0;j<n.targets.length;j++){
     var k=n.targets[j],p=changes[k]||(changes[k]={}),op=n.action;
     if(op==='RESET')changes[k]={};
     else if(op==='HIDE'||op==='SHOW'||op==='TOGGLE')p.hidden=op==='TOGGLE'?!p.hidden:op==='HIDE';
     else if(op==='SIZE')p.scale=n.value;
     else if(op==='SHIFT')p.offset=n.xyz;
     else p[op]=[frame,n.wait,n.value];
    }
   }
   var links=n.out[port];
   for(var a=0;a<links.length;a++)queue.push(links[a]);
  }
 }
 function fire(i){
  var n=nodes[i];
  if(frame-last[i]<n.cool)return;
  last[i]=frame;send(i);
 }
 this.tick=function(events){
  frame++;work=0;
  for(var i=0;i<due.length;i++){
   var timer=due[i];
   if(!timer||timer[0]>frame)continue;
   due[i]=timer[1]>1?[timer[0]+nodes[i].wait,timer[1]-1]:null;
   send(i);
  }
  for(var r=0;r<roots.length;r++){
   var i=roots[r],n=nodes[i],s=n.src;
   if(s==='START'?frame===0:s==='EVERY'?frame>0&&frame%n.period===0:s!=='TAP'&&events[s])fire(i);
  }
  for(var t=0;t<(events.TAP||0);t++){
   work=0;
   for(var r=0;r<roots.length;r++)if(nodes[roots[r]].src==='TAP')fire(roots[r]);
  }
 };
 this.status=function(){return [frame,state,score];};
 this.remaining=function(){
  var first=-1;
  for(var j=0;j<due.length;j++)if(due[j]&&(first<0||due[j][0]<due[first][0]))first=j;
  return first<0?-1:(due[first][0]-frame)/nodes[first].wait;
 };
 this.effect=function(k){
  var p=changes[k];if(!p)return null;
  var scale=p.scale||1,v=p.offset||[0,0,0],y=v[1],angle=0;
  var names=['SPIN','PULSE','JUMP'];
  for(var j=0;j<3;j++){
   var a=p[names[j]];if(!a)continue;
   var u=(frame-a[0])/a[1];if(u>=1)continue;
   if(j===0)angle=360*a[2]*u*u*(3-2*u);
   if(j===1)scale*=1+(a[2]-1)*Math.sin(Math.PI*u);
   if(j===2)y+=a[2]*4*u*(1-u);
  }
  return [!!p.hidden,scale,angle,v[0],y,v[2]];
 };
}
var belCounts=[0,0,0,0,0];
var machine=new BELMachine(d.logic),pending={},elapsed=1,fxParts=[],palm=false;
function bindLogic(){
 /*BEL_START_HUD*/
 var inputs={};
 for(var i=0;i<d.logic.nodes.length;i++)if(d.logic.nodes[i].type==='ON')inputs[d.logic.nodes[i].src]=true;
 if(inputs.MOUTH)script.events.onMouthOpened.add(function(){pending.MOUTH=true;});
 if(inputs.SMILE)script.events.onSmileStarted.add(function(){pending.SMILE=true;});
 if(inputs.BROWS)script.events.onBrowsRaised.add(function(){pending.BROWS=true;});
 script.tap.onTap.add(function(){
  if(world&&!placed){
   var h=world.hitTest(new vec2(.5,.58));if(h&&h.normal.y>.83)place(h.position);
  }else pending.TAP=Math.min(64,(pending.TAP||0)+1);
 });
}
function tickLogic(dt){
 if(d.logicPalm){
  var up=script.hands.isGestureActive("palm_open");
  if(up&&!palm)pending.PALM=true;
  palm=up;
 }
 elapsed+=dt*24;
 while(elapsed>=1){
  if(d.traceStrip){
   var kinds=['TAP','MOUTH','SMILE','BROWS','PALM'];
   for(var j=0;j<5;j++)belCounts[j]=(belCounts[j]+Number(pending[kinds[j]]||0))%32;
  }
  machine.tick(pending);pending={};elapsed-=1;}
 /*BEL_DRAW_HUD*/
}
function applyLogic(i,p){
 var fx=machine.effect(i);if(!fx)return;
 p.enabled=!fx[0];
 fxParts[i].scale=V(fx[1],fx[1],fx[1]);
 fxParts[i].rotation=V(0,0,fx[2]);
 var v=p.position;
 p.position=V(v.x+fx[3]/d.factor,v.y+fx[4]/d.factor,v.z+fx[5]/d.factor);
}
