import assert from 'node:assert/strict';
import {test} from 'node:test';
import {execFileSync} from 'node:child_process';
import {clips} from './clips.mjs';
import {edits, fps, length, framesFor, sample, dbtSteps, screenScale, slackSteps} from './edit.mjs';
import {filters, prepare} from './media.mjs';

test('five edits, exact main boundaries, upload durations',()=>{
  assert.equal(Object.keys(edits).length,5);
  assert.equal(length(edits.main),59*fps);
  for(const shots of Object.values(edits).slice(1)) {
    assert.ok(length(shots)>=15*fps && length(shots)<=30*fps);
  }
  const start = id => length(edits.main.slice(0,edits.main.findIndex(s=>s.id===id))) / fps;
  assert.deepEqual(['intro','type','fail','ask','eng','outro'].map(start), [0,4,20,32,42,54]);
  assert.deepEqual(edits['clip-1-verifier'].map(s=>s.id).filter(id=>dbtSteps.includes(id)),dbtSteps);
  assert.deepEqual(edits['clip-2-slack-memory'].map(s=>s.id),slackSteps);
});

test('both settings shots end between skills.dirs and the next input',()=>{
  for (const id of ['org','policy']) {
    const [,top,,height] = clips[id].crop;
    // At 2s the row divider is at y=685 and the next input starts at y=692.
    assert.ok(top+height>=685 && top+height<=692,id);
  }
});

test('Slack cuts use six real recordings, omit the waits and keep only the channel or thread',()=>{
  const sources = new Set(slackSteps.map(id=>clips[id].file));
  assert.deepEqual(sources,new Set(['slack-ask.webm','slack-ask-answer.webm',
    'slack-memory-propose.webm','web-memory-approve.webm','slack-memory-use.webm',
    'slack-memory-use-answer.webm']));
  for (const id of slackSteps) {
    const {ready,file,crop:[x,y,w,h]} = clips[id];
    assert.equal(ready,true,id);
    if (!file.startsWith('slack-')) continue;
    // The last Slack capture uses only the upper-left 1440 × 810 of the canvas.
    const smaller = file.startsWith('slack-memory-use');
    assert.ok(x>=513 && y>=128 && y+h<=(smaller?766:1024),id);
    if (id==='askAnswer' || id==='useAnswer') {
      // Leave a margin beyond the code block without reaching Slack's outer frame.
      const border = smaller ? 1418 : 1891;
      assert.ok(x+w>=border+9 && x+w<=(smaller?1436:1916),id);
    } else assert.ok(smaller ? x+w<=1408 : x+w<=1860 || y>=440,id);
  }
  assert.ok(clips.ask.from>=1.7 && clips.ask.to<=7.4 && clips.ask.crop[1]>=870);
  assert.ok(clips.propose.to<=8.2 && clips.pending.from>=343.7);
  assert.equal(clips.pending.note,clips.propose.note);
  assert.match(clips.pending.note,/Slack 约 5 分钟后显示回复.*等待已加速/);
  // During the click the pending card briefly moves down by one table row.
  assert.ok(clips.approve.to<=5.28 && clips.approved.from>=5.64);
  for(const shots of [edits.main,edits['clip-2-slack-memory']]) {
    assert.deepEqual(shots.filter(s=>slackSteps.includes(s.id)).map(s=>s.id),slackSteps);
  }
});

test('Memory shows the full approval action and readable definition on both sides of the cut',()=>{
  for (const id of ['approve','approved']) {
    const [x,y,w,h] = clips[id].crop;
    assert.ok(12 * screenScale(clips[id].crop) * .976 >= 24,id);
    assert.ok(x<=477 && x+w>=1110,id);
    assert.ok(id==='approve' ? y<=290 && y+h>=439 : y<=288 && y+h>=388,id);
  }
});

test('every crop, focus box and future take fits and both cuts reach the last frame',()=>{
  for (const {id,frames} of Object.values(edits).flat()) {
    if (['intro','outro','terminal'].includes(id)) continue;
    const clip=clips[id];
    assert.ok(clip.caption);
    const n=framesFor(id);
    assert.doesNotThrow(()=>filters(clip,n));
    assert.equal(sample(0,frames,n),1);
    assert.equal(sample(frames-1,frames,n),n);
    assert.equal(sample(frames-1,frames,1),1);
  }
  assert.throws(()=>filters({...clips.type,from:8},82));
  assert.throws(()=>filters({...clips.type,crop:[15,0,1920,1080]},82));
  assert.throws(()=>filters({...clips.type,masks:[[0,0,10,10,'ffffff80']]},82));
  assert.throws(()=>filters({...clips.type,patches:[[[0,0,10,10],[1915,0]]]},82));
});

