const O='#2B2533', SKIN='#FCE4D4', BLUSH='#F29C97', MOUTH='#9C3A3A', TONGUE='#E77F7B';
const HAIR='#B98A5E', HAIR_HI='#D8B38A', IR='#284372', IR_LIGHT='#3F72B3', PUPIL='#1B2438', NAVY='#0D2862', LIGHT='#F4F5FB';
const L=(w=2.6)=>`fill="none" stroke="${O}" stroke-width="${w}" stroke-linecap="round" stroke-linejoin="round"`;
const S=(w=3)=>`stroke="${O}" stroke-width="${w}" stroke-linejoin="round" stroke-linecap="round"`;

const shade=()=>`<ellipse class="shade" cx="100" cy="210" rx="50" ry="6"/>`;
const sparkle=(x,y,s,fill='#5BB0EF',anim=true)=>`<g transform="translate(${x} ${y}) scale(${s})"><path class="${anim?'twinkle':''}" d="M0 -9 L2.4 -2.4 L9 0 L2.4 2.4 L0 9 L-2.4 2.4 L-9 0 L-2.4 -2.4 Z" fill="${fill}" ${anim?S(1.6):''}/></g>`;
const sweat=(x,y)=>`<g transform="translate(${x} ${y})"><g class="drip"><path d="M0 -11 Q8 1 0 6 Q-8 1 0 -11 Z" fill="#9FD3F0" ${S(2)}/><path d="M-2 -1 Q-3 2 -1 3" fill="none" stroke="#fff" stroke-width="1.6" stroke-linecap="round"/></g></g>`;
const zzz=(x,y)=>`<g font-weight="800" fill="#5BB0EF" stroke="#fff" stroke-width="3" paint-order="stroke"><text class="zz" x="${x}" y="${y}" font-size="14">z</text><text class="zz" style="animation-delay:.6s" x="${x+10}" y="${y-12}" font-size="18">z</text><text class="zz" style="animation-delay:1.2s" x="${x+22}" y="${y-28}" font-size="23">Z</text></g>`;
const nbubble=(x,y)=>`<g transform="translate(${x} ${y})"><circle class="nbubble" cx="4.5" cy="0" r="4.8" fill="#DDF0FB" fill-opacity=".8" stroke="#7FB6D9" stroke-width="1.4"/></g>`;
const sfx=(t,x,y,rot,size)=>`<text class="sfx" x="${x}" y="${y}" font-size="${size}" transform="rotate(${rot} ${x} ${y})">${t}</text>`;
const steam=(x,y,n=3,h=14)=>Array.from({length:n},(_,i)=>`<path class="steam" style="animation-delay:${i*.55}s" d="M${x+(i-(n-1)/2)*11} ${y} q-5 -${h/2} 0 -${h} t0 -${h}"/>`).join('');
const miniMark=(x,y,s,rot,body,feat)=>`<g transform="translate(${x} ${y}) rotate(${rot}) scale(${s})"><rect x="0" y="0" width="18" height="14" rx="4.6" fill="${body}" ${S(1.6/s)}/><line x1="5" y1="4.3" x2="5" y2="9.7" stroke="${feat}" stroke-width="2.8" stroke-linecap="round"/><line x1="13.4" y1="4" x2="9.8" y2="6" stroke="${feat}" stroke-width="2.8" stroke-linecap="round"/><circle cx="13.4" cy="9.6" r="1.5" fill="${feat}"/></g>`;

