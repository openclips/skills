"""The page of the preview: a player with notes and a short form. A person plays the film, stops, writes what should
change at that second, and can change or take away what they wrote. In the form they change simple things themselves,
scene by scene: words, photos, colours, and how long a scene lasts (`core/changes.py`). A click on words in the picture
opens their field, and a field shows its words in the picture. It is no editor: there is no timeline and there are no tracks.
One button is the end of it, *Make my film*. The server says whether the finished film can be made from here, and the page
only shows how far it is, and offers the file then. What is filled in and not in the film yet is said beside the button
(`offers`). A press takes it in first and then makes the film, and a finished film that lacks it is not offered meanwhile.

The film itself stands in a frame (`video_engine.stage_preview`), at its own size and drawn smaller. A scene in it may
hold any script, so the frame is a box without an origin: it can read nothing here, open nothing and lead the tab
nowhere. A script in it could still take the keyboard and hear what is typed, so a film that does it again and again
is closed. The two only send messages, and the page believes three of them: the film is `ready`, its clips are `there`, and
it `found` words at a place in the picture. Such a place names a field by its number, and one that this page does not have
is nothing. The worst that a film can do with it is to open another of these fields. The page plays the sound and has the clock, so every second of a note is
its own. The sound is decoded before it is played: that clock is steady from its first moment, where the one of a
sound element runs ahead at each start. It asks only the little server that shows it (`adapters/preview_server.py`), and sets every word that a person
typed as text, never as markup. The look is the storyboard's.

A jump while the film plays stops it, waits until each clip stands on its new frame, and goes on. So a drag along
the line is silent, and picture and sound start together. What a clip is still behind, the engine's player closes
within a few seconds, by playing it a little faster.

What is typed and not saved yet stays with its second in the browser's own store of this tab, through a new film and
another size. So does what is filled in, and a field that the agent has changed meanwhile says so."""
from __future__ import annotations

import base64
import hashlib
import json
from html import escape

from adapters import preview_server
from core.storyboard import LOOK

