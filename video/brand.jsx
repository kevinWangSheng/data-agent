import React from 'react';
import {AbsoluteFill, Easing, interpolate, useCurrentFrame} from 'remotion';
import {clips} from './clips.mjs';

export const mint = '#74f1cf';
export const mono = 'Menlo, "SF Mono", "DejaVu Sans Mono", monospace';
export const ease = (n, start, end) => interpolate(n, [start, end], [0, 1], {
  easing: Easing.bezier(.22, .84, .26, 1), extrapolateLeft: 'clamp', extrapolateRight: 'clamp',
});

export function Background() {
  return <AbsoluteFill style={{
    background: 'radial-gradient(ellipse at 88% 17%, #133337 0%, transparent 48%), radial-gradient(ellipse at 12% 90%, #172544 0%, transparent 52%), #080f1c',
  }}>
    <AbsoluteFill style={{
      backgroundImage: 'radial-gradient(#91bfc638 1.3px, transparent 1.6px)',
      backgroundSize: '30px 30px', maskImage: 'linear-gradient(110deg, #0008, transparent 40%, #0009)',
    }}/>
  </AbsoluteFill>;
}

export function Mark({size=50}) {
  return <svg width={size} height={size} viewBox="0 0 50 50">
    <path fill="#838aff" d="M2 29l12-7v21L2 50Z"/>
    <path fill="#60bbfc" d="M19 18l12-7v32l-12 7Z"/>
    <path fill={mint} d="M36 7l12-7v43l-12 7Z"/>
  </svg>;
}

export function Header({chapter, progress}) {
  return <div style={{position:'absolute', left:96, right:96, top:60, display:'flex',
    gap:19, alignItems:'center', fontSize:43, fontWeight:650, letterSpacing:-1.5}}>
    <Mark size={48}/>data-agent
    <div style={{marginLeft:'auto', fontSize:32, letterSpacing:1, color:'#e0e9f1', fontWeight:500}}>{chapter}</div>
    <div style={{height:5, width:156, marginLeft:10, background:'#ffffff33', borderRadius:3}}>
      <div style={{height:'100%', width:(progress*100)+'%', background:mint, borderRadius:3}}/>
    </div>
  </div>;
}

// Extrude the three strokes of the wordmark along the same isometric grid.
function Sculpture({end}) {
  const f = useCurrentFrame();
  const colors = [
    ['#b7aeff','#8a7aff','#4b46dd','#252060'],
    ['#abdfff','#73cdff','#367ced','#153371'],
    ['#bcffe8','#64ffd2','#17ac98','#095563'],
  ];
  return <svg width="1040" height="1080" viewBox="0 0 1040 1080" style={{
    position:'absolute', right:end?-126:0, transform:end?'scale(.82)':'none'}}>
    <defs>
      <radialGradient id="halo">
        <stop stopColor="#2eedda" stopOpacity=".17"/><stop offset="1" stopColor="#2eedda" stopOpacity="0"/>
      </radialGradient>
    </defs>
    <circle cx="556" cy="550" r="495" fill="url(#halo)"/>
    <g transform="translate(552,790) scale(1 .52) rotate(45)" stroke="#a7dbff" opacity=".19">
      {Array.from({length:19}, (_,i) => <path key={i} d={`M${(i-9)*54} -486v972 M-486 ${(i-9)*54}h972`} />)}
    </g>
    {colors.map(([light, bright, mid, dark], i) => {
      const h = (188+i*148) * (.58+.42*ease(f,i*4,29+i*4));
      const x = 308+i*224;
      const y = 865-i*55;
      return <g key={i} transform={`translate(${x},${y})`}>
        <defs>
          <linearGradient id={'face'+i} x1="0" y1="0" x2=".85" y2="1">
            <stop stopColor={bright}/><stop offset=".4" stopColor={mid}/><stop offset="1" stopColor={dark}/>
          </linearGradient>
          <linearGradient id={'side'+i} x1="0" y1="0" x2=".2" y2="1">
            <stop stopColor={mid}/><stop offset=".6" stopColor={dark}/><stop offset="1" stopColor="#0c1932"/>
          </linearGradient>
        </defs>
        <path d="M-143 -54l143-74 143 74L0 20Z" fill="#07101d" opacity=".5" stroke={mid} strokeWidth="2"/>
        <g transform={`translate(0,-${h})`} strokeLinejoin="round">
          <path d={`M-100 -52L0 0v${h}l-100 -52Z`} fill={`url(#face${i})`} stroke={bright} strokeWidth="1.6"/>
          <path d={`M0 0L100 -52v${h}L0 ${h}Z`} fill={`url(#side${i})`} stroke={mid} strokeWidth="1.6"/>
          {Array.from({length:Math.floor(h/13)}, (_,j) =>
            <path key={j} d={`M-99 ${j*13-51}l99 51 99-51`} stroke={light} fill="none" opacity={.12+.12*j*13/h}/>)}
          <path d="M-100 -52L0-104 100-52 0 0Z" fill={bright} stroke={light} strokeWidth="2"/>
          <path d="M-100 -52L0-104 100-52 0 0Z" fill={light} opacity=".42"/>
          <path d="M-99 -51L0 0 99-51" fill="none" stroke="#fff" strokeWidth="3"/>
          <path d={`M0 1v${h}`} stroke={light} strokeWidth="2" opacity=".8"/>
        </g>
      </g>;
    })}
  </svg>;
}

export function Title({end=false}) {
  const f = useCurrentFrame();
  const enter = ease(f,0,18);
  const line = (i) => ({
    opacity:.18+.82*ease(f,3*i,18+3*i),
    transform:'translateY('+(1-ease(f,3*i,18+3*i))*26+'px)',
  });
  return <AbsoluteFill>
    <Sculpture end={end}/>
    <div style={{position:'absolute', left:132, top:end?196:300,
      transform:'translateX('+(enter-1)*28+'px)'}}>
      <div style={{display:'flex',alignItems:'center',gap:28,fontSize:end?100:145,fontWeight:700,letterSpacing:-6}}>
        <Mark size={end?98:130}/>data-agent
      </div>
      {end ? <>
        <div style={{...line(1),fontFamily:mono,fontSize:60,marginTop:72,letterSpacing:-2}}>
          <span style={{color:mint}}>$</span> docker compose up
        </div>
        {[['GitHub','github.com/kevinWangSheng/data-agent'],
          ['在线回放','kevinwangsheng.github.io/data-agent/']].map(([label,url],i) =>
          <div style={{...line(i+2), marginTop:50}} key={label}>
            <div style={{color:mint,fontSize:33,fontWeight:600,marginBottom:7}}>{label}</div>
            <div style={{fontSize:49,letterSpacing:-.6,fontWeight:500}}>{url}</div>
          </div>)}
      </> : <>
        <div style={{...line(1), marginTop:34,fontSize:58,letterSpacing:.4,fontWeight:550}}>开源、可自托管的数据助手</div>
        <div style={{...line(2), marginTop:94, display:'flex',gap:24,alignItems:'center', fontSize:46,color:mint,fontWeight:530}}>
          <span style={{height:4,width:72,background:mint}}/>{clips.type.caption.replaceAll('*','')}
        </div>
      </>}
    </div>
  </AbsoluteFill>;
}