function eyeLook(x,y,dx=0,dy=0,star=false){
  const side=x<100?-1:1, px=x+dx/3, py=y+dy/3;
  const hl=star?sparkle(px+2.6,py-2,.5,'#fff',false):`<circle cx="${px+2.6}" cy="${py-2}" r="3.2" fill="#fff"/>`;
  return `<g class="blink"><circle cx="${x}" cy="${y+1}" r="8.2" fill="${IR}" ${S(2.2)}/><ellipse cx="${x}" cy="${y+4}" rx="5.4" ry="4.2" fill="${IR_LIGHT}" opacity=".9"/><circle cx="${px}" cy="${py+1.2}" r="3.4" fill="${PUPIL}"/>${hl}<circle cx="${px-2.8}" cy="${py+4}" r="1.4" fill="#fff"/><path d="M${x+6*side} ${y-6} l${3.5*side} -2.5" ${L(2.4)}/></g>`;
}
function eyeHalf(x,y,top=-3){
  return `<g class="blink"><path d="M${x-9} ${y+top} L${x+9} ${y+top} Q${x+9} ${y+9} ${x} ${y+10} Q${x-9} ${y+9} ${x-9} ${y+top} Z" fill="${IR}" ${S(2.5)}/><ellipse cx="${x}" cy="${y+4.5}" rx="4.4" ry="${Math.min(5,(10-top)/2.4).toFixed(1)}" fill="${O}" opacity=".55"/><circle cx="${x+3}" cy="${y+top+4}" r="2.2" fill="#fff"/><path d="M${x-11} ${y+top-1} L${x+11} ${y+top-1}" ${L(4)}/></g>`;
}
const eyeTired=(x,y)=>eyeHalf(x,y,2)+`<path d="M${x-5} ${y+15} Q${x} ${y+17} ${x+5} ${y+15}" ${L(1.4)} opacity=".28"/>`;
const eyeHappy=(x,y)=>`<path d="M${x-9} ${y+4} Q${x} ${y-6} ${x+9} ${y+4}" ${L(3.4)}/>`;
const heart=(x,y,s)=>`<g transform="translate(${x} ${y}) scale(${s})"><path class="twinkle" d="M0 4 C-7 -4 -13 4 0 13 C13 4 7 -4 0 4 Z" fill="#F29C97" ${S(1.8)}/></g>`;
const eyeSpin=(x,y)=>`<path d="M${x} ${y+1} a2 2 0 1 1 2 2 a4 4 0 1 1 -4 -4 a6 6 0 1 1 6 6 a8.5 8.5 0 1 1 -8.5 -8.5" ${L(2.6)}/>`;
const eyeClosed=(x,y)=>`<path d="M${x-9} ${y} Q${x} ${y+7} ${x+9} ${y}" ${L(3.4)}/>`;
const eyeSqueeze=(x,y,d)=>`<path d="M${x-d*6} ${y-6} L${x+d*5} ${y} L${x-d*6} ${y+6}" ${L(3.6)}/>`;
const brows=(y,t)=>`<path d="M73 ${y-t} L87 ${y+t} M113 ${y+t} L127 ${y-t}" ${L(2.6)}/>`;
function mouth(k,y){
  switch(k){
    case 'smile':return `<path d="M94 ${y-1} Q100 ${y+4} 106 ${y-1}" ${L()}/>`;
    case 'open':return `<path d="M90 ${y-3} Q100 ${y+15} 110 ${y-3} Z" fill="${MOUTH}" ${S(2.5)}/><path d="M95 ${y+6} Q100 ${y+3} 105 ${y+6} Q100 ${y+10} 95 ${y+6} Z" fill="${TONGUE}"/>`;
    case 'wavy':return `<path d="M90 ${y} q2.5 -3 5 0 t5 0 t5 0 t5 0" ${L(2.4)}/>`;
    case 'o':return `<ellipse cx="100" cy="${y+1}" rx="4" ry="5" fill="${MOUTH}" ${S(2.4)}/>`;
    case 'tiny':return `<ellipse cx="100" cy="${y}" rx="2.6" ry="2" fill="${MOUTH}" ${S(2)}/>`;
    case 'pout':return `<path d="M95 ${y+2} Q100 ${y-2} 105 ${y+2}" ${L()}/>`;
    case 'hmm':return `<path d="M95 ${y} Q99 ${y-2} 105 ${y+1}" ${L()}/>`;
  }
  return '';
}