test('FFmpeg paints opaque masks over the entire sensitive area before any zoom or crop',()=>{
  // Change the underlying pixels every frame. Test even those zones excluded from the final crop.
  const cases = [
    ['answer', [0,0,260,1080]], ['chart', [1868,320,52,80]],
    ['org', [612,58,156,30]], ['policy', [612,58,156,30]],
    ['source', [460,810,1000,270]], ['memory', [1120,270,178,34]],
    ['ask', [573,360,1067,75]], ['askAnswer', [1410,776,432,46]],
    ['propose', [573,360,1067,75]], ['pending', [1414,774,430,40]],
    ['approve', [1127,250,132,20]], ['approve', [567,385,118,13]],
    ['approve', [811,385,118,13]], ['approved', [1127,250,132,20]],
    ['approved', [1127,299,132,20]], ['use', [1020,518,370,48]],
    ['useAnswer', [1048,498,342,42]], ['useAnswer', [1412,244,22,34]],
  ];
  for(const [id,[x,y,w,h]] of cases) {
    // The translation button is first covered, then replaced with a clean edge.
    const chain=filters({...clips[id],to:undefined,patches:[],crop:[0,0,1920,1080]},1);
    const data = execFileSync('ffmpeg',['-v','error','-f','lavfi','-i','testsrc=size=1920x1080:rate=2',
      '-vf',chain+',crop='+[w,h,x,y].join(':'),'-frames:v','2','-pix_fmt','rgb24','-f','rawvideo','-'],
      {maxBuffer:4*1024*1024});
    const card = ['approve','approved','memory'].includes(id);
    assert.ok(data.equals(Buffer.alloc(6*w*h,Buffer.from(card?[251,249,245]:[38,52,69]))),id);
  }
});

test('reframing preserves by, from, both lines of the proposal and the Slack code block edges',()=>{
  // Use a nonuniform pattern so a misplaced crop cannot pass on equal solid pixels.
  const source = Buffer.alloc(1920*1080*3,Buffer.from(Array.from({length:251},(_,i)=>i)));
  const input = Buffer.concat([Buffer.from('P6\n1920 1080\n255\n'),source]);
  const cases = {
    approve: [
      [551,385,13,13,551,385],[784,385,24,13,784,385],
      [488,361,560,15,488,341],[1052,361,250,15,488,361],
    ],
    askAnswer: [[1886,535,12,80,1886,302,-1],[1886,448,12,58,1886,382]],
    useAnswer: [[1412,333,12,19,1412,267,-1]],
  };
  for (const [id,regions] of Object.entries(cases)) {
    const clip = clips[id];
    const [x,y,w] = clip.crop;
    const pixels = execFileSync('ffmpeg',['-v','error','-f','image2pipe','-c:v','ppm',
      '-i','-','-vf',filters({...clip,to:undefined},1),'-frames:v','1','-pix_fmt','rgb24','-f','rawvideo','-'],
      {input,maxBuffer:source.length});
    for(const [l,t,width,height,left,top,step=1] of regions) {
      for(let row=0;row<height;row++) {
        const a=3*((t+row*step)*1920+l), b=3*((top+row-y)*w+left-x);
        assert.ok(pixels.subarray(b,b+3*width).equals(source.subarray(a,a+3*width)),id+' at '+l+','+t);
      }
    }
  }
});

test('the three verification phases use one continuous run, distinct from the evaluation',()=>{
  const files = edits['clip-1-verifier'].map(({id})=>clips[id].file);
  assert.equal(new Set(files).size,1);
  assert.ok(!files.includes(clips.outline.file));
  const speed = (clips.wait.to-clips.wait.from)*fps/framesFor('wait');
  assert.ok(speed>=8 && speed<=10);
});

test('a configured MOV reaches the last frame with a solid mask in main and short', async () => {
  const {mkdirSync, mkdtempSync, rmSync} = await import('node:fs');
  mkdirSync('out',{recursive:true});
  const dir = mkdtempSync('out/.movie-test-');
  const original = clips.ask;
  try {
    execFileSync('ffmpeg', ['-v','error','-f','lavfi','-i','testsrc2=size=640x360:rate=30',
      '-t','1','-c:v','libx264',dir+'/sample.mov']);
    clips.ask = {file:'sample.mov',ready:true,from:0,to:1,crop:[400,100,240,132],masks:[[440,132,144,64]]};
    prepare('ask',dir,dir);
    for (const n of [1,framesFor('ask')]) {
      const pixels = execFileSync('ffmpeg',['-v','error','-i',dir+'/ask-'+n+'.png',
        '-vf','crop=144:64:40:32','-pix_fmt','rgb24','-f','rawvideo','-']);
      assert.ok(pixels.equals(Buffer.alloc(3*144*64,Buffer.from([38,52,69]))));
    }
  } finally {
    clips.ask = original;
    rmSync(dir,{recursive:true,force:true});
  }
});
