// Optional in-Lens display. Reads the same state as the 3D actions.
var belCanvas=null, lastHudFrame=-1;
function drawLogicHUD(){
 if(!belCanvas)return;
 var s=machine.status(),frame=s[0];
 if(frame===lastHudFrame)return;
 lastHudFrame=frame;
 var c=belCanvas,W=c.getWidth(),H=c.getHeight();
 var fraction=machine.remaining(),active=fraction>=0;
 var ink=[20,15,46],accent=active?[255,224,30]:[85,255,206],paper=[255,255,249];
 function fill(color){c.fill(color[0],color[1],color[2],255);}
 function box(x,y,w,h,r,color){fill(color);c.rect(x*W,y,w*W,h*W,r*W);}
 function label(str,x,y,size,color,width){
  c.textAlign('center','middle');c.textSize(W*size);fill(color);
  var w=c.measureText(str);
  if(w>W*width)c.textSize(W*size*W*width/w);
  c.text(str,x*W,y);
 }
 c.resetMatrix();c.background(0,0,0,0);c.noStroke();
 if(d.traceStrip){
  var sig=[1,0,1,1,0];
  for(var j=0;j<30;j++){
   var bit=j<5?sig[j]:(belCounts[Math.floor(j/5)-1]>>(j%5))&1;
   box(.05+j*.03,.82*H,.03,.036,0,bit?[255,255,255]:[0,0,0]);
  }
 }
 var y=.097*H;
 box(.185,y,.63,.108,.054,ink);
 box(.196,y+.011*W,.369,.086,.043,accent);
 label(s[1].toUpperCase(),.380,y+.054*W,.043,ink,.309);
 var x=.624*W,sy=y+.054*W,r=.027*W;
 fill(accent);c.push();c.translate(x,sy);
 for(var i=0;i<4;i++){c.triangle(-r*.32,0,r*.32,0,0,-r);c.rotate(90);}
 c.pop();
 label(s[2]>=0&&s[2]<10?'0'+s[2]:String(s[2]),.718,y+.054*W,.059,paper,.126);
 if(active){
  box(.258,y+.116*W,.484,.018,.009,ink);
  box(.264,y+.121*W,.472*Math.max(.02,fraction),.008,.004,accent);
 }
 if(d.logicHint&&!active&&s[2]===0&&frame<144){
  box(.190,.731*H,.62,.083,.041,ink);
  label(d.logicHint,.50,.731*H+.0415*W,.039,paper,.553);
 }
}