_CSS = LOOK + """
:root{--wide:calc((100dvh - var(--rest))*var(--ratio));--rest:124px}
@supports(width:round(down,1px,1px)){:root{--wide:round(down,calc((100dvh - var(--rest))*var(--ratio)),2px)}}   /* half a pixel at the edge of the film is a dark line */
main{display:grid;grid-template:"show head" auto "show say" 1fr/minmax(0,var(--wide)) minmax(300px,400px);gap:0 36px;justify-content:center;max-width:1500px;margin:0 auto;padding:20px}
.show{grid-area:show;position:sticky;top:20px;align-self:start;min-width:0}
.head{grid-area:head}.say{grid-area:say;min-width:0}
.name{margin:0 0 14px;font-weight:700;letter-spacing:-.01em}
h1{font-size:clamp(26px,2.6vw,34px);line-height:1.12;letter-spacing:-.02em;margin:0 0 10px;text-wrap:balance}
.lead{margin:0 0 8px;font-size:18px}
.facts{color:var(--soft);margin:0 0 20px;font-size:16px;overflow-wrap:anywhere}
.film{position:relative;width:min(100%,var(--wide));aspect-ratio:var(--ratio);margin:0 auto;background:var(--line);clip-path:inset(0 round 14px)}
.film iframe{position:absolute;left:0;top:0;border:0;transform-origin:0 0;pointer-events:none}
#cover{position:absolute;inset:0;width:100%;height:100%;border:0;border-radius:14px;background:none;color:#fff;font:inherit;cursor:pointer;display:grid;align-items:center;justify-items:center;padding:20px}
#cover span{background:rgba(0,0,0,.72);border-radius:999px;padding:10px 20px;text-wrap:balance}
#cover span.play{padding:0;width:84px;height:84px;display:grid;align-items:center;justify-items:center}
#cover span:empty{display:none}
#spots{position:absolute;inset:0;pointer-events:none}
.spot{position:absolute;padding:0;border:0;border-radius:8px;background:none;cursor:pointer;pointer-events:auto;touch-action:manipulation}
.spot:hover,.spot.on{outline:2px solid #fff;box-shadow:0 0 0 3px #17181b,inset 0 0 0 1px #17181b}
@media(hover:none){.spot:not(.on){background:repeating-linear-gradient(90deg,#fff 0 4px,#17181b 4px 8px) bottom/100% 2px no-repeat;border-radius:0;outline:0;box-shadow:none}}   /* a finger does not hover, so a line shows what can be tapped */
.controls{display:grid;grid-template-columns:auto minmax(0,1fr) auto;gap:14px;align-items:center;margin-top:12px}
#play{width:52px;height:52px;border:0;border-radius:50%;background:var(--ink);color:var(--ground);display:grid;align-items:center;justify-items:center;cursor:pointer;padding:0}
svg{width:22px;height:22px;fill:currentColor;display:block}
#clock{font-variant-numeric:tabular-nums;font-weight:600;font-size:18px;white-space:nowrap}
#clock i{font-style:normal;font-weight:400;color:var(--soft);font-size:16px}
.line{position:relative;height:44px;display:flex;align-items:center}
#bar{width:100%;height:44px;margin:0;accent-color:var(--hot);cursor:pointer}
.marks{position:absolute;left:8px;right:8px;top:0;height:10px;pointer-events:none}
.marks i{position:absolute;width:10px;height:10px;margin-left:-5px;border-radius:50%;background:var(--hot)}
.marks i.done{background:none;border:2px solid var(--soft)}
nav{display:flex;flex-wrap:wrap;gap:8px;margin:0 0 18px}
nav a{color:var(--ink);text-decoration:none;border:1px solid var(--line);border-radius:999px;padding:9px 16px;font-size:16px}
nav a[aria-current]{background:var(--ink);color:var(--ground);border-color:var(--ink)}
form{background:var(--card);border:1px solid var(--line);border-radius:16px;padding:14px 16px 16px;display:grid;gap:10px}
label{font-weight:600}label b{color:var(--hot);font-variant-numeric:tabular-nums}
textarea{width:100%;min-height:62px;padding:10px 12px;border:1px solid var(--line);border-radius:10px;background:var(--ground);color:var(--ink);font:inherit;resize:vertical;field-sizing:content}
.do{font:inherit;font-weight:600;border:0;border-radius:999px;padding:11px 22px;background:var(--hot);color:var(--hot-ink);cursor:pointer;justify-self:start}
.do.second{background:none;color:var(--ink);box-shadow:inset 0 0 0 1px var(--ink)}
.do:disabled{background:var(--line);color:var(--soft);cursor:default}
.soft{font:inherit;font-size:16px;border:0;background:none;color:var(--soft);text-decoration:underline;text-underline-offset:3px;cursor:pointer;padding:10px 12px 10px 0}
.soft:hover{color:var(--ink)}
:focus-visible{outline:2px solid var(--hot);outline-offset:2px}
#news{margin:14px 0 0;min-height:1.5em;outline:none}#news.bad{color:var(--hot);font-weight:600}
#fresh{background:var(--card);border:2px solid var(--hot);border-radius:16px;padding:14px 16px;margin:0 0 16px;display:flex;flex-wrap:wrap;gap:10px 16px;align-items:center;justify-content:space-between}
[hidden]{display:none!important}
ol{list-style:none;margin:6px 0 0;padding:0}
li{border-top:1px solid var(--line);padding:12px 0 6px;display:grid;grid-template-columns:auto minmax(0,1fr);gap:0 14px}
li .at{font:inherit;font-weight:700;font-variant-numeric:tabular-nums;color:var(--hot);border:0;background:none;padding:10px 0;margin:-10px 0;text-align:left;cursor:pointer;text-decoration:underline;text-underline-offset:3px;align-self:start}
li p{margin:0;white-space:pre-wrap;overflow-wrap:anywhere}
li.done p{color:var(--soft)}li em{font-style:normal;font-weight:600}
li div{grid-column:2}li form{padding:0;border:0;background:none}
.keys{color:var(--soft);font-size:15px;margin:18px 0 0}
.tabs{display:grid;grid-template-columns:1fr 1fr;gap:4px;margin:0 0 18px;padding:4px;border-radius:999px;background:color-mix(in srgb,var(--ink) 8%,transparent)}
.tabs button{font:inherit;font-weight:600;border:0;border-radius:999px;padding:9px 12px;background:none;color:var(--soft);cursor:pointer}
.tabs [aria-selected=true]{background:var(--card);color:var(--ink);box-shadow:0 1px 3px rgba(0,0,0,.12)}
#fill{background:none;border:0;padding:0;gap:0}
.intro{margin:0 0 16px}
.field{border-top:1px solid var(--line);padding:16px 0 18px;display:grid;gap:8px;min-width:0}
.field label,.field legend{font-weight:600;line-height:1.35;padding:0}
.field input[type=text],.field input[type=number]{width:100%;min-width:0;padding:10px 12px;border:1px solid var(--line);border-radius:10px;background:var(--card);color:var(--ink);font:inherit}
.field textarea{background:var(--card);min-height:0;resize:none;overflow:hidden}.field textarea:not([rows="1"]){overflow:auto;resize:vertical}
.field ::placeholder{color:var(--soft);opacity:1}
.hint{display:flex;justify-content:space-between;gap:12px;color:var(--soft);font-size:15px;line-height:1.35}
.hint b{font-weight:400;font-variant-numeric:tabular-nums;white-space:nowrap;margin-left:auto}.hint:has(>:first-child:empty):has(>[hidden]),.hint:empty{display:none}.hint b.over{color:var(--hot);font-weight:600}
.why{margin:0;color:var(--hot);font-weight:600;line-height:1.35}.why:empty{display:none}
.field.wrong input[type=text],.field.wrong input[type=number],.field.wrong textarea,.field.wrong .picture{border-color:var(--hot);outline:1px solid var(--hot)}
.colour{display:grid;grid-template-columns:56px minmax(0,1fr);gap:10px}
.colour input[type=color]{width:56px;height:100%;min-height:46px;padding:4px;border:1px solid var(--line);border-radius:10px;background:var(--card);cursor:pointer}
.patches{display:flex;flex-wrap:wrap;gap:8px}.patch{width:36px;height:36px;padding:0;border:1px solid color-mix(in srgb,var(--ink) 25%,transparent);border-radius:50%;cursor:pointer}
.patch[aria-pressed=true]{outline:2px solid var(--ink);outline-offset:2px}.patch:focus-visible{outline:2px solid var(--hot);outline-offset:2px}
.pick{display:flex;flex-wrap:wrap;gap:12px 16px;align-items:center}
.picture{position:relative;display:block;padding:0;border:1px solid var(--line);border-radius:12px;overflow:hidden;background:var(--card);font:inherit;line-height:0;touch-action:manipulation}
button.picture{cursor:crosshair}.picture img{display:block;max-width:100%;max-height:190px}.picture.logo{padding:12px;background:#8f8f8f}.picture.logo img{max-height:64px}
.picture i{position:absolute;width:26px;height:26px;margin:-13px 0 0 -13px;border:3px solid #fff;border-radius:50%;background:var(--hot);box-shadow:0 0 0 2px rgba(0,0,0,.45);pointer-events:none}
.field .choose{position:relative;display:inline-block;border:1px solid var(--ink);border-radius:999px;padding:9px 18px;font-weight:600;cursor:pointer}
.choose input{position:absolute;inset:0;width:100%;height:100%;opacity:0;cursor:pointer}.choose:focus-within{outline:2px solid var(--hot);outline-offset:2px}
.out{display:flex;gap:8px;align-items:center;font-weight:400!important}
.steps{display:grid;grid-template-columns:repeat(3,1fr);gap:8px;border:0;margin:0;padding:0;min-width:0}
.field .steps label{position:relative;border:1px solid var(--line);border-radius:10px;padding:10px 6px;text-align:center;font-weight:400;cursor:pointer;background:var(--card)}
.steps input{position:absolute;opacity:0}.steps label:has(:checked){border-color:var(--ink);box-shadow:inset 0 0 0 1px var(--ink);font-weight:600}.steps label:focus-within{outline:2px solid var(--hot);outline-offset:2px}
.field .at{font:inherit;font-weight:700;font-variant-numeric:tabular-nums;color:var(--hot);border:0;background:none;padding:0;cursor:pointer;text-decoration:underline;text-underline-offset:3px}
.agent li{display:list-item;border:0;padding:0}
.agent{border-top:1px solid var(--line);padding:16px 0 4px;color:var(--soft);font-size:16px}.agent p{margin:0;font-weight:600;color:var(--ink)}.agent ul{margin:4px 0 14px;padding:0 0 0 20px}
.scene{border-top:1px solid var(--line);padding:16px 0 4px}.scene .field{border:0;padding:0 0 16px}
.scene>.top{border:0;padding:0 0 14px;display:flex;flex-wrap:wrap;gap:8px 12px;align-items:center;justify-content:space-between}
.scene h2{margin:0;font-size:17px;line-height:1.35}.scene h2 button{font:inherit;color:inherit;border:0;background:none;padding:6px 0;margin:-6px 0;cursor:pointer;text-align:left}
.scene h2 span{font-weight:400;color:var(--soft);font-variant-numeric:tabular-nums;margin-left:8px}.scene h2 button:hover span,.scene.here h2 span{color:var(--hot)}
.pace{display:flex;align-items:center;gap:4px}.pace b{min-width:56px;text-align:center;font-weight:600;font-variant-numeric:tabular-nums}.pace b.new{color:var(--hot)}
.pace button{font:inherit;font-size:16px;border:1px solid var(--line);border-radius:999px;background:var(--card);color:var(--ink);padding:7px 12px;cursor:pointer}
.pace button:hover:enabled{border-color:var(--ink)}.pace button:disabled{background:none;color:var(--soft);opacity:.55;cursor:default}
.scene .why{flex-basis:100%}
html{scroll-padding-bottom:150px}
.go{position:sticky;bottom:0;margin:0 -4px;background:var(--ground);border-top:1px solid var(--line);padding:14px 4px;display:flex;flex-wrap:wrap;gap:6px 20px;align-items:center;z-index:1}
.go:not(:has(>button:not([hidden]),#film:not([hidden]),#said:not(:empty))){display:none}.turn{margin:0;border-top:1px solid var(--line);padding:16px 0}
#film{display:contents}#film p{margin:0;flex-basis:100%}#film .row{display:flex;flex-wrap:wrap;gap:6px 20px;align-items:center}#film .row:not(:nth-child(2)){flex-basis:100%}#film a.do{text-decoration:none}#film b{font-variant-numeric:tabular-nums}#film .bad{color:var(--hot);font-weight:600}
.go .soft{padding:10px 0}.go .soft:disabled{color:var(--soft);opacity:.55;text-decoration:none;cursor:default}
#said{flex-basis:100%;margin:0;line-height:1.4;outline:none}#said:empty{display:none}#said.bad{color:var(--hot);font-weight:600}
@media(max-width:NARROW){main{grid-template:"head" auto "show" auto "say" auto/minmax(0,1fr);padding:14px 16px 40px}
.show{position:static}:root{--rest:400px}.name{margin:0 0 4px;font-size:15px}h1{font-size:23px;margin-bottom:4px}.lead{font-size:16px;line-height:1.4;margin-bottom:12px}
.controls{gap:10px;margin:8px 0 12px}.facts{margin:16px 0 0}.keys{display:none}.say{display:flex;flex-direction:column}.say .facts{order:9}.tabs{margin-bottom:12px}}
@media(max-width:NARROW) and (min-height:500px){.film{min-width:min(100%,calc(240px*var(--ratio)))}}
"""

