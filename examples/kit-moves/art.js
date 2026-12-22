// Shared, seekable 1080 × 1920 drawing primitives for the three Kit scenes.
const TAU = 2 * Math.PI, {sin, cos, PI} = Math;
const ink = "#05060B", paper = "#F3F4F8", gold = "#F5B942", cream = "#FDE68A";
const pastryInk = "#481D11";
const clamp = p => Math.max(0, Math.min(1, p));
const ramp = (t,a,b) => clamp((t-a)/(b-a));
const lift = (t,a,b) => 1-(1-ramp(t,a,b))**3;
const ease = (t,a,b) => (p=>p*p*(3-2*p))(ramp(t,a,b));
const mix = (a,b,p) => a+(b-a)*p;
// An impulse is zero until contact. All travel is sampled, never integrated between frames.
const ring = (t,a,rate=12,brake=5) => t<=a?0:sin((t-a)*rate)*Math.exp(-brake*(t-a));
const rand = n => {const v=sin(n*17.729+3.95)*34564.427; return v-Math.floor(v)};
function group(x,y,zoom,angle,draw){
  c.save(); c.translate(x,y); c.rotate(angle); c.scale(zoom,zoom); draw(); c.restore();
}
function clip(x,y,w,h,draw){
  c.save();c.beginPath();c.rect(x,y,w,h);c.clip();draw();c.restore();
}
function gradient(x,y,X,Y,...colors){
  const g=c.createLinearGradient(x,y,X,Y);
  colors.forEach((v,i)=>g.addColorStop(i/(colors.length-1),v));
  return g;
}
function fill(tone){c.fillStyle=tone; c.fill()}
function edge(tone,size){c.strokeStyle=tone;c.lineWidth=size;c.stroke()}
function box(x,y,w,h,r,tone,border,thick=2){
  c.beginPath(); c.roundRect(x,y,w,h,r);
  if(tone)fill(tone); if(border)edge(border,thick);
}
function oval(x,y,w,h,tone,border,thick=2){
  c.beginPath();c.ellipse(x,y,w,h,0,0,TAU);
  if(tone)fill(tone);if(border)edge(border,thick);
}
function line(x,y,X,Y,tone,size=4){c.beginPath();c.moveTo(x,y);c.lineTo(X,Y);edge(tone,size)}
function shape(d,tone,border,thick=3){
  const p=new Path2D(d);
  if(tone){c.fillStyle=tone;c.fill(p)}
  if(border){c.strokeStyle=border;c.lineWidth=thick;c.stroke(p)}
}
function shade(x,y,w,h,colour){
  c.save();c.translate(x,y);c.scale(w,h);
  const g=c.createRadialGradient(0,0,0,0,0,1);
  g.addColorStop(0,colour);g.addColorStop(1,colour.slice(0,7)+"00");
  oval(0,0,1,1,g);c.restore();
}
function text(str,x,y,size,tone,width=785,weight=770,align="center",italic=false){
  c.save();c.textAlign=align;c.textBaseline="middle";
  function font(px){
    c.font=italic?"italic 400 "+px+"px Baskervville":weight+" "+px+"px Inter";
    c.letterSpacing=-(italic?.024:.038)*px+"px";
  }
  font(size);
  const px=Math.max(34,Math.min(size,size*width/c.measureText(str).width));
  font(px);c.fillStyle=tone;c.fillText(str,x,y,width);c.restore();
}
function run(draw,seconds){
  const clock={t:0},tl=window.OpenClipsTimeline.timeline({paused:true});
  function paint(){
    c.save();c.lineCap="round";c.lineJoin="round";draw(Math.max(0,Math.min(clock.t,seconds)));c.restore();
  }
  tl.fromTo(clock,{t:0},{t:seconds,duration:seconds,ease:"none",onUpdate:paint},0);
  window.__timelines=window.__timelines||{};
  window.__timelines[id]=tl;
  paint();
  Promise.all([document.fonts.load("810 100px Inter"),document.fonts.load("italic 100px Baskervville")]).then(paint);
}

