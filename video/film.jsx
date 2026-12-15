import React from 'react';
import {AbsoluteFill, Composition, Img, registerRoot, Sequence, staticFile, useCurrentFrame, useVideoConfig} from 'remotion';
import {Background, ease, Header, mint, mono, Title} from './brand.jsx';
import {clips} from './clips.mjs';
import {dbtSteps, edits, fps, framesFor, length, sample, screenScale, slackSteps} from './edit.mjs';

function Caption({text, fontSize=68}) {
  return <div style={{fontSize, lineHeight:1.3, fontWeight:600, letterSpacing:-.8, whiteSpace:'pre'}}>
    {text.split('*').map((t,i) => <span key={i} style={{color:i%2?mint:'inherit'}}>{t}</span>)}
  </div>;
}

function Highlight({clip, frame, frames}) {
  const [x, y, w, h] = clip.box;
  const [l, t, width, height] = clip.crop;
  const s = Math.round((clip.delay ?? .17)*frames);
  const k = ease(frame, s, s+13);
  return <div style={{
    position:'absolute', left:100*(x-l)/width+'%', top:100*(y-t)/height+'%',
    width:100*w/width+'%', height:100*h/height+'%', borderRadius:10,
    boxShadow:'0 0 0 5px #00695e, 0 0 0 9999px rgba(19,31,46,.09)',
    opacity:k, transform:'scale('+(1+.018*(1-k))+')',
  }}/>;
}

const shadow = '0 30px 70px #0006, 0 0 0 2px #dafdff48, 0 0 0 12px #a2d9fa0f';
function Screen({id, frames}) {
  const f = useCurrentFrame();
  const clip = clips[id];
  const [, , w, h] = clip.crop;
  const scale = screenScale(clip.crop);
  const index = clip.to ? sample(f, frames, framesFor(id)) : 1;
  const enter = ease(f,0,14);
  const slack = slackSteps.includes(id);
  const size = h*scale < 490 && id !== "dab" && id !== "diff" ? 78 : 66;
  return <AbsoluteFill style={{justifyContent:'center', alignItems:'center', paddingTop:slack?232:90,
      gap:h*scale < 490 ? 94 : 55}}>
    <div style={slack ? {position:'absolute',top:166} :
      {opacity:.6+enter*.4,transform:'translateY('+(1-enter)*18+'px)'}}>
      <Caption text={clip.caption} fontSize={slack?66:size}/>
    </div>
    {clip.note && <div style={{position:'absolute', top:263, padding:'5px 24px', borderRadius:16,
      background:'#74f1cf15', border:'2px solid #74f1cf55', color:mint, fontSize:42,
      fontWeight:600, lineHeight:1.25, whiteSpace:'nowrap'}}>{clip.note}</div>}
    <div style={{
      position:'relative', borderRadius:24, overflow:'hidden', boxShadow:shadow,
      width:Math.round(w*scale), height:Math.round(h*scale),
      transform:id === 'policy' || id === 'approved' ? undefined : 'translateY('+(1-enter)*28+'px) scale('+(.976+.024*enter)+')',
    }}>
      <Img src={staticFile(id+'-'+index+'.png')} style={{width:'100%', height:'100%',display:'block'}}/>
      {clip.box && <Highlight clip={clip} frame={f} frames={frames}/>}
    </div>
    {id === 'wait' && <div style={{position:'absolute', top:895, color:'#b9cddd', fontSize:34}}>
      等待过程已加速
    </div>}
  </AbsoluteFill>;
}

function Placeholder({id,frames}) {
  const f = useCurrentFrame();
  const steps = dbtSteps.includes(id) ? dbtSteps : slackSteps;
  const at = steps.indexOf(id);
  const width = 1300/(steps.length-1);
  const reveal = ease(f,0,14);
  return <AbsoluteFill style={{alignItems:'center', justifyContent:'center', paddingTop:28}}>
    <div style={{fontSize:46, fontWeight:500, color:'#b5c5d6', marginBottom:28}}>
      待补：{steps === dbtSteps?'dbt 验证闭环':'Slack 与 Memory '}录屏
    </div>
    <div style={{transform:'translateY('+(1-reveal)*20+'px)', opacity:.5+.5*reveal}}>
      <Caption text={clips[id].caption} fontSize={84}/>
    </div>
    <div style={{position:'relative', width:1300, marginTop:153, height:82}}>
      <div style={{height:3, background:'#354452'}}>
        <div style={{height:3, width:width*(Math.max(at-1,0)+(at?reveal:0)),background:mint}}/>
      </div>
      {steps.map((key,i) => <div key={key} style={{position:'absolute', width:300, left:i*width-150, top:-10,
          display:'flex',flexDirection:'column',alignItems:'center',gap:28}}>
        <div style={{width:22,height:22,borderRadius:11,background:i<=at?mint:'#648096',
          boxShadow:i===at?'0 0 0 12px #133e41, 0 0 36px #6dedd979':'0 0 0 6px #101d2b'}}/>
        <div style={{fontSize:39, letterSpacing:1,fontWeight:500,color:i===at?mint:'#a6b8ca'}}>{clips[key].label}</div>
      </div>)}
      <div style={{position:'absolute',width:150,height:3,top:106,left:width*at-75}}>
        <div style={{width:100*(f+1)/frames+'%',height:3,background:mint}}/>
      </div>
    </div>
  </AbsoluteFill>;
}