_JS = """
const $=s=>document.querySelector(s),told=JSON.parse($('#told').textContent),film=told.film,end=film.duration_s,fps=film.fps,last=end-1/fps;
const frame=document.createElement('iframe'),box=$('.film'),cover=$('#cover'),play=$('#play'),bar=$('#bar'),face=$('#clock'),when=$('#when'),field=$('#text'),save=$('#save'),news=$('#news'),list=$('#notes'),marks=$('.marks'),fresh=$('#fresh');
const GONE='The preview has stopped. Ask your agent to open it again. What you wrote stays here.';
const PLAY='<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M7 4.5v15a1 1 0 0 0 1.5.86l12.5-7.5a1 1 0 0 0 0-1.72L8.5 3.64A1 1 0 0 0 7 4.5z"/></svg>',STOP='<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6 4h4.5v16H6zM13.5 4H18v16h-4.5z"/></svg>';
let notes=told.notes,of=told.made,finished=told.finished,wishes=0,taking=0,editing=null,pin=0,seen='',away=false,ready=false,making=false;
const time=t=>{const n=Math.max(0,Math.floor(t*10+1e-6));return Math.floor(n/600)+':'+String(Math.floor(n/10)%60).padStart(2,'0')+'.'+n%10};
const make=(tag,cls,text)=>{const e=document.createElement(tag);if(cls)e.className=cls;if(text!=null)e.textContent=text;return e};
const button=(cls,text,then)=>{const b=make('button',cls,text);b.type='button';b.addEventListener('click',then);return b};
const say=(text,bad,...more)=>{news.className=bad?'bad':'';news.replaceChildren(text,...more)};
const kept=(name,v)=>{const key=location.pathname+name;try{if(v===undefined)return JSON.parse(sessionStorage.getItem(key));if(v)sessionStorage.setItem(key,JSON.stringify(v));else sessionStorage.removeItem(key)}catch{return null}};

const fit=()=>{const k=box.clientWidth/film.width;frame.style.transform='scale('+k+')'};
for(const [k,v] of Object.entries({sandbox:'allow-scripts',title:'The film',tabindex:'-1',inert:'',scrolling:'no',src:film.src}))frame.setAttribute(k,v);   // made here: Firefox opens one of the page itself at its old address again
frame.style.width=film.width+'px';frame.style.height=film.height+'px';box.prepend(frame);new ResizeObserver(fit).observe(box);fit();

let on=false,at=0,since=0,asked=0,soon=0,beat=0,ahead=[],sound=null,out=null,source=null;
const loaded=film.sound?fetch(film.sound).then(r=>r.arrayBuffer()).then(b=>new OfflineAudioContext(2,1,48000).decodeAudioData(b)).then(b=>{sound=b},()=>say('The sound of the film cannot be played in this browser.',true)):Promise.resolve();
const tell=m=>frame.contentWindow&&frame.contentWindow.postMessage({openclips:m},'*');
const whole=t=>Math.floor(Math.min(Math.max(t,0),last)*fps+1e-3)/fps;
const ticks=()=>(sound?out.currentTime-(out.outputLatency||0):performance.now()/1000)-since;
const clock=()=>{if(!on)return at;const t=ticks(),now=performance.now()/1000;if(t<=0)return at;ahead.push(t-now);if(ahead.length>8)ahead.shift();return Math.min(at+now+Math.max(...ahead),end)};
const stand=t=>{on=false;at=t;ahead=[];clearTimeout(beat);lay([]);if(source){source.stop();source=null}tell({do:'stand',at:Math.min(t,last),n:++asked})};
const follow=n=>{if(!on)return;const moves=ticks()>0;if(moves)tell({do:'go',at:clock(),when:Date.now()});else if(n===300)say('Your browser holds the sound back. Press play once more.',true);beat=setTimeout(follow,!moves?5:n<309?120:1000,moves?Math.max(n,300)+1:n+1)};
const start=()=>{on=true;ahead=[];lay([]);if(sound){out=out||new AudioContext();out.resume();source=out.createBufferSource();source.buffer=sound;source.connect(out.destination);source.start(0,at);since=out.currentTime}else since=performance.now()/1000;follow(0)};
const bare=()=>{const c=cover.firstElementChild;c.replaceChildren();c.className=''};     // the big sign goes when somebody has begun: words stand under it
const jump=t=>{if(!ready)return;bare();const going=on||soon;stand(whole(t));clearTimeout(soon);soon=going?setTimeout(go_on,1500):0};
const go_on=()=>{soon=0;start()};
// Words that stand in the picture and that a field changes: a button lies over each. What the film says of them is a guess of a stranger.
const spots=$('#spots'),fields=told.form?told.form.fields:[],seen_in=id=>{const s=fields.find(f=>f.takes==='longer'&&f.host&&f.in[0]===id);return s?s.host:id},sought=fields.map((f,n)=>({n,beats:[...new Set((f.in||[]).map(seen_in))],lines:f.takes==='lines'?f.now:f.takes==='words'||f.takes==='number'?[String(f.now)]:[]})).filter(w=>w.beats.length&&w.lines.length);
// What a scene draws itself has no words to find: the film's plan says where it stands while its screen is at rest.
const placed=t=>fields.flatMap((f,n)=>(f.places||[]).filter(([id])=>fields.some(s=>s.takes==='longer'&&s.rests&&s.in[0]===id&&t>=s.rests[0]-.05&&t<=s.rests[1]+.05)).map(([,...box])=>[n,...box]));
let reveal=null,lit=-1;
const light=n=>{lit=n;for(const s of spots.children)s.classList.toggle('on',Number(s.dataset.n)===n)};
const lay=found=>{const k=box.clientWidth/film.width,put=[];for(const one of found){if(!Array.isArray(one)||one.length!==5||!one.every(Number.isFinite))continue;
const [n,x,y,w,h]=one,f=fields[n]&&fields[n].takes!=='longer'&&(fields[n].in||[]).length&&fields[n];if(!f||w<=0||h<=0)continue;const p=6/k,q=Math.max(p,(30/k-h)/2),beside=o=>o!==one&&Array.isArray(o)&&o[1]<x+w&&o[1]+o[3]>x,over=found.filter(o=>beside(o)&&o[2]+o[4]/2<y).map(o=>(o[2]+o[4]+y)/2),under=found.filter(o=>beside(o)&&o[2]>y+h/2).map(o=>(o[2]+y+h)/2);   // lines that stand close share the room between them
const l=Math.max(0,x-p),t=Math.max(0,y-q,...over),r=Math.min(film.width,x+w+p),b=Math.min(film.height,y+h+q,...under);if(!(r-l>4&&b-t>4))continue;
const s=button('spot','',()=>reveal&&reveal(n));s.tabIndex=-1;s.dataset.n=n;s.title=f.ask;Object.assign(s.style,{left:l/film.width*100+'%',top:t/film.height*100+'%',width:(r-l)/film.width*100+'%',height:(b-t)/film.height*100+'%'});put.push(s)}spots.replaceChildren(...put);light(lit)};
const go=()=>{if(!ready)return;if(soon){clearTimeout(soon);soon=0}else if(on)stand(whole(clock()));else{bare();say_count();if(at>last-1e-3){on=true;jump(0)}else start()}};
const show=()=>{let t=clock();if(on&&t>=end-.01){stand(end);t=end}const goes=on||soon>0,now=t.toFixed(3)+goes;if(!goes||!field.value.trim())pin=Math.min(t,last);when.textContent=time(pin);
if(now!==seen){seen=now;face.firstChild.data=time(t)+' ';bar.value=t;bar.setAttribute('aria-valuetext',time(t)+' of '+time(end));if(play.dataset.on!==String(goes)){play.dataset.on=goes;play.innerHTML=goes?STOP:PLAY;play.setAttribute('aria-label',goes?'Stop':'Play')}}requestAnimationFrame(show)};
const late=setTimeout(()=>{cover.firstElementChild.textContent='The film does not open in this browser. Try another browser, or ask your agent for the storyboard.'},30000);
addEventListener('message',e=>{const m=e.source===frame.contentWindow&&e.data&&e.data.openclips;if(!m)return;
if(m.ready===true){tell({do:'stand',at:Math.min(whole(clock()),last),n:asked});if(ready===null||ready)return;ready=null;loaded.then(()=>{ready=true;clearTimeout(late);play.disabled=bar.disabled=false;const c=cover.firstElementChild;c.className='play';c.innerHTML=PLAY;const a=kept('after');if(a){kept('after',null);bare();stand(whole(a.at))}back();show()})}
else if(m.there===asked&&soon){clearTimeout(soon);soon=setTimeout(go_on,60)}
else if(m.there===asked&&!on&&sought.length)tell({do:'find',n:asked,words:sought});
else if(Array.isArray(m.found)&&m.n===asked&&!on&&!soon)lay([...placed(at),...m.found.slice(0,100)])});
let focus=null,thefts=0;document.addEventListener('focusin',e=>{if(e.target!==frame)focus=e.target});
const guard=()=>{if(document.activeElement!==frame)return;if(++thefts>2){if(on||soon)go();ready=false;play.disabled=bar.disabled=true;frame.remove();say('A scene of this film took the keyboard away from this page, so the film was closed. Your notes are safe. Tell your agent.',true)}
else frame.blur();if(focus&&focus.isConnected)focus.focus()};addEventListener('blur',()=>setTimeout(guard));setInterval(guard,50);

const post=async wish=>{let a,r={};try{a=await fetch('notes',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(wish)})}catch{say(GONE,true);return null}
try{r=await a.json()}catch{}if(!a.ok){say(r.why||GONE,true);return null}return r};
const send=async wish=>{const r=await post(wish);if(!r)return false;notes=r.notes;of=r.made;if(of!==told.made)fresh.hidden=false;return true};
const enter=(area,then)=>area.addEventListener('keydown',e=>{if(e.key==='Enter'&&!e.shiftKey&&!e.isComposing){e.preventDefault();then()}else if(e.key==='Escape')area.blur()});
const say_count=()=>{after();const n=notes.filter(x=>!x.done).length;say(n?n+(n===1?' note is saved. Tell your agent to read it.':' notes are saved. Tell your agent to read them.'):notes.length?'All notes are done. Watch the film again.':'')};
const mine=n=>!told.films.some(f=>f.id===n.film)||n.film===film.id;
const draw=()=>{const here=notes.filter(mine);
marks.replaceChildren(...here.map(n=>{const i=make('i',n.done?'done':'');i.style.left=Math.min(100,n.at_s/end*100)+'%';return i}));
list.replaceChildren(...here.map(n=>{const li=make('li',n.done?'done':''),to=button('at',time(n.at_s),()=>jump(n.at_s)),text=make('p','',n.text),row=make('div');to.setAttribute('aria-label','Go to '+time(n.at_s));li.dataset.id=n.id;
if(n.done)text.prepend(make('em','','Done. '));
row.append(button('soft','Change',()=>change(n,li)),button('soft','Delete',async()=>{const was=of;if(await send({do:'remove',id:n.id})){draw();say('Deleted. ',false,button('soft','Put it back',async()=>{if(await send({do:'add',film:n.film,made:was,at_s:n.at_s,text:n.text})){draw();say_count()}}));news.focus()}}));
li.append(to,text,row);return li}))};
const change=(n,li,words)=>{const area=make('textarea'),row=make('div'),stop=()=>{editing=null;kept('change',null);draw()},keep=async()=>{if(!area.value.trim())return;if(await send({do:'change',id:n.id,text:area.value})){stop();say_count();news.focus()}};
editing={id:n.id,area};area.value=words||n.text;area.maxLength=told.most;area.setAttribute('aria-label','Change the note at '+time(n.at_s));enter(area,keep);row.append(button('soft','Save',keep),button('soft','Cancel',stop));li.children[1].replaceWith(area);li.lastElementChild.replaceWith(row);area.focus()};

const hold=()=>{kept('note',field.value.trim()?{text:field.value,at:pin,film:film.id,made:told.made}:null);if(editing)kept('change',{id:editing.id,text:editing.area.value})};
const back=async()=>{const d=kept('note'),c=kept('change'),li=c&&list.querySelector('[data-id="'+CSS.escape(c.id)+'"]');if(li)change(notes.find(n=>n.id===c.id),li,c.text);if(!d||!d.text)return;
field.value=d.text;save.disabled=false;let t=d.at;if(d.made!==told.made||d.film!==film.id){const r=await post({do:'find',made:d.made,film:d.film,to:film.id,at_s:d.at});if(!r)return;t=r.at_s}stand(whole(t))};
const add=async()=>{if(!field.value.trim()||save.disabled)return;save.disabled=true;if(await send({do:'add',film:film.id,made:told.made,at_s:pin,text:field.value})){field.value='';field.blur();hold();draw();say_count()}save.disabled=!field.value.trim()};
field.addEventListener('focus',()=>{if(on||soon)go()});
field.addEventListener('input',()=>{save.disabled=!field.value.trim();hold();after()});addEventListener('pagehide',hold);
enter(field,add);$('#new').addEventListener('submit',e=>{e.preventDefault();add()});
play.addEventListener('click',go);cover.addEventListener('click',go);bar.addEventListener('input',()=>jump(Number(bar.value)));
document.addEventListener('keydown',e=>{const tag=e.target.tagName;if(e.metaKey||e.ctrlKey||e.altKey||e.target.closest('textarea,input:not(#bar),.picture,[role=tab]'))return;
if(e.key===' '&&tag!=='BUTTON'&&tag!=='A'){e.preventDefault();if(!e.repeat)go()}
else if(e.key==='ArrowLeft'||e.key==='ArrowRight'){e.preventDefault();jump(clock()+(e.key==='ArrowLeft'?-1:1)*(e.shiftKey?1/fps+1e-4:1))}});
const look=async()=>{if(document.hidden||making)return;let r;try{r=await(await fetch('notes')).json();if(!r.notes)throw 0}catch{away=true;say(GONE,true);return}
if(away){away=false;say_count()}if(r.film.state!==finished.state||JSON.stringify(r.film.files)!==JSON.stringify(finished.files))came(r.film);fresh.hidden=!(r.changed||r.made!==told.made);of=r.made;if(!editing&&JSON.stringify(r.notes)!==JSON.stringify(notes)){notes=r.notes;draw();say_count()}};
fresh.lastElementChild.addEventListener('click',()=>location.reload());
// The end: one button, and how far the finished film is. `wishes` counts what is filled in and not in the film.
const offers=(state,wishes,agent)=>({line:!wishes?'':state==='making'?'What you fill in now is not in it.':state==='ready'?'The film that is ready does not have your changes yet.':'Your changes are not in the film yet.',
save:state==='ready'&&!wishes,make:!agent&&state!=='making'&&(wishes>0||state!=='ready'),turn:!!agent&&!wishes&&state!=='making'&&state!=='ready'});
const said=$('#said'),film_box=$('#film'),make_film=$('#make'),speak=(text,bad,...more)=>{said.className=bad?'bad':'';said.replaceChildren(text,...more)};
let refused=r=>{speak(r.why||GONE,true);if(r.changed)fresh.hidden=false;said.focus()},began=0,after=()=>the_end();
const came=f=>{finished=f;began=performance.now()/1000-(f.s||0);after()};     // `after` also looks at what is filled in
const link=(cls,text,f,save)=>{const a=make('a',cls,text);a.href=f.src;if(save)a.download=f.name;else{a.target='_blank';a.rel='noopener'}return a};
let told_end='';
const the_end=()=>{const f=finished,busy=f.state==='making',o=offers(f.state,wishes,told.agent),left=notes.filter(n=>!n.done).length,writing=!!field.value.trim(),now=JSON.stringify([f.state,f.files,f.why,o.line,left,writing]);
make_film.hidden=!o.make;make_film.classList.toggle('second',wishes>0);$('#turn').hidden=!o.turn;film_box.hidden=!o.line&&!busy&&!o.save&&f.state!=='failed';if(now===told_end)return;told_end=now;     // said once, and not with each letter
if(busy){const b=make('b');b.setAttribute('aria-hidden','true');film_box.replaceChildren(make('p','','Your film is being made. Most take one or two minutes, and more on an older computer. '+(o.line?o.line+' ':'')));film_box.firstChild.append(b);tick()}
else if(o.line)film_box.replaceChildren(make('p','',o.line));
else if(o.save){film_box.replaceChildren(make('p','','Your film is ready.'+(f.flaw?' A check of it found something, so let your agent look at it before you show it to anybody.':'')+(left?' What your note'+(left>1?'s say is':' says is')+' not in it: tell your agent to read '+(left>1?'them.':'it.'):'')+(writing?' The note that you are writing is not in it.':'')),
...f.files.map(one=>{const row=make('div','row');if(f.files.length>1)row.append(make('span','',one.size));row.append(link('do','Save my film',one,true),link('soft','Watch it',one));return row}))}
else if(f.state==='failed')film_box.replaceChildren(make('p','bad',f.why))};
const tick=()=>{const b=film_box.querySelector('b');if(b)b.textContent=time(performance.now()/1000-began).slice(0,-2)};
let ticks_=0;setInterval(()=>{if(finished.state==='making'){tick();if(++ticks_%2===0)look()}},1000);
let take_in=null;     // the form sets it: what is filled in goes into the film first
make_film.addEventListener('click',async()=>{if(field.value.trim())await add();if(wishes>0)take_in();else press()});
const press=async()=>{if(on||soon)go();make_film.disabled=true;speak('');let a,r={};try{a=await fetch('change',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({made:told.made,do:'make'})})}catch{make_film.disabled=false;speak(GONE,true);return}
try{r=await a.json()}catch{}make_film.disabled=false;if(!a.ok||!r.film){refused(r);return}came(r.film)};
save.disabled=!field.value.trim();draw();say_count();came(finished);if(told.trouble)say(told.trouble,true);setInterval(look,5000);document.addEventListener('visibilitychange',look);
const goes_on=location.hash==='#make';if(goes_on)history.replaceState(null,'',location.pathname+location.search);     // the press was on the page of our example
"""

