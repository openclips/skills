// This is the complete shop shot. The lesson can enter it before local t=0
// and leave it after t=8. No branding, lesson captions or cursor in this shot.
function palette(data){
  return data.art==="ring"
    ? {wall:"#441631",wood:"#6e2541",dark:"#250d22",stripe:"#ce4365"}
    : {wall:"#401519",wood:"#762a1b",dark:"#200e14",stripe:"#b32f21"};
}

function windowLight(t,paint){
  box(-300,-300,1680,2520,0,gradient(0,-200,0,1680,paint.dark,paint.wall,paint.dark,paint.wood));
  shade(470+155*sin(.82*t),1145,826,1054,"#f276304f");
  for(const side of [-1,1])group(540,0,1,0,()=>{
    c.scale(side,1);
    box(481,-100,280,1900,0,gradient(479,0,591,0,paint.dark,paint.wood,paint.dark));
    line(482,-200,482,1640,"#edb86f87",5);
    line(499,-200,499,1640,"#fdcc8760",2);
    shape("M474 461L474 210L226 210Q467 244 474 461Z",paint.wood,"#e6af6d7a",3);
    shape("M478 345Q456 248 376 245 M471 293Q448 251 438 286Q429 314 453 304",null,"#efb56d6f",5);
  });
  const ray=169*sin(.73*t-.5);
  group(ray,0,1,.32,()=>{
    box(450,-550,166,1980,0,gradient(450,0,617,0,"#fbe4a805","#f7d8a30f","#ffd1a202"));
    box(663,-550,38,1980,0,"#ffe7d009");
  });
  for(let i=0;i<26;i++){
    const x=49+rand(i+2)*986+18*sin(.92*t+i);
    const y=1290*rand(i+501)+297+83*sin(.63*t+i*4.3);
    oval(x,y,2,2,"#ffde9b6b");
  }
}

function canopy(t,paint){
  const x=10*sin(.9*t);
  for(let i=-2;i<10;i++){
    const dye=i%2?paint.stripe:"#ffedc8";
    group(134*i+x+4,123+6*sin(2.7*t-.6*i),1,0,()=>{
      box(-69,-421,138,424,0,dye);
      oval(0,0,68,63,dye);
      box(-68,-412,136,416,0,gradient(-67,0,67,0,"#40101030","#ffe7aa19","#85240c2b"));
      box(-68,-7,136,18,0,gradient(0,-7,0,11,"#47120700","#4712075e","#fff1cc5b"));
      shape("M-63 14Q-49 55 0 55Q49 55 63 14",null,"#8a2c1361",3);
      const size=73+11*sin(t*2.15+i);
      shade(0,71,size,size*1.32,"#ffad4693");
      oval(0,64,10,11,"#fff7d4");
    });
  }
}

function counter(t,depth,paint){
  group(540+25*sin(t*.67),1349+depth,1,0,()=>{
    box(-940,-255,1880,1100,0,gradient(0,-247,0,356,paint.dark,paint.wood,"#ac5e2b"));
    for(let j=-5;j<=5;j++)line(j*112,-255,j*236,339,"#260d126b",4);
    for(let j=0;j<11;j++)line(-940,-245+j*j*5.6,940,-245+j*j*5.6,"#ffbd8545",2);
    box(-940,328,1880,476,0,gradient(0,333,0,636,paint.dark,paint.wood,paint.dark));
    box(-940,319,1880,48,0,gradient(0,319,0,367,"#e0924a","#883920","#552216",paint.dark));
    line(-940,322,940,322,"#ffcd82af",5);
    for(let i=-3;i<=3;i++)box(401*i-181,391,362,281,25,null,"#d27b4269",7);
  });
}

function shopName(data,t){
  group(540+12*sin(.84*t),323+7*sin(t*1.14),1+.018*sin(t*.86),0,()=>{
    // Allow for the inward swing of both ropes and the italic overhang.
    text(data.shop,0,-2,96,"#fff4d9",508,500,"center",true);
    line(-149,73,149,73,"#eec08e80",3);
    for(const side of [-1,1]){
      group(177*side,73,1,PI/4,()=>box(-6,-6,12,12,1,"#ffcf83"));
    }
  });
}

function signFace(data,paint,reverse,t){
  // Pressed brass on one face, enamel on the other.
  const outline="M-361 -191Q-361 -148 -425 -145L-425 145Q-361 148 -361 191L-180 191Q0 231 180 191L361 191Q361 148 425 145L425 -145Q361 -148 361 -191L180 -191Q0 -231 -180 -191Z";
  const sweep=242*sin(1.56*t);
  const enamel=gradient(-306,-180,243,205,paint.wood,paint.wall,paint.dark);
  const brass=gradient(sweep-527,-191,sweep+461,198,"#d57d24","#ffe596","#ffcc59","#e39425");
  group(0,14,1,0,()=>shape(outline,"#4c210e","#361008",8));
  shape(outline,reverse?brass:enamel,"#ffd780",8);
  group(0,0,.958,0,()=>shape(outline,null,reverse?"#823513":"#c18246",3));
  if(reverse){
    text("Last call",0,-93,88,pastryInk,510,530,"center",true);
    text(data.deal,0,56,163,paint.dark,716,846);
  }else{
    text("Only "+data.count,0,-74,151,brass,706,840);
    text(data.product+" left.",0,73,106,"#fff2d9",736,530,"center",true);
  }
  for(const side of [-1,1])oval(327*side,-154,10,10,"#753822","#ffe6a5",4);
}