// Bake the two horns first, then lay tapered, individually shaded folds across the centre.
function croissant(seed){
  function fold(d,x,y,X,Y,i){
    const path=new Path2D(d);
    shape(d,gradient(x,y,X,Y,"#ffe6a2","#ffbd4f","#e07b1e","#ab4412","#74300e"),"#712d0c",4);
    c.save();c.clip(path);
    for(let n=0;n<54;n++){
      const a=seed*81+i*61+n;
      const f=x+(rand(a)-.5)*260,g=y+rand(a+123)*245;
      const length=rand(a+71)*25;
      c.beginPath();c.moveTo(f,g);c.quadraticCurveTo(f-8,g+length*.5,f-6,g+length);
      edge(n%2?"#fff2bc88":"#62200154",1+rand(a+134)*4);
    }
    // Thin baked edges follow the contour of each layer of pastry.
    for(let j=0;j<5;j++){
      c.save();c.translate(0,j*5+2);c.strokeStyle=j%2?"#6621053c":"#fff0b844";
      c.lineWidth=j%2?2:3;c.stroke(path);c.restore();
    }
    c.restore();
  }
  for(const side of [-1,1]){
    c.save();c.scale(side,1);
    fold("M128 -8 C194 -33 266 49 241 112 C231 137 212 151 182 157 Q172 157 181 143 C203 102 169 84 123 68 Z",172,5,216,133,1);
    fold("M103 -88 Q144 -107 188 -57 C221 -21 236 5 226 27 Q197 11 173 76 Q164 96 143 90 L80 61 Z",156,-86,201,73,2);
    fold("M52 -134 C86 -147 148 -122 171 -72 Q103 -54 118 67 Q114 91 86 82 L25 48 Z",108,-131,92,75,3);
    shape("M148 -79 C129 -72 106 -27 111 37 M208 -3 Q181 14 165 59 M227 61 Q241 89 213 125",null,"#ffde8899",7);
    shape("M128 -56 Q142 -84 160 -69 M170 -51 L194 -25 M212 41 L223 56",null,"#fff9cca3",8);
    c.restore()
  }
  fold("M-106 -104 Q-88 -154 -13 -150 C48 -150 92 -143 111 -113 Q110 -95 91 -70 C73 -43 70 6 80 45 Q80 81 54 84 Q-13 70 -62 90 Q-84 88 -83 50 C-76 -2 -69 -59 -106 -104 Z",4,-154,14,87,4);
  shape("M-79 -106 Q-27 -134 56 -116 Q16 -114 -35 -92 Q-59 -83 -79 -106Z","#fff0a9aa");
  shape("M-67 -62 Q-59 12 -75 55 M84 -73 Q53 -30 61 47",null,"#ffe294a9",7);
  shape("M-72 46 Q-18 23 72 44 M-53 59 Q8 43 37 57",null,"#ffac4c8c",4);
  for(let n=0;n<36;n++){
    const a=n+seed*190;
    group((rand(a)-.5)*297,rand(a+73)*131-114,.55+rand(a+7),rand(a)*PI,()=>{
      oval(0,0,4,1.7,"#ffeeb9c9")
    })
  }
}
function donut(seed){
  const berry=seed%2;
  // Cut both rings out of the dough so the parchment shows through the centre.
  function ring(y,w,h,rx,ry,tone){
    c.beginPath();c.ellipse(0,y,w,h,0,0,TAU);c.moveTo(rx,y);
    c.ellipse(0,y,rx,ry,0,0,TAU,true);fill(tone);
  }
  ring(14,193,163,43,32,gradient(-20,-166,0,177,"#993611","#87300c","#e68d29","#ffcb69","#9f4215"));
  ring(0,196,158,49,40,gradient(0,-130,45,136,"#e27c20","#b74b19","#f3ad45"));
  const glaze=berry?["#ffd3de","#ff94a5","#e66181","#aa3453"]:["#c87d59","#873c25","#552010","#3a1007"];
  for(let k=1;k>=0;k--){
    c.beginPath();
    for(let i=0;i<=128;i++){
      const a=TAU*i/128,r=1+.013*sin(7*a+seed)+.017*cos(13*a);
      const drip=27*Math.max(0,sin(9*a+seed))**10*Math.max(0,sin(a));
      c.lineTo(192*r*cos(a),-16+147*r*sin(a)+drip+10*k);
    }
    c.closePath();c.moveTo(58,-12);c.ellipse(0,-12,58,47,0,0,TAU,true);
    fill(k?glaze[3]:gradient(-16,-165,67,139,...glaze));
  }
  shape("M-154 -84 Q-113 -147 -28 -146 M-167 -58L-170 -49 M76 9Q54 53 -10 48",null,"#fff0d881",8);
  for(let j=0;j<59;j++){
    const n=seed*500+j,a=TAU*rand(n),r=.43+.48*rand(n+280);
    group(184*r*cos(a),-20+142*r*sin(a),.7+.5*rand(n+34),PI*rand(n+2),()=>{
      box(-10,-2,22,10,5,"#42101d5a");
      box(-11,-4,22,9,4,["#ffde7f","#fff2e2","#fb604e","#ccb6ff"][j%4]);
      line(-7,-2,-1,-2,"#ffffff99",2);
    });
  }
}
function parcel(){
  shape("M-117 -147L120 -147L149 145L-143 145Z",
        gradient(-135,-12,148,0,"#a76629","#ffdf9e","#edb76c","#cc7834"));
  shape("M114 -147L149 145L101 145Z","#ac552e");
  box(-130,-163,260,42,6,gradient(0,-161,0,-122,"#ffda91","#d38844"));
  line(-125,-121,122,-121,"#9d4f29",5);
  box(-13,-163,26,308,3,"#8b3430");
  oval(0,-4,68,68,"#fff0cc",pastryInk,3);
  shape("M0 32 Q-50 -19 -41 -43 Q-10 -33 0 13 Q10 -30 43 -43 Q52 -11 0 32Z","#9c4a1c");
}