# The form. A row knows its value (null while it is as the film has it), and the server judges it: here is no rule but how it looks.
_JS += """
if(told.form){const form=told.form,rows=new Map(),fill=$('#fill'),sheet=$('#fields'),apply=$('#apply'),undo=$('#undo'),tabs=[...document.querySelectorAll('[role=tab]')];
const tab=name=>{for(const t of tabs){const here=t.id==='tab-'+name;t.setAttribute('aria-selected',here);t.tabIndex=here?0:-1;$('#'+t.getAttribute('aria-controls')).hidden=!here}kept('tab',name);grown()},grown=()=>{for(const r of rows.values())if(r.grow)r.grow()};
for(const t of tabs){t.addEventListener('click',()=>tab(t.id.slice(4)));t.addEventListener('keydown',e=>{if(e.key==='ArrowLeft'||e.key==='ArrowRight'){const o=tabs[1-tabs.indexOf(t)];tab(o.id.slice(4));o.focus()}})}
const same=(a,b)=>JSON.stringify(a)===JSON.stringify(b),long=t=>[...t].length;
const typed=(f,id)=>{const lines=f.takes==='lines',box=make(f.takes==='number'?'input':'textarea'),note=make('div','hint'),tip=make('span'),count=make('b');
if(f.takes==='number'){box.type='number';box.min=0;box.step='any'}else{box.rows=lines?Math.min(f.most_lines||3,6):1;if(!lines)box.addEventListener('keydown',e=>{if(e.key==='Enter')e.preventDefault()})}box.id=id;box.autocomplete='off';
const grow=()=>{if(!lines&&f.takes!=='number'&&box.offsetParent){box.style.height='auto';box.style.height=box.scrollHeight+2+'px'}};
const now=lines?f.now.join('\\n'):String(f.now),here=()=>lines?box.value.split('\\n').map(l=>l.trim()).filter(Boolean):f.takes==='number'&&box.value!==''?Number(box.value):box.value.trim();
if(f.ours)box.placeholder='Ours: '+(lines?f.now.join(', '):f.now);else box.value=now;if(f.optional&&!f.ours)tip.textContent='Leave it empty to take it out.';if(lines)tip.textContent='One line each'+(f.most_lines?', at most '+f.most_lines+'.':'.');
const measure=()=>{grow();if(!f.most||f.takes==='number')return;const n=lines?Math.max(0,...here().map(long)):long(here());count.hidden=n<f.most*.75;count.textContent=n+' of '+f.most;count.className=n>f.most?'over':''};box.addEventListener('input',measure);measure();
note.append(tip,count);return{parts:[box,note],box,grow,value:()=>f.ours?(box.value.trim()?here():null):same(here(),f.now)?null:here(),set:v=>{box.value=v===null?(f.ours?'':now):lines?v.join('\\n'):v;measure()}}};
const painted=(f,id,news)=>{const wrap=make('div','colour'),calm=make('div','patches'),patches=(f.patches||[]).map(([name,c])=>{const b=button('patch','',()=>{put(c);news('');changed()});b.title=name;b.setAttribute('aria-label',name);b.style.background=c;b.dataset.c=c;return b}),well=make('input'),code=make('input');well.type='color';code.type='text';code.id=id;code.autocomplete='off';code.spellcheck=false;well.setAttribute('aria-label','Choose the colour');
const put=v=>{code.value=v;if(/^#[0-9a-f]{6}$/i.test(v.trim()))well.value=v.trim().toLowerCase();for(const b of patches)b.setAttribute('aria-pressed',b.dataset.c===v.trim().toLowerCase())};put(f.now);well.addEventListener('input',()=>put(well.value));code.addEventListener('input',()=>put(code.value));wrap.append(well,code);calm.append(...patches);
return{parts:patches.length?[calm,wrap]:[wrap],box:code,value:()=>code.value.trim().toLowerCase()===f.now?null:code.value.trim(),set:v=>put(v===null?f.now:v)}};
const pictured=(f,id,news)=>{const wrap=make('div','pick'),can=!!f.focus,view=make(can?'button':'div','picture'+(f.takes==='logo'?' logo':'')),img=make('img'),dot=make('i'),choose=make('label','choose',f.takes==='logo'?'Choose a logo':'Choose a photo'),file=make('input'),tip=make('div','hint'),out=make('input'),gone=make('label','out');
const first={file:null,focus:f.focus||null,picture:f.picture,out:!!f.now.out,cut:false};let s={...first};img.alt='';if(can){view.type='button';view.setAttribute('aria-label','Where is the product in the photo? Click on it, or move the dot with the arrow keys.')}
const paint=()=>{const own=s.file||!f.ours;view.hidden=!s.picture||s.out;if(img.src!==s.picture)img.src=s.picture||'data:,';dot.hidden=!can||!own;if(can){dot.style.left=s.focus[0]*100+'%';dot.style.top=s.focus[1]*100+'%'}out.checked=s.out;
tip.textContent=f.ours&&!s.file&&!s.out?'This one is ours.':can&&!s.out?(s.cut?'A part of this photo is cut off in the film. ':'')+'Click on the thing that must stay in the picture.':''};
const point=(x,y)=>{if(!s.file&&f.ours)return;s.focus=[x,y].map(n=>Math.round(Math.min(1,Math.max(0,n))*100)/100);paint();changed()};
if(can){view.addEventListener('click',e=>{if(!e.detail)return;const r=img.getBoundingClientRect();point((e.clientX-r.left)/r.width,(e.clientY-r.top)/r.height)});view.addEventListener('keydown',e=>{const d={ArrowLeft:[-.05,0],ArrowRight:[.05,0],ArrowUp:[0,-.05],ArrowDown:[0,.05]}[e.key];if(d){e.preventDefault();point(s.focus[0]+d[0],s.focus[1]+d[1])}})}
file.type='file';file.id=id;file.accept='image/jpeg,image/png,image/webp,image/heic,image/heif,.heic'+(f.takes==='logo'?',image/svg+xml':'');
file.addEventListener('change',async()=>{const one=file.files[0];file.value='';if(!one)return;if(one.size>told.room){news('This file is larger than '+Math.floor(told.room/1048576)+' MB. Save it smaller and choose it again.');return}
news('');tip.textContent='Opening the picture.';taking++;changed();let a,r={};try{a=await fetch('file?field='+encodeURIComponent(f.id),{method:'POST',headers:{'Content-Type':'application/octet-stream'},body:one})}catch{taking--;paint();news(GONE);changed();return}try{r=await a.json()}catch{}taking--;
if(!a.ok){paint();news(r.why||GONE);changed();return}s={file:r.file,picture:r.picture,focus:can?[.5,.5]:null,out:false,cut:r.cut};paint();changed()});
choose.append(file);view.append(img,dot);wrap.append(view,choose);if(f.optional){out.type='checkbox';gone.append(out,'Leave it out');out.addEventListener('change',()=>{s.out=out.checked;paint();changed()});wrap.append(gone)}paint();
const value=()=>s.out?(first.out?null:{out:true}):s.file?{file:s.file,...(can?{focus:s.focus}:{})}:can&&!same(s.focus,first.focus)?{focus:s.focus}:null;
return{parts:[wrap,tip],box:file,value,keep:()=>s,set:v=>{s=v===null?{...first}:{...first,...v};paint()}}};
const loud=(f,id)=>{const group=make('div','steps');group.setAttribute('role','radiogroup');group.setAttribute('aria-label',f.ask);const all=['quieter','as now','louder'].map((n,i)=>{const l=make('label'),r=make('input');r.type='radio';r.name=id;r.value=n;r.checked=n===f.now;if(!i)r.id=id;l.append(r,n[0].toUpperCase()+n.slice(1));group.append(l);return r});
return{parts:[group],box:all[0],value:()=>{const v=all.find(r=>r.checked).value;return v===f.now?null:v},set:v=>{for(const r of all)r.checked=r.value===(v||f.now)}}};
const paced=(f,id)=>{const line=make('div','pace'),much=make('b'),step=by=>button('',by<0?'Shorter':'Longer',()=>{v+=by;paint();changed()}),less=step(-.5),more=step(.5);let v=f.now;much.id=id;much.setAttribute('role','status');
less.setAttribute('aria-describedby',id);more.setAttribute('aria-describedby',id);less.title='A scene is never shorter than its words.';
const paint=()=>{much.textContent=(f.seconds+v-f.now).toFixed(1)+' s';much.className=v===f.now?'':'new';less.disabled=v-.5<f.least;more.disabled=v+.5>f.most};line.append(less,much,more);paint();
return{parts:[line],box:more,value:()=>v===f.now?null:v,set:w=>{v=w===null?f.now:Math.min(f.most,Math.max(f.least,w));paint()}}};
const changed=()=>{if(said.className)speak('');const left={};for(const[id,r]of rows){const v=r.value();if(v!==null)left[id]={was:[r.f.now,r.f.focus],value:r.keep?r.keep():v}}const n=Object.keys(left).length;kept('fill',n?left:null);wishes=n+taking;const busy=making||taking>0||finished.state==='making';make_film.disabled=making||taking>0;apply.hidden=!n&&!making;apply.disabled=busy||!n;undo.disabled=busy||!(form.back||n);undo.hidden=!(form.back||n);the_end();return n};after=changed;
// The scenes in the order of the film, each with its length and its words, and then what is in the whole film.
const scenes=form.fields.filter(f=>f.takes==='longer'),group=f=>{const s=make('section','scene');sheet.append(s);if(f){s.f=f;return s}const top=make('div','top'),h=make('h2','',scenes.length?'The whole film':'');if(scenes.length){top.append(h);s.append(top)}return s};
const settled=f=>Math.min(last,f.rests?(f.rests[0]+f.rests[1])/2:f.at+Math.max(f.seconds*.75,f.seconds-.3)),within=(f,t)=>t>=f.at-.01&&t<f.at+f.seconds,groups=new Map(scenes.map(f=>[f,group(f)]));let theFilm=null;
const row=(f,i)=>{const id='field-'+i,long=f.takes==='longer',li=make('div',long?'top':'field'),why=make('p','why');why.setAttribute('role','alert');why.id=id+'-why';
const news=text=>{why.textContent=text;li.classList.toggle('wrong',!!text)},r=(long?paced:f.takes==='colour'?painted:f.takes==='photo'||f.takes==='logo'?pictured:f.takes==='louder'?loud:typed)(f,id,news),mine=long?f:scenes.find(s=>(f.in||[]).some(b=>s.in.includes(b)));
if(long){const h=make('h2'),to=button('','Scene '+(scenes.indexOf(f)+1),()=>jump(settled(f)));to.append(make('span','',time(f.at)));to.setAttribute('aria-label','Show scene '+(scenes.indexOf(f)+1)+' at '+time(f.at));h.append(to);li.append(h)}
else{const head=make('label','',f.ask);head.htmlFor=id;r.box.setAttribute('aria-describedby',why.id);li.append(head)}
li.append(...r.parts,why);li.addEventListener('input',()=>{news('');changed()});rows.set(f.id,{...r,f,li,news,mine});
li.addEventListener('focusin',()=>{light(i);const now=scenes.filter(s=>(f.in||[]).some(b=>s.in.includes(b)));if(now.length&&ready&&!now.some(s=>within(s,clock()))&&!long){if(on||soon)go();jump(settled(now[0]))}});li.addEventListener('focusout',()=>light(-1));
(mine?groups.get(mine):theFilm=theFilm||group()).append(li)};
fields.forEach((f,i)=>{if(f.takes==='longer')row(f,i)});fields.forEach((f,i)=>{if(f.takes!=='longer')row(f,i)});
reveal=n=>{const r=rows.get(fields[n].id);tab('mine');r.box.focus({preventScroll:true});if(r.box.select)r.box.select();r.li.scrollIntoView({block:'center',behavior:matchMedia('(prefers-reduced-motion:reduce)').matches?'auto':'smooth'})};
setInterval(()=>{const t=clock();for(const[f,s]of groups)s.classList.toggle('here',within(f,t))},250);$('#asks').hidden=!form.asks.length;
const GROUPS=[[a=>a.price,'Ask your agent to change this, it has a price','Ask your agent to change these, they have a price'],[a=>a.file,'Give your agent your own file for this, it is free','Give your agent your own files for these, it is free'],[a=>a.shared,'Another film of yours has the same colours, so ask your agent to change this','Another film of yours has the same colours, so ask your agent to change these'],[()=>true,'Ask your agent to change this','Ask your agent to change these']];
let rest=form.asks;for(const[is,one,many]of GROUPS){const here=rest.filter(is);rest=rest.filter(a=>!is(a));if(here.length){const ul=make('ul');ul.append(...here.map(a=>make('li','',a.what)));$('#asks').append(make('p','',here.length>1?many:one),ul)}}
const drafts=kept('fill')||{},gone=[];for(const[id,d]of Object.entries(drafts)){const r=rows.get(id);if(!r){if(typeof d.value==='string')gone.push(d.value);continue}r.set(d.value);if(!same(d.was,JSON.parse(JSON.stringify([r.f.now,r.f.focus]))))r.news('Your agent changed this too'+(typeof r.f.now==='string'&&r.f.now?', to \u201c'+r.f.now+'\u201d':'')+'. What you filled in counts when you show your changes.')}
const wait=on=>{making=on;fill.setAttribute('aria-busy',on);changed()};
refused=r=>{speak(r.why||GONE,true);if(r.changed)fresh.hidden=false;const order=[...rows.keys()],bad=Object.entries(r.faults||{}).filter(([id])=>rows.has(id)).sort((a,b)=>order.indexOf(a[0])-order.indexOf(b[0]));for(const[id,text]of bad)rows.get(id).news(text);if(bad.length){tab('mine');const r=rows.get(bad[0][0]);r.box.focus({preventScroll:true});r.li.scrollIntoView({block:'center'})}else said.focus()};
const make_it=async(wish,makes)=>{const at=whole(clock());if(on||soon)go();wait(true);speak(wish.do==='open'?'Opening your film.':'Making the new film. This takes a few seconds.');let a,r={};try{a=await fetch('change',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({made:told.made,...wish})})}catch{wait(false);speak(GONE,true);return}
try{r=await a.json()}catch{}wait(false);if(r.go){kept('fill',null);location.assign(r.go+(makes?'#make':''));return}
if(!a.ok||!r.made){refused(r);return}
kept('fill',null);kept('after',{at,says:(wish.do==='back'?'This is the film from before.':'This is the new film. \u201cGo back\u201d brings the one before.')+(r.says?' '+r.says:''),makes:makes&&!r.says});location.reload()};     // with a warning the person looks first
const send_in=makes=>{if(making||taking)return;const values={};for(const[id,r]of rows){const v=r.value();if(v!==null)values[id]=v}if(Object.keys(values).length)make_it({do:'fill',values},makes)};take_in=()=>send_in(true);
fill.addEventListener('submit',e=>{e.preventDefault();send_in(false)});
undo.addEventListener('click',()=>{const was=kept('fill');if(!was){make_it({do:'back'});return}for(const r of rows.values()){r.set(null);r.news('')}changed();speak('The fields are as the film has them. ',false,button('soft','Put my changes back',()=>{for(const[id,d]of Object.entries(was))if(rows.has(id))rows.get(id).set(d.value);changed();speak('')}));said.focus()});
$('#mine').addEventListener('focusin',e=>{if((on||soon)&&e.target.matches('input,textarea'))go()});
if(form.became){$('#go').hidden=$('#turn').hidden=true;const b=button('do','Open my film',()=>make_it({do:'open'}));$('.intro').after(b,said)}
changed();const a=kept('after');if(a){speak(a.says);if(a.makes){kept('after',{...a,makes:false});press()}}else if(goes_on)press();else if(gone.length)speak('Your agent wrote this part of the film anew, so it is no field any more. You had filled in: \u201c'+gone.join('\u201d, \u201c')+'\u201d. Write it down as a note.',true);else if(form.began&&!finished.state)speak('This is your own film now. Change more here'+(told.agent?'.':', or press \u201cMake my film\u201d when it is right.'));
tab(kept('tab')||(rows.size||form.became?'mine':'notes'));if(kept('note'))tab('notes')}
"""

