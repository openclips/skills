// A paper path shared by the rejected line, the brief and the saved prompt.
function studio(t){
  box(0,0,1080,1920,0,ink);
  shade(890+122*sin(.97*t),1382,860,1260,"#43329994");
  shade(152,508+218*sin(.88*t),798,948,"#25204da6");
  for(let i=0;i<23;i++){
    const x=540+(rand(i+42)-.5)*1054+38*sin(i+.4*t);
    const y=1890*rand(i+99)+109*cos(.8*t+i);
    oval(x,y,2,2,"#ffe4a452");
  }
}

function ticket(length,bend,copy){
  const span=411;
  shade(0,60,563,156,"#040209cb");
  box(-461,-56,922,107,41,gradient(0,-56,0,52,"#898097","#353047","#1a1629","#0f0c17"),"#514b68",3);
  box(-435,-23,870,56,21,ink,"#716884",3);
  for(const side of [-1,1]){
    const x=side*443;
    box(x-8,-14,16,37,7,gradient(0,-14,0,19,"#d09a43","#fff3ad","#95521c"));
  }
  if(length<1)return;
  const curl=Math.min(length*.35,14+42*bend);
  group(0,0,1,0,()=>{
    c.transform(1,0,.018*bend,1,0,0);
    shade(0,length+20,529,128,"#090514c2");
    const edgeY=length-1;
    box(-span,0,2*span,length,0,gradient(-span,0,span,79,"#f5dbad","#fff9e6","#fffcf1","#faebc8"));
    clip(-span,0,2*span,length,()=>{
      box(-span,0,2*span,36,0,gradient(0,0,0,36,"#51341791","#99662a00"));
      for(let k=1;k<=4;k++){
        const y=k*191+8;
        box(-span,y,2*span,22,0,gradient(0,y,0,y+22,"#b1741500","#9c58160a","#fffbea44","#fff3d500"));
      }
      copy();
    });
    // Curl the free edge over the new line while the rollers advance.
    const edgeTone=gradient(0,length-curl,0,length,"#d1a35900","#c49d5d80","#fae6bd","#fff2d6");
    box(-span,length-curl,span*2,curl,0,edgeTone);
    for(let i=0;i<41;i++){
      const x=-span+i*(span*2/41);
      shape("M"+x+" "+edgeY+"l10 11 10.2 -11Z","#fff1d4");
    }
    if(bend>0){
      const size=74*bend;
      group(span,length,1,0,()=>{
        c.beginPath();c.moveTo(-size,0);c.lineTo(0,-size);c.lineTo(-size,-size);c.closePath();
        fill(gradient(-size,0,0,-size,"#be8a48","#ffe2a5","#fff2d4"));
      });
    }
  });
}