const SHOULDER={l:[79,160],r:[121,160]};
function arm(hx,hy){
  const [sx,sy]=hx<100?SHOULDER.l:SHOULDER.r;
  const bend=hx<100?-7:7;
  const d=`M${sx} ${sy} Q${(sx+hx)/2+bend} ${(sy+hy)/2+5} ${hx} ${hy}`;
  return `<path d="${d}" fill="none" stroke="${O}" stroke-width="13" stroke-linecap="round"/><path d="${d}" fill="none" stroke="#FFFFFF" stroke-width="8.4" stroke-linecap="round"/>`;
}
const hand=(x,y)=>`<circle cx="${x}" cy="${y}" r="6.5" fill="${SKIN}" ${S(2.4)}/>`;

const PROPS={
  tray:`<path d="M80 172 L84 162 L116 162 L120 172 Z" fill="${LIGHT}" ${S(2.2)}/><path d="M76 172 L124 172 L120 190 L80 190 Z" fill="#DFDFEA" ${S(2.4)}/><path d="M86 181 H114" stroke="#BCBCCE" stroke-width="2" stroke-linecap="round"/><text x="100" y="188" text-anchor="middle" font-weight="800" font-size="9" fill="${NAVY}">0</text>`,
  pen:`<g transform="translate(131 156)"><g class="tap"><path d="M0 0 L-18 12" stroke="${O}" stroke-width="6.5" stroke-linecap="round"/><path d="M0 0 L-18 12" stroke="#2377C7" stroke-width="3.4" stroke-linecap="round"/><path d="M-18 12 L-22 15" stroke="${O}" stroke-width="2.4" stroke-linecap="round"/></g></g>`,
  laptop:`<rect x="76" y="156" width="48" height="32" rx="3" fill="#BCBCCE" ${S(2.4)}/>${miniMark(91,166,.9,0,NAVY,LIGHT)}<path d="M68 188 L132 188 L127 195 L73 195 Z" fill="#9E9EB5" ${S(2.4)}/>`,
  report:`<rect x="80" y="152" width="40" height="46" rx="2" fill="#FFFFFF" ${S(2.4)}/>${miniMark(85,157,.5,0,NAVY,LIGHT)}<path d="M86 172 H114 M86 179 H114 M86 186 H106" stroke="#BCBCCE" stroke-width="2" stroke-linecap="round"/><circle cx="116" cy="156" r="8.5" fill="#2377C7" ${S(2)}/><path d="M112 156 l3 3 l5 -6" fill="none" stroke="#FFFFFF" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/>`,
  clipboard:`<g transform="rotate(-5 100 178)"><rect x="81" y="158" width="38" height="40" rx="3" fill="#FFFFFF" ${S(2.4)}/><rect x="92" y="154" width="16" height="8" rx="2" fill="#9E9EB5" ${S(2)}/><path d="M87 170 H101 M87 180 H101 M87 190 H101" stroke="#BCBCCE" stroke-width="2" stroke-linecap="round"/><path d="M106 166 l6 6 M112 166 l-6 6 M106 176 l6 6 M112 176 l-6 6" stroke="#D42B2B" stroke-width="2.4" stroke-linecap="round"/><path d="M106 190 l2.6 3 l5 -6" fill="none" stroke="#2377C7" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/></g>`,
  mug:`<path d="M111 172 Q122 172 121 181 Q120 189 111 188" fill="none" stroke="${O}" stroke-width="6" stroke-linecap="round"/><path d="M111 172 Q122 172 121 181 Q120 189 111 188" fill="none" stroke="#FFFFFF" stroke-width="2.8" stroke-linecap="round"/><rect x="87" y="164" width="25" height="29" rx="4" fill="#FFFFFF" ${S(2.4)}/><ellipse cx="99.5" cy="166" rx="10.5" ry="2.6" fill="#6B4226"/>${miniMark(93,174,.7,0,NAVY,LIGHT)}${steam(99,158,2,9)}`
};
const TICKET=(x,y,s)=>`<g transform="translate(${x} ${y}) scale(${s})"><rect x="-14" y="-10" width="28" height="20" rx="3" fill="#FFFFFF" ${S(2/s)}/><rect x="-14" y="-10" width="5" height="20" rx="2" fill="#2377C7"/><path d="M-5 -4 H9 M-5 1 H6 M-5 6 H3" stroke="#9E9EB5" stroke-width="${1.8/s}" stroke-linecap="round"/></g>`;
const NOTE=(x,y,r)=>`<g transform="translate(${x} ${y}) rotate(${r})"><path d="M-15 -19 H9 L15 -13 V19 H-15 Z" fill="#FFFFFF" ${S(2.4)}/><path d="M9 -19 V-13 H15" fill="#E4E8F2" ${S(2)}/><path d="M-9 -8 H8 M-9 -1 H9 M-9 6 H3" stroke="#9E9EB5" stroke-width="2" stroke-linecap="round"/><path d="M5 12 C1 8 -2 12 5 16 C12 12 9 8 5 12 Z" fill="#F29C97" ${S(1.4)}/></g>`;
const BACK=`<path d="M44 96 C42 52 70 34 100 34 C130 34 158 52 156 96 L157 130 Q158 146 150 153 Q145 146 134 141 L66 141 Q55 146 50 153 Q42 146 43 130 Z" fill="${HAIR}" ${S()}/>`;
const NECK=`<path d="M91 132 L91 152 L109 152 L109 132 Z" fill="${SKIN}" ${S(2.4)}/>`;
const OUTFIT=`<path d="M64 206 Q65 164 78 152 Q100 143 122 152 Q135 164 136 206 Z" fill="#FFFFFF" ${S()}/>
  <path d="M64 206 Q65 164 78 152 L91 150 L98 206 Z" fill="${NAVY}" ${S()}/><path d="M136 206 Q135 164 122 152 L109 150 L102 206 Z" fill="${NAVY}" ${S()}/>
  <circle cx="111" cy="182" r="2.2" fill="${LIGHT}"/><circle cx="110" cy="195" r="2.2" fill="${LIGHT}"/>
  <path d="M100 152 L86 147 L89 160 Z" fill="#FFFFFF" ${S(2)}/><path d="M100 152 L114 147 L111 160 Z" fill="#FFFFFF" ${S(2)}/>
  <path d="M100 156 L91 151 L91 161 Z" fill="#2377C7" ${S(1.8)}/><path d="M100 156 L109 151 L109 161 Z" fill="#2377C7" ${S(1.8)}/><circle cx="100" cy="156" r="2.6" fill="#5BB0EF" ${S(1.6)}/>
  <g transform="rotate(-6 77 174)"><rect x="70" y="166" width="14" height="17" rx="2.2" fill="#FFFFFF" ${S(1.8)}/>${miniMark(72.6,168.8,.45,0,NAVY,LIGHT)}<path d="M73 178.5 H81" stroke="#5BB0EF" stroke-width="1.8" stroke-linecap="round"/></g>`;