function sign(data,paint,t){
  // The hanging board pivots around a horizontal spindle. When the price
  // folds up, its round back becomes the clock, then the deadline seal.
  const turn=ease(t,1.61,2.38),unfold=ease(t,3.53,4.01),close=ease(t,5.46,6.22);
  const face=cos(turn*PI);
  const swing=.068*ring(t,-.04,6.6,1.18)-.075*ring(t,2.12,6.9,1.46);
  const x=540+29*sin(t*1.05)+42*ring(t,-.22,5,1.7);
  const y=672+18*sin(t*1.4)-45*sin(PI*unfold)+14*ring(t,2.16);
  const z=.965+.032*sin(t*1.36-.2);
  const angle=swing+.018*sin(t*1.88);
  const drawClock=lift(t,3.99,4.48);
  const retract=ease(t,3.99,4.43),stack=lift(t,5.81,6.29);
  const height=Math.abs(face)*cos(PI*.5*unfold);
  const skew=.058*sin(turn*PI);
  if(stack>0){
    group(540,624+13*sin(t*.89),1+.021*sin(t*1.17),0,()=>{
      const price=lift(t,5.98,6.49);
      clip(-455,-199,910,179,()=>{
        text(data.count+" "+data.product,0,-104+162*(1-stack),99,"#fff5db",747,600,"center",true);
      });
      clip(-455,-62,910,246,()=>{
        text(data.deal,0,51+243*(1-price),166,gradient(0,-6,0,152,"#fff1b4","#ffd06d","#e6983d"),767,853);
      });
    });
  }
  if(retract<1){
    for(const side of [-1,1]){
      const hook=(side*327-154*skew)*z,tail=-154*z*height;
      const endX=x+hook*cos(angle)-tail*sin(angle),endY=mix(y+hook*sin(angle)+tail*cos(angle),-56,retract);
      line(540+side*368,-120,endX,endY,"#623317",9);
      line(537+side*368,-120,endX-3,endY,"#f4bd77",3);
      oval(endX,endY,13,13,"#d4934e","#ffd48c",4);
    }
  }
  if(drawClock<1){
    group(x,y,z,angle,()=>{
      shade(0,44,545,Math.max(39,310*height),"#0c0307b0");
      box(-418*(1-drawClock),-12,836*(1-drawClock),27,12,gradient(0,-12,0,15,"#ffc669","#9a4418","#4b1c0a"));
      if(unfold<1){
        c.transform(1,0,skew,Math.max(.002,height),0,0);
        signFace(data,paint,face<0,t);
      }
    });
  }
  if(drawClock>0){
    const left=1-(1-close)**2;
    const cx=mix(x,245,left)+8*sin(2*t);
    const cy=mix(642+13*sin(2.3*t),855,close**1.8)-12*sin(PI*close);
    const crown=.978+.049*sin(t*1.82)+.085*ring(t,4.18);
    const zClock=drawClock*mix(crown,.273,left);
    const progress=ease(t,4.16,5.27);
    group(cx,cy,zClock,0,()=>{
      shade(0,47,261,247,"#0f0605bf");
      dial(data,progress,.23+progress*1.77);
    });
    const labelX=mix(540,608,left),labelY=mix(930,855,close);
    clip(102,labelY-79,876,158,()=>{
      const enter=lift(t,4.04,4.48);
      text("Until "+data.deadline,labelX,labelY+162*(1-enter),mix(105,84,close),"#fff1d4",mix(790,541,left),760);
    });
  }
}

function shopWindow(t,data,enter=1,rotation=0,paint=palette(data)){
  const roll=sin(t*.93+.5);
  const focus=ease(t,1.18,2.67)-ease(t,3.16,4.38);
  const room=ease(t,3.4,4.45)-ease(t,5.29,6.71);
  const dolly=1+.054*sin(t*1.5-.76)+.034*focus;
  group(540,936,1+.021*roll,.009*sin(t*.89),()=>{
    c.translate(-540,-936);
    c.save();c.globalAlpha*=enter;
    windowLight(t,paint);
    counter(t,55*room,paint);
    c.restore();
    const reveal=ease(t,-.41,-.02);
    const depth=Math.abs(cos(PI*rotation))*reveal;
    group(540,558,1,0,()=>{
      c.scale(1,depth);c.translate(-540,-558);
      group(540,658,dolly,0,()=>{
        c.translate(-540,-658);
        sign(data,paint,t);
      });
      shopName(data,t);
    });
    group(0,-257*(1-reveal),1,0,()=>canopy(t,paint));
  });
}

function shopTray(t,data,carry=null,impact=.27){
  const entry=1-ease(t,-.7,.22);
  const focus=ease(t,1.18,2.67)-ease(t,3.16,4.38);
  const room=ease(t,3.4,4.45)-ease(t,5.29,6.71);
  // The tray lands as the final price appears. Continue the same pose across the export boundary.
  const rest=ease(t,5.29,6.44);
  const travel=1-.9*rest;
  const angle=travel*(-.123*cos(t*1.49)+.026*sin(t*.93+.5))+.27*entry;
  const px=540-42*travel*sin(t*1.39)-215*entry;
  const py=1271+75*room+21*focus+25*travel*sin(1.78*t)+724*entry;
  const zoom=.971+.075*travel*sin(1.71*t+.8)+.073*focus-.116*room;
  if(carry){
    const p=ease(t,-.74,-.06);
    tray(mix(carry.x,px,p),mix(carry.y,py,p),mix(carry.z,zoom,p),t,mix(carry.tilt,angle,p),data,.27);
  }else tray(px,py,zoom,t,angle,data,impact);
}

function shop(t,data){
  shopWindow(t,data);
  shopTray(t,data);
}
