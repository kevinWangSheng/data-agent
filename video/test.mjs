import assert from 'node:assert/strict';
import {test} from 'node:test';
import {execFileSync} from 'node:child_process';
import {clips} from './clips.mjs';
import {edits, fps, length, framesFor, sample, dbtSteps, slackSteps} from './edit.mjs';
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
});

test('FFmpeg paints opaque masks over the entire sensitive area before any zoom or crop',()=>{
  // Change the underlying pixels every frame. Test even those zones excluded from the final crop.
  const cases = [
    ['answer', [0,0,260,1080]], ['chart', [1868,320,52,80]],
    ['org', [612,58,156,30]], ['policy', [612,58,156,30]],
    ['source', [460,810,1000,270]], ['memory', [1120,270,178,34]],
  ];
  for(const [id,[x,y,w,h]] of cases) {
    const chain=filters({...clips[id],crop:[0,0,1920,1080]},1);
    const data = execFileSync('ffmpeg',['-v','error','-f','lavfi','-i','testsrc=size=1920x1080:rate=2',
      '-vf',chain+',crop='+[w,h,x,y].join(':'),'-frames:v','2','-pix_fmt','rgb24','-f','rawvideo','-'],
      {maxBuffer:4*1024*1024});
    assert.ok(data.equals(Buffer.alloc(6*w*h,Buffer.from([38,52,69]))),id);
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
