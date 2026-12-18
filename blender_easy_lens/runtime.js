(function(){
var d=__SCENE__,C,scene,cam,root,pivot,model,world,ground,parts=[],ready=false,age=0,clock=0,last=-10,burst=-10,changed=false,mix=0,down=false,placed=false;
/*BEL_LOGIC*/
var abc="0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz-_";
function V(x,y,z){return new vec3(x,y,z);}
function child(parent){var o=new C.Object3D(); parent.add(o); return o;}
function decode(s,lo,span){
 var a=[];
 for(var i=0;i<s.length;i+=2){
  var v=64*abc.indexOf(s.charAt(i))+abc.indexOf(s.charAt(i+1)),j=(i/2)%3;
  a.push(lo?lo[j]+span[j]*v/4095:v);
 }
 return a;
}
function create(){
 var shapes=[],mats=[];
 for(var i=0;i<d.geo.length;i++){
  var b=d.geo[i],c=b.m,m=new C.PBRMaterial();
  m.color=new vec4(c[0],c[1],c[2],1);m.metallic=c[3];m.roughness=c[4];m.doubleSided=true;
  if(c.length>5)m.emissive=V(c[5],c[6],c[7]);
  if(b.occ)m=new C.OcclusionMaterial();
  mats.push(m);shapes.push(new C.BufferGeometry().setPositions(decode(b.xyz,b.lo,b.span)).setIndices(decode(b.tri)).build());
 }
 for(var i=0;i<d.nodes.length;i++){
  var p=child(model),n=d.nodes[i];parts.push(p);
  var parent=p;if(d.logic){parent=child(p);fxParts.push(parent);}
  for(var j=0;j<n.g.length;j++){var k=n.g[j],o=new C.Mesh(shapes[k],mats[k]);o.castShadow=true;parent.add(o);}
 }
 ready=true;
}
function trigger(){
 if(age-burst<.4)return;
 burst=age;changed=!changed;
}
function interpolate(a,b,f,i){return a[i]+(b[i]-a[i])*f;}
function applyPose(n,p,t,x){
 var frames=n.k,u=(d.action==='POSE'||d.action==='REVEAL')?(frames.length-1)*Math.min(1,t/d.len):frames.length*(t%d.len)/d.len,j=Math.floor(u),a=frames[j],b=frames[(j+1)%frames.length],f=u-j;
 var expand=x*.92,o=n.offset;
 p.position=V(interpolate(a,b,f,0)+(o?o[0]*expand:0),interpolate(a,b,f,1)+(o?o[1]*expand:0),interpolate(a,b,f,2)+(o?o[2]*expand:0));
 p.scale=V(interpolate(a,b,f,7),interpolate(a,b,f,8),interpolate(a,b,f,9));
 var q=new quat(a[3],a[4],a[5],a[6]);
 p.quaternion=frames.length===1?q:quat.slerp(q,new quat(b[3],b[4],b[5],b[6]),f);
}
function place(pos){
 if(placed)return;
 var a=world.anchor(pos);
 if(a){scene.add(a);a.add(root);root.position=V(0,0,0);}
 else{root.worldPosition=pos;}
 placed=true;
}
script.createEvent("OnStartEvent").bind(function(){
 C=script.stage;scene=new C.Scene();cam=new C.PerspectiveCamera(50,.1,2000);
 if(d.mode==='HEAD'||d.mode==='WEAR')cam.faceAligned=true;
 scene.add(cam);
 if(d.mode==='WEAR'){
   var rim=new C.DirectionalLight(V(.52,.75,1),.78);rim.rotation=V(25,155,0);scene.add(rim);
 }
 var sun=new C.DirectionalLight(V(1,.94,.87),1.45);sun.rotation=V(-38,32,0);scene.add(sun);
 scene.add(new C.AmbientLight(V(.98,.98,1),.92));
 root=child(scene);pivot=child(root);model=child(pivot);model.scale=V(d.factor,d.factor,d.factor);
 if(d.mode==='HEAD'||d.mode==='WEAR'){
  root.enabled=false;
  script.face.onHeadCenterPosition3DUpdated.add(function(p){root.worldPosition=p;last=age;});
  script.face.onHeadRotationUpdated.add(function(q){root.worldQuaternion=q;});
 }else if(d.mode==='TABLE'){
  cam.deviceTracking=true;world=new C.World(cam);
  world.findTable(d.size*.52,function(hit){place(hit.position);},{searchRadius:d.size*.8,screenPos:new vec2(.5,.58)});
  sun.shadows=true;
  var floor=new C.Mesh(new C.PlaneGeometry(d.size*2,d.size*2),new C.ShadowMaterial());
  floor.receiveShadow=true;root.add(floor);ground=floor;
 }else{
  cam.position=V(0,d.size*.11,d.size*2.5);cam.target=V(0,0,0);
  root.position=V(0,-d.size*.28,0);
 }
 if(d.logic)bindLogic();
 else if(d.trigger==='MOUTH')script.events.onMouthOpened.add(trigger);
 else if(d.trigger==='BROWS')script.events.onBrowsRaised.add(trigger);
 else if(d.trigger==='SMILE')script.events.onSmileStarted.add(trigger);
 else script.tap.onTap.add(function(){
  if(world&&!placed){
   var h=world.hitTest(new vec2(.5,.58));if(h&&h.normal.y>.83)place(h.position);
  }else trigger();
 });
});
script.createEvent("UpdateEvent").bind(function(){
 if(!model)return;
 var dt=Math.min(.09,getDeltaTime());age+=dt;
 if(!ready){if(age<.05)return;create();}
 if(d.logic)tickLogic(dt);
 if(d.gesture){
  var now=script.hands.isGestureActive("palm_open");
  if(now&&!down)trigger();down=now;
 }
 if(d.mode==='HEAD'||d.mode==='WEAR')root.enabled=age-last<.35;
 if(world){
  ground.enabled=placed;
  if(!placed)root.worldPosition=cam.screenToWorld(new vec2(.5,.68),d.size*3.4);
 }
 if(d.action==='REVEAL'){
   if(changed){
    clock+=dt;
    if(clock>d.len)clock=d.repeat+(clock-d.len)%(d.len-d.repeat);
   }else clock=Math.max(0,Math.min(clock,d.repeat)-dt*1.45);
 }else if(d.action==='POSE')clock=Math.max(0,Math.min(d.len,clock+(changed?dt:-dt)));
 else if(d.action!=='PAUSE'||!changed)clock+=dt;
 mix+=((changed?1:0)-mix)*(1-Math.exp(-dt*7));
 var p=Math.min(1,(age-burst)/.72),jump=d.action==='JUMP'?4*p*(1-p):0;
 var y=d.mode==='HEAD'?21+d.base:(world?d.base:0);
 var walk=(world&&placed&&d.action==='JUMP')?Math.sin(clock*1.65):0;
 pivot.position=V(walk*d.size*.26,y+jump*d.size*.47,0);
 pivot.rotation=V(0,(d.action==='SPIN'?clock*42:17*Math.sin(clock*1.5))+(d.action==='JUMP'?360*(p*p*(3-2*p)):0)+(walk!==0?48*Math.cos(clock*1.65):0),0);
 if(d.logic||d.mode==='WEAR'||d.action==='POSE')pivot.rotation=V(0,0,0);
 if(d.action==='SPIN')pivot.rotation=V(0,clock*42+mix*180,0);
 for(var i=0;i<parts.length;i++){applyPose(d.nodes[i],parts[i],clock,mix);if(d.logic)applyLogic(i,parts[i]);}
});
})();