_HASH = base64.b64encode(hashlib.sha256(_JS.encode()).digest()).decode()


def page(title: str, film: dict, films: list[dict], notes: list[dict], *, made: str, trouble: str = "", most: int = 600, form: dict | None = None, finished: dict | None = None) -> str:
    """The whole page for one size of the film. `made` names this making of it, so that an open page sees when there
    is a newer one, and `trouble` says why the newest plan cannot be shown. `form` is what a person can change in it
    (`changes.form`), and `finished` how far the finished film is."""
    agent = form["agent"] if form else "Your agent makes the finished film."
    form = form if form and (form["fields"] or form["asks"] or form["became"]) else None
    told = json.dumps({"film": film, "films": [{"id": f["id"]} for f in films], "notes": notes, "made": made, "trouble": trouble, "most": most,
                       "form": form, "room": preview_server.MOST_FILE, "agent": agent, "finished": finished or {"state": ""}}, ensure_ascii=False).replace("<", "\\u003c")
    facts = [f"{title}: {film['duration_s']:.0f} seconds", *(["no sound yet"] if not film["sound"] else []),
             *([f"{film['dark']} shot{'s have' if film['dark'] > 1 else ' has'} no clip yet and stay{'' if film['dark'] > 1 else 's'} dark"] if film.get("dark") else [])]
    sizes = "" if len(films) < 2 else '<nav aria-label="Sizes of the film">' + "".join(
        f'<a href="?film={escape(f["id"])}"{" aria-current=\"page\"" if f["id"] == film["id"] else ""}>{f["width"]} x {f["height"]}</a>' for f in films) + "</nav>"
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; connect-src 'self'; frame-src 'self'; img-src data:; style-src 'unsafe-inline'; script-src 'sha256-{_HASH}'">
<meta name="referrer" content="no-referrer">
<link rel="icon" href="data:,">
<title>{escape(title)}: watch the video</title>
<style>:root{{--ratio:{film['width'] / film['height']:.5f}}}{_CSS.replace('NARROW', '760px' if film['height'] > film['width'] else '1000px')}</style>
</head>
<body>
<main>
<header class="head">
<p class="name">OpenClips</p>
<h1>Watch your video before it is made</h1>
<p class="lead">{"Change simple things yourself, or write down what your agent should change." if form and form["fields"] else "Stop where something should change and write it down. Your agent reads the notes."}</p>
</header>
<section class="show" aria-label="The film">
<div class="film"><button type="button" id="cover" tabindex="-1" aria-hidden="true"><span>Getting the film ready</span></button><div id="spots" aria-hidden="true"></div></div>
<div class="controls"><button type="button" id="play" aria-label="Play" disabled></button>
<div class="line"><div class="marks" aria-hidden="true"></div><input type="range" id="bar" min="0" max="{film['duration_s']}" step="0.01" value="0" aria-label="Time in the film" disabled></div>
<div id="clock">0:00.0 <i>/ {_clock(film['duration_s'])}</i></div></div>
</section>
<section class="say" aria-label="{'Changes and notes' if form else 'Notes'}">
<p class="facts">{escape('. '.join(f[:1].upper() + f[1:] for f in facts))}.</p>
<div id="fresh" role="status" hidden><span>The film has changed.</span><button type="button" class="do">Show the new film</button></div>
{sizes}
{_form(form) if form else ""}<div id="written"{' role="tabpanel" aria-labelledby="tab-notes" hidden' if form else ""}>
<form id="new"><label for="text">Note at <b id="when">0:00.0</b></label>
<textarea id="text" rows="2" maxlength="{most}" placeholder="What should change here?" enterkeyhint="done"></textarea>
<button class="do" id="save" disabled>Save note</button></form>
<p id="news" role="status" tabindex="-1"></p>
<ol id="notes"></ol>
<p class="keys">Space plays and stops. The arrow keys move one second, and with Shift one frame.</p>
</div>
<p class="turn" id="turn" hidden>{escape(agent)}</p>
<div class="go" id="go"><div id="film" role="status" hidden></div>
{'<button class="do" id="apply" form="fill" disabled hidden>Show my changes</button>' if form else ""}<button type="button" class="do" id="make" hidden>Make my film</button>{'<button type="button" class="soft" id="undo" disabled hidden>Go back</button>' if form else ""}
<p id="said" role="status" tabindex="-1"></p></div>
</section>
</main>
<script type="application/json" id="told">{told}</script>
<script>{_JS}</script>
</body>
</html>
"""


def _form(form: dict) -> str:
    """The place of the form. The script fills it in, so that every word of the film is set as text."""
    left = form["left"]
    intro = ("You made your own film from this one." if form["became"] else "Only your agent can change this film." if not form["fields"] else
             "This is our example. Click on words in the picture, or fill in what is yours here. It is free." if form["ours"] else
             f"This is your film. {left} thing{' has' if left == 1 else 's have'} to become yours before it is made. The rest you may keep." if left else
             "Click on words in the picture, or change them here. It is free, and you see the new film in a few seconds.")
    return f"""<div class="tabs" role="tablist" aria-label="How to change the film">
<button type="button" role="tab" id="tab-mine" aria-controls="mine">Change it yourself</button>
<button type="button" role="tab" id="tab-notes" aria-controls="written">Write a note</button></div>
<section id="mine" role="tabpanel" aria-labelledby="tab-mine">
<p class="intro">{intro}</p>
<form id="fill" novalidate>
<div id="fields"></div>
<div class="agent" id="asks"></div>
</form>
</section>
"""


def _clock(t: float) -> str:
    count = int(t * 10 + 1e-6)
    return f"{count // 600}:{count // 10 % 60:02d}.{count % 10}"
