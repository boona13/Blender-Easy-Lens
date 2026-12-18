// Eye space, +Z looking back toward the viewer. All BRDF terms are scene linear.
float sat(float a){return clamp(a,0.0,1.0);}
vec3 unitSafe(vec3 x){return x*inversesqrt(max(1.e-16,dot(x,x)));}
vec3 perturb(vec3 n,vec2 uv,vec3 texel,float amount){
    vec3 dx=dFdx(eyePoint),dy=dFdy(eyePoint);
    vec2 du=dFdx(uv),dv=dFdy(uv);
    float signUV=sign(du.x*dv.y-du.y*dv.x);
    vec3 tangentX=signUV*(dx*dv.y-dy*du.y);
    vec3 tangentY=signUV*(dy*du.x-dx*dv.x);
    if(dot(tangentX,tangentX)<1.e-12||dot(tangentY,tangentY)<1.e-12)return n;
    vec3 t=unitSafe(tangentX-n*dot(tangentX,n));
    vec3 b=unitSafe(cross(n,t));
    b*=sign(dot(b,tangentY));
    vec3 v=texel*2.0-1.0;
    return unitSafe(n*mix(1.0,v.z,sat(amount))+amount*(t*v.x+b*v.y));
}
vec3 fresnel(vec3 f0,float r){
    float a=1.0-sat(r);return f0+(1.0-f0)*(a*a*a*a*a);
}
float ggx(float r,float hn,float nv,float nl){
    float a=r*r;float aa=a*a;
    float denominator=hn*hn*(aa-1.0)+1.0;
    float D=aa/(3.14159265*max(1.e-10,denominator*denominator));
    float visL=nv*sqrt(aa+(1.0-aa)*nl*nl);
    float visV=nl*sqrt(aa+(1.0-aa)*nv*nv);
    return 0.5*D/max(1.e-6,visL+visV);
}
vec2 panorama(vec3 dir){
    return vec2(fract(0.5+atan(dir.x,-dir.z)*0.15915494+lightProp.d[3].w),0.5+asin(clamp(dir.y,-1.,1.))*0.31830989);
}
vec3 environment(vec3 dir,float spread){
    if(lightProp.d[1].w<0.5){
        float y=dir.y;
        vec3 sky=mix(lightProp.d[2].rgb,lightProp.d[1].rgb,smoothstep(-0.36-spread,0.33+spread,y));
        // A broad studio strip and a cool bounce, blurred as the finish roughens.
        float w=0.045+spread*0.45;
        float s=1.0-smoothstep(0.03,w+0.03,abs(dir.y-0.45*dir.x-0.18));
        return sky+lightProp.d[3].rgb*s*(1.0-spread);
    }
    vec3 t=unitSafe(cross(dir,abs(dir.y)<.99?vec3(0.,1.,0.):vec3(1.,0.,0.)));
    vec3 b=cross(dir,t);
    vec3 env=texture(envTex,panorama(dir)).rgb*2.0;
    for(int i=0;i<8;i++){
        float theta=2.39996323*float(i);
        vec3 q=dir+spread*sqrt(float(i)+0.5)*0.58*(cos(theta)*t+sin(theta)*b);
        env+=texture(envTex,panorama(unitSafe(q))).rgb;
    }
    return env*.1*lightProp.d[1].rgb;
}
vec3 hueTurn(vec3 c,float amount){
    float L=min(c.x,min(c.y,c.z)),H=max(c.x,max(c.y,c.z));
    float span=H-L;
    if(span<.00001)return c;
    vec3 k=(c-L)/span;
    float h=c.r==H?k.g-k.b:(c.g==H?2.+k.b-k.r:4.+k.r-k.g);
    vec3 wave=abs(fract(h/6.+amount+vec3(0.,2./3.,1./3.))*6.-3.);
    return L+span*clamp(wave-1.,0.,1.);
}
void main(){
    vec3 V=unitSafe(-eyePoint);vec3 N=unitSafe(eyeNormal);
    if(dot(N,V)<0.)N=-N;
    vec3 baseColor=vec3(.5),emissive=vec3(0.);
    float opacity=1.,metalness=0.,rough=.5,eta=1.5,coat=0.,coatRough=.03,specularPower=.5;
    bool luminous=false;
    // MATERIAL
    if(matProp.p[80].x>0.5){baseColor=baseColor.grb;emissive=emissive.grb;}
    if(abs(matProp.p[80].y)>.00001){
        baseColor=hueTurn(baseColor,matProp.p[80].y);
        emissive=hueTurn(emissive,matProp.p[80].y);
    }
    opacity*=matProp.p[80].z;
    emissive*=matProp.p[80].w;
    opacity=sat(opacity);rough=clamp(rough,0.048,1.0);metalness=sat(metalness);
    int diagnostic=int(lightProp.d[0].w);
    if(diagnostic==3){frag=vec4(vec3(opacity),1.);return;}
    if(lightProp.d[2].w>=0.0)opacity=step(lightProp.d[2].w,opacity);
    if(opacity<=.0001)discard;
    vec3 color=baseColor;
    if(diagnostic==0&&!luminous){
        float nv=max(dot(N,V),.001);
        float f=(eta-1.0)/max(eta+1.0,.001);
        vec3 f0=mix(vec3(clamp(2.*specularPower*f*f,0.,1.)),baseColor,metalness);
        vec3 diffuseColor=(1.-metalness)*baseColor;
        vec3 R=reflect(-V,N);
        vec3 ambF=f0+(max(vec3(1.-rough),f0)-f0)*pow(1.-nv,5.);
        vec3 bounce=environment(N,1.0)*diffuseColor*(1.-ambF);
        vec3 glossy=environment(R,rough*rough)*ambF*(1.-.53*rough);
        color=lightProp.d[0].y*(bounce+glossy);
        if(coat>0.0)color+=coat*.05*lightProp.d[0].y*environment(R,coatRough*coatRough);
        for(int i=0;i<6;i++){
            if(i>=int(lightProp.d[0].z))break;
            vec4 origin=lightProp.d[4+i*3];
            vec4 energy=lightProp.d[5+i*3];
            vec4 aim=lightProp.d[6+i*3];
            vec3 vl=origin.xyz-eyePoint*origin.w;
            vec3 L=unitSafe(vl);
            float nl=sat(dot(N,L));
            if(nl<=0.)continue;
            float att=1.0;
            if(origin.w>0.5){
                att=1./max(dot(vl,vl),max(1.0,energy.w*energy.w));
                if(aim.w> -1.)att*=smoothstep(aim.w,min(1.,aim.w+.08),dot(-L,aim.xyz));
            }
            vec3 H=unitSafe(V+L);
            float hn=sat(dot(N,H));
            float hv=sat(dot(H,V));
            vec3 F=fresnel(f0,hv);
            float sizeTerm=origin.w>0.5?min(.65,energy.w/max(1.,length(vl))):energy.w;
            float spec=ggx(min(1.0,sqrt(rough*rough+sizeTerm)),hn,nv,nl);
            vec3 brdf=diffuseColor*(1.-F)*.31830989+spec*F;
            if(coat>0.0){
                vec3 fc=coat*fresnel(vec3(.04),hv);
                brdf=brdf*(1.-fc)+fc*ggx(clamp(sqrt(coatRough*coatRough+sizeTerm),.05,1.),hn,nv,nl);
            }
            color+=brdf*energy.rgb*nl*att;
        }
    }
    if(diagnostic==0)color=(color+emissive)*lightProp.d[0].x;
    if(diagnostic==2)color=vec3(fract(fUV0),.03);
    if(diagnostic==4)color=0.5+0.5*N;
    if(diagnostic==5)color=vec3(rough);
    if(diagnostic==6)color=vec3(metalness);
    if(diagnostic==7)color=emissive;
    frag=vec4(max(color,vec3(0.))*opacity,opacity);
}