const BRAID=(()=>{
  const links=[[148,125,-20],[150,136,20],[150,146,-20],[149,159,20],[147,171,-15]].map(([x,y,r])=>`<ellipse cx="${x}" cy="${y}" rx="9" ry="8" transform="rotate(${r} ${x} ${y})" fill="${HAIR}" ${S(2.4)}/>`).join('');
  return `${links}<path d="M143 181 Q140 195 147 202 Q153 195 151 181 Z" fill="${HAIR}" ${S(2)}/><path d="M147 180 L135 173 L135 187 Z" fill="#2377C7" ${S(2)}/><path d="M147 180 L159 173 L159 187 Z" fill="#2377C7" ${S(2)}/><circle cx="147" cy="180" r="3.4" fill="#5BB0EF" ${S(1.8)}/>`;
})();
const BANGS='M53 98 C52 60 76 50 100 50 C128 50 150 62 147 98 C143 101 140 102 137 101 C134 90 132 80 128 72 C126 80 120 86 113 87 C112 80 108 72 104 68 C98 79 88 86 74 87 C76 82 76 76 72 72 C70 84 66 96 63 101 C59 101 56 100 53 98 Z';
const FRONT=`<path d="M53 92 Q48 112 56 128 Q62 112 62 98 Z" fill="${HAIR}" ${S()}/><path d="M147 92 Q152 112 144 128 Q138 112 138 98 Z" fill="${HAIR}" ${S()}/><path d="${BANGS}" fill="${HAIR}" ${S()}/><path d="M80 60 Q92 54 106 56" fill="none" stroke="${HAIR_HI}" stroke-width="4" stroke-linecap="round"/>${miniMark(58,63,1,-14,NAVY,LIGHT)}`;
const FRECKLES=`<g fill="#C98A6A" opacity=".75"><circle cx="69" cy="114" r="1.2"/><circle cx="74" cy="117" r="1.2"/><circle cx="78" cy="113" r="1.2"/><circle cx="122" cy="113" r="1.2"/><circle cx="126" cy="117" r="1.2"/><circle cx="131" cy="114" r="1.2"/></g>`;
const DOTS=`<circle cx="146" cy="74" r="2.6" fill="#FFFFFF" ${S(1.6)}/><circle cx="156" cy="62" r="4" fill="#FFFFFF" ${S(1.8)}/><circle cx="170" cy="46" r="6" fill="#FFFFFF" ${S(2)}/>`;