function Terminal({output}) {
  const f = useCurrentFrame();
  const {ps, name, status, curl, result} = output;
  const command = (s, start) => {
    const count = Math.max(0,Math.min(s.length, Math.round((f-start)*2)));
    return <div style={{color:'#f7faff'}}><span style={{color:mint}}>{s.slice(0,1)}</span>{s.slice(1,count)}
      {count<s.length && <span style={{background:mint,color:mint}}>_</span>}</div>;
  };
  return <AbsoluteFill style={{alignItems:'center',justifyContent:'center',gap:60,paddingTop:86}}>
    <Caption text={f<68?'用 *Docker Compose* 查看部署状态':'健康检查返回 *ready*'}/>
    <div style={{width:1600, borderRadius:28,boxShadow:shadow, background:'#080e18',overflow:'hidden'}}>
      <div style={{height:86,padding:'0 46px',background:'#192534',display:'flex',alignItems:'center',gap:15}}>
        {['#ff847b','#ffcb67','#75deb2'].map(color=>
          <div key={color} style={{width:20,height:20,borderRadius:10, background:color}}/>)}
        <span style={{fontSize:30, marginLeft:20,color:'#c4d3df'}}>终端输出节选</span>
      </div>
      <div style={{fontFamily:mono,fontSize:43,padding:'56px 62px',height:500,lineHeight:1.62,whiteSpace:'pre'}}>
        {command(ps, -4)}
        <div style={{opacity:ease(f,22,28),color:'#adbfd2'}}>{'NAME'.padEnd(30)}STATUS</div>
        <div style={{opacity:ease(f,22,28)}}>{name.padEnd(30)}<span style={{color:mint}}>{status}</span></div>
        <div style={{marginTop:52, opacity:f>=68?1:0}}>
          {command(curl.replace('http://127.0.0.1:', 'http://localhost:'),68)}
          <div style={{opacity:ease(f,87,93),color:mint}}>{result}</div>
        </div>
      </div>
    </div>
  </AbsoluteFill>;
}

function Scene({shot, start, output, total}) {
  const f = useCurrentFrame();
  const {id, frames, chapter} = shot;
  if (id==='intro' || id==='outro') return <Title end={id==='outro'}/>;
  return <>
    <Header chapter={chapter} progress={(start+f+1)/total}/>
    {id==='terminal' ? <Terminal output={output}/> :
      clips[id].ready===false ? <Placeholder id={id} frames={frames}/> : <Screen id={id} frames={frames}/>}
  </>;
}

function Film({name, output}) {
  const shots = edits[name];
  const {durationInFrames} = useVideoConfig();
  const f = useCurrentFrame();
  // Keep title cards, captions and footage on the same exact frame boundaries.
  return <AbsoluteFill style={{backgroundColor:'#080f1c', color:'#f6f9ff',
    fontFamily:'"Helvetica Neue", Arial, "PingFang SC", "Noto Sans CJK SC", sans-serif'}}>
    <Background/>
    {shots.map((shot,i) => {
      const start = length(shots.slice(0,i));
      return <Sequence key={shot.id} from={start} durationInFrames={shot.frames}>
        <Scene shot={shot} start={start} output={output} total={durationInFrames}/>
      </Sequence>;
    })}
    {shots.map((s,i) => {
      if (i===0 || shots[i-1].chapter===s.chapter) return null;
      const distance = Math.abs(length(shots.slice(0,i))-f);
      return distance<8 ? <AbsoluteFill key={s.id} style={{backgroundColor:'#091323',
        opacity:.58*(1-distance/8)**2}}/> : null;
    })}
    <AbsoluteFill style={{backgroundColor:'#080f1c',opacity:.35*ease(f,durationInFrames-7,durationInFrames)}}/>
  </AbsoluteFill>;
}

function Root() {
  return Object.entries(edits).map(([name,shots]) =>
    <Composition key={name} id={name} component={Film} fps={fps}
      width={1920} height={1080} durationInFrames={length(shots)} defaultProps={{name,output:{}}}/>);
}
registerRoot(Root);