// The base, pastry and loose flakes carry different amounts of momentum.
// Keep a sharp drawing at every size, including the initial close-up.
function tray(x,y,z,t,tilt,data,impact){
  const count=data.count,cols=count===1?1:count<=4?2:3,rows=Math.ceil(count/cols);
  const pastry=data.art==="crescent"?croissant:data.art==="ring"?donut:parcel;
  const lean=ring(t,impact,9,4);
  group(x,y+16*lean,z,tilt+.04*lean,()=>{
    shade(0,170,740,465,"#070202f5");
    box(-485,-271,970,603,65,gradient(-466,0,466,0,"#6f2c15","#ffce70","#944518","#572313","#eca450","#753512"),"#331610",5);
    box(-485,-304,970,598,64,gradient(-435,-294,435,290,"#fff3b0","#c8792c","#ffde95","#974012"),"#ffda8c",4);
    box(-466,-285,932,560,50,null,"#ffedaa",3);
    box(-457,-277,914,543,47,gradient(-20,-260,-20,230,"#6c3512","#ffe1a2","#e7a966"));
    group(3*lean,-5,1,-.028+.014*lean,()=>{
      box(-437,-254,874,518,11,gradient(81,-247,-22,269,"#fffae5","#fdecc4","#edbb73"),"#dbac74");
      shape("M-435 -250L-404 -208L-436 193Z M436 261L410 210L364 261Z","#ce92545c");
      line(-432,-247,-409,-202,"#fffdea",4);
      for(let j=0;j<76;j++){
        const a=rand(j)*840-420,b=rand(j+336)*482-241;
        oval(a,b,rand(j+88)*4+1,rand(j+203)*3+1,j%2?"#9c4f188c":"#cb782aa0");
      }
    });
    for(let i=0;i<count;i++){
      const row=Math.floor(i/cols),n=Math.min(cols,count-row*cols);
      const px=(i%cols-(n-1)/2)*843/cols,py=(row-(rows-1)/2)*237-8;
      const size=cols===1?1.35:cols===2?(rows===1?.82:count===3?.746:.66):.54;
      const seat=impact+i*.058,hop=sin(PI*ramp(t,seat-.31,seat))**2;
      const bounce=ring(t,seat,22,9),squash=1-.115*bounce+.045*hop;
      const angle=.12*sin(11*i+5)+.12*hop*(i%2?1:-1)+.08*bounce;
      c.save();c.globalAlpha*=1-.45*hop;
      shade(px+13,py+32,270*size,167*size,"#6a310fdc");
      c.restore();
      group(px+18*lean+12*bounce,py-64*hop+20*bounce,size*(.974+.04*rand(i+17)),angle,()=>{
        c.scale(1/Math.sqrt(squash),squash);pastry(i+1);
      });
    }
    for(let n=0;n<29;n++){
      const start=impact+rand(n+38)*.24,p=lift(t,start,start+.45+rand(n)*.44);
      const x=(rand(n+141)-.5)*746+47*p, y=171+rand(n+67)*56-78*sin(p*PI);
      group(x,y,.35+rand(n+15),rand(n)*PI+4*p,()=>shape("M-6 0L2 -6L9 2L1 6Z","#b76920"));
    }
    // A strip of window light catches the turned edge as the tray passes.
    const glint=380*sin(t*1.72);
    line(glint-60,-295,glint+60,-295,gradient(glint-60,0,glint+60,0,"#fff8c200","#fffde8","#fff8c200"),6);
  });
}

function dial(data,progress,second){
  const minute=data.minute-data.minutes*(1-progress);
  oval(0,11,204,204,"#532010");
  oval(0,0,204,204,gradient(-155,-167,180,198,"#fff2af","#c47723","#ffda79","#693218"),"#ffe19f",4);
  oval(0,0,184,184,gradient(-120,-160,13,161,"#fffbeb","#fde3ab"),"#512417",7);
  for(let i=0;i<60;i++)group(0,0,1,i*TAU/60,()=>line(0,-162,0,i%5?-153:-139,pastryInk,i%5?3:7));
  group(0,0,1,TAU*(data.hour+minute/60)/12,()=>line(0,18,0,-96,pastryInk,17));
  group(0,0,1,TAU*minute/60,()=>line(0,27,0,-126,pastryInk,10));
  group(0,0,1,TAU*second,()=>line(0,35,0,-146,"#ce342a",5));
  oval(0,0,15,15,gold,pastryInk,6);
  shape("M-153 -75Q-65 -190 75 -149L-133 -32Z","#ffffff33");
}