function sima(p){
  const ey=106;
  let tilt='rotate(0)',eyes='',brow='',m='',fx='',prop='',hs=[[80,184],[120,184]],blush=.45,extra='',head='',front='';
  const both=f=>f(80)+f(120);
  switch(p){
    case 'hunger1':
      eyes=both(x=>eyeLook(x,ey,3,-4,true));m=mouth('o',127)+`<path d="M108 131 Q111 138 108 141 Q105 138 108 131 Z" fill="#BFE3F7" ${S(1.6)}/>`;
      hs=[[93,172],[107,172]];tilt='rotate(-5 100 150)';
      fx=`<circle cx="140" cy="62" r="2.6" fill="#FFFFFF" ${S(1.6)}/><circle cx="148" cy="50" r="4" fill="#FFFFFF" ${S(1.8)}/><g transform="translate(170 26)"><g class="pop"><path d="M-18 4 Q-22 -10 -8 -12 Q-4 -22 8 -18 Q20 -24 26 -12 Q36 -8 32 4 Q36 16 22 18 Q14 26 4 20 Q-8 26 -14 16 Q-26 14 -18 4 Z" fill="#FFFFFF" ${S(2.2)}/>${TICKET(6,2,.75)}</g></g>`;
      break;
    case 'hunger2':
      eyes=both(x=>eyeLook(x,ey));brow=brows(90,-3);m=mouth('o',127);prop=PROPS.tray;hs=[[76,180],[124,180]];fx=sfx('эх…',14,198,-10,16);
      break;
    case 'hunger3':
      eyes=both(x=>eyeHalf(x,ey,-1));brow=brows(92,2.5);m=mouth('pout',128);blush=.95;
      prop=PROPS.tray+PROPS.pen;hs=[[76,180],[131,156]];fx=sfx('тук-тук',2,200,-8,14)+`<path d="M60 166 l-8 -3 M58 176 l-9 1" ${L(2.2)}/>`;
      break;
    case 'cooking':
      eyes=both(x=>eyeLook(x,ey,0,3));m=mouth('smile',127);prop=PROPS.laptop;hs=[[76,191],[124,191]];fx=`<path d="M58 196 l-7 -3 M60 186 l-8 -1 M142 196 l7 -3 M140 186 l8 -1" ${L(2.2)}/>`;
      break;
    case 'served':
      eyes=both(x=>eyeLook(x,ey,0,0,true));m=mouth('open',126);blush=.85;prop=PROPS.report;hs=[[80,194],[120,194]];
      fx=sparkle(170,150,.85)+sparkle(30,150,.7)+sparkle(28,104,.5)+sfx('Готово!',118,28,8,15);
      break;
    case 'frown':
      eyes=both(x=>eyeLook(x,ey));brow=brows(90,-3.5);m=mouth('wavy',129);prop=PROPS.clipboard;hs=[[81,186],[119,184]];
      fx=sweat(164,86)+sweat(40,96)+sfx('ох!',14,64,-10,18);
      break;
    case 'tired':
      eyes=both(x=>eyeTired(x,ey));brow=brows(95,-3);m=mouth('wavy',129);prop=PROPS.mug;hs=[[92,196],[122,181]];
      fx=sweat(164,96)+sfx('уф…',14,182,-8,16);
      break;
    case 'sleep':
      eyes=both(x=>eyeClosed(x,108));m=mouth('tiny',128);hs=[[76,198],[124,198]];tilt='rotate(-8 100 150)';extra=nbubble(101,121);fx=zzz(146,58);
      break;
    case 'dream':
      eyes=both(x=>eyeClosed(x,108));m=mouth('smile',128);blush=.7;hs=[[76,198],[124,198]];tilt='rotate(-8 100 150)';
      fx=`<circle cx="140" cy="74" r="2.6" fill="#FFFFFF" ${S(1.6)}/><circle cx="148" cy="62" r="4" fill="#FFFFFF" ${S(1.8)}/><g transform="translate(166 40)"><path d="M-18 4 Q-22 -10 -8 -12 Q-4 -22 8 -18 Q20 -24 26 -12 Q36 -8 32 4 Q36 16 22 18 Q14 26 4 20 Q-8 26 -14 16 Q-26 14 -18 4 Z" fill="#FFFFFF" ${S(2.2)}/>${miniMark(-10,-6,.85,-8,NAVY,LIGHT)}${sparkle(17,-6,.62)}${sparkle(19,10,.46,'#F29C97')}</g>`;
      break;
    case 'listen':
      eyes=both(x=>eyeLook(x,ey,0,1));m=mouth('smile',127);hs=[[93,172],[107,172]];head='nod';tilt='rotate(-4 100 150)';fx=sfx('угу',126,28,8,15);
      break;
    case 'think':
      eyes=both(x=>eyeLook(x,ey,3,-5));brow=`<path d="M73 91 L87 89 M113 87 L127 91" ${L(2.6)}/>`;m=mouth('hmm',129);hs=[[78,192]];head='ponder';
      front=arm(116,147)+hand(116,147);fx=sfx('?',30,60,-12,26)+DOTS;
      break;
    case 'talk':
      eyes=both(x=>eyeLook(x,ey));m=`<g class="talkA">${mouth('open',126)}</g><g class="talkB">${mouth('smile',127)}</g>`;hs=[[80,192]];
      fx=arm(160,134)+`<g transform="translate(160 134)"><g class="wave"><circle cx="0" cy="0" r="6.5" fill="${SKIN}" ${S(2.4)}/></g></g><path d="M174 118 l8 -6 M178 130 l10 -1 M170 107 l4 -9" ${L(2.4)}/>`;
      break;
    case 'reach':
      eyes=both(x=>eyeLook(x,ey,0,0,true));m=mouth('open',126);blush=.9;hs=[[60,128],[140,128]];
      fx=sfx('!',158,58,12,30)+`<path d="M40 84 l-9 -5 M36 98 l-11 0 M160 84 l9 -5 M164 98 l11 0" ${L(2.6)}/>`;
      break;
    case 'note':
      eyes=both(x=>eyeLook(x,ey,-3,-2));m=mouth('smile',127);blush=.8;hs=[[80,192]];tilt='rotate(-4 100 150)';
      fx=arm(150,146)+NOTE(160,122,10)+hand(150,146)+sparkle(178,96,.5);
      break;
    case 'ask':
      eyes=both(x=>eyeLook(x,ey,0,0));m=mouth('pout',128);hs=[[93,172],[107,172]];tilt='rotate(6 100 150)';
      fx=sfx('?',156,56,12,30);
      break;
    case 'pleased':
      eyes=both(x=>eyeHappy(x,ey));m=mouth('smile',126);blush=1;hs=[[72,136],[128,136]];tilt='rotate(-6 100 150)';
      fx=heart(34,74,.9)+heart(166,62,.7)+sparkle(156,104,.5)+sfx('мур',122,26,8,16);
      break;
    case 'huff':
      eyes=both(x=>eyeHalf(x,ey,-1));brow=brows(91,3.5);m=mouth('pout',129);blush=1;hs=[[66,192],[134,192]];
      fx=sfx('хм!',120,28,8,18)+`<path d="M40 78 q-7 -6 0 -12 q7 -6 0 -12 M160 78 q7 -6 0 -12 q-7 -6 0 -12" ${L(2.4)}/>`;
      break;
    case 'dizzy':
      eyes=both(x=>eyeSpin(x,ey));m=mouth('wavy',129);blush=.6;hs=[[76,186],[124,186]];tilt='rotate(7 100 150)';
      fx=sparkle(54,40,.6)+sparkle(100,26,.5)+sparkle(146,40,.6)+sfx('ой-ой',124,22,8,16);
      break;
    case 'upturned':
      eyes=both(x=>eyeLook(x,ey,0,-5));brow=brows(88,-3);m=mouth('o',127);blush=.9;hs=[[60,128],[140,128]];
      fx=sweat(164,86)+sfx('эй!',124,26,10,18)+`<path d="M40 84 l-9 -5 M36 98 l-11 0 M160 84 l9 -5 M164 98 l11 0" ${L(2.6)}/>`;
      break;
    case 'fellforward':
    case 'fellback':
    case 'fellleft':
    case 'fellright': {
      const [dx,dy,rot,word]={fellforward:[0,6,0,'бух!'],fellback:[0,-6,0,'ой!'],fellleft:[-6,0,-10,'уф!'],fellright:[6,0,10,'ай!']}[p];
      eyes=both(x=>eyeLook(x,ey,dx,dy));brow=brows(90,-3);m=mouth('wavy',129);blush=.8;hs=[[70,176],[130,176]];tilt=`rotate(${rot} 100 150)`;
      fx=sweat(rot<0?40:164,90)+sfx(word,122,26,8,17);
      break;
    }
    case 'calm':
      eyes=both(x=>eyeClosed(x,ey));m=mouth('smile',127);blush=.6;hs=[[93,172],[107,172]];
      fx=sfx('фух',124,26,8,16);
      break;
    case 'poke':
      eyes=eyeSqueeze(80,ey,1)+eyeSqueeze(120,ey,-1);m=mouth('open',126);blush=1;hs=[[60,148],[140,148]];
      fx=sfx('ай!',122,26,10,18)+`<path d="M38 70 l-9 -6 M33 86 l-11 0 M162 70 l9 -6 M167 86 l11 0" ${L(2.6)}/>`;
      break;
  }
  const arms=hs.map(([x,y])=>arm(x,y)).join('');
  const hands=hs.map(([x,y])=>hand(x,y)).join('');
  return shade()+`<g class="fig">
  <g transform="${tilt}"><g class="${head}">${BACK}</g></g>
  <g transform="${tilt}"><g class="${head}">${NECK}</g></g>
  ${OUTFIT}
  <g transform="${tilt}"><g class="${head} braid">${BRAID}</g></g>
  ${arms}${prop}${hands}
  <g transform="${tilt}"><g class="${head}">
    <ellipse cx="100" cy="98" rx="47" ry="45" fill="${SKIN}" ${S()}/>
    <ellipse cx="72" cy="119" rx="7.5" ry="4" fill="${BLUSH}" opacity="${blush}"/><ellipse cx="128" cy="119" rx="7.5" ry="4" fill="${BLUSH}" opacity="${blush}"/>
    ${FRECKLES}${eyes}
    <path d="M99.5 117 L101 119.5" ${L(1.6)}/>
    ${m}${FRONT}${brow}${extra}${front}
  </g></g>
  ${fx}</g>`;
}

const simaSvg=p=>`<svg class="p-${p}" viewBox="0 0 200 220" aria-hidden="true">${sima(p)}</svg>`;
