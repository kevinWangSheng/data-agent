import {execFileSync} from 'node:child_process';
import {mkdirSync, mkdtempSync, renameSync, rmSync} from 'node:fs';
import {join, resolve} from 'node:path';
import {bundle} from '@remotion/bundler';
import {getCompositions, openBrowser, renderMedia, renderStill} from '@remotion/renderer';
import {clips} from './clips.mjs';
import {edits, fps, length} from './edit.mjs';
import {prepare, probe, terminal} from './media.mjs';

const out = resolve('out');
mkdirSync(out, {recursive:true});
const stills = process.argv.includes('--stills');
const args = process.argv.slice(2).filter(a=>a!=='--stills');
const names = args.length ? args : Object.keys(edits);
for (const name of names) if (!Object.hasOwn(edits, name)) throw new Error('Unknown edit '+name);
const work = mkdtempSync(join(out,'.render-'));
const assets = join(work,'assets');
mkdirSync(assets);
process.env.TMPDIR = process.env.TMP = process.env.TEMP = work;

async function main() {
  const ids = new Set(names.flatMap(name=>edits[name].map(s=>s.id)));
  for (const id of ids) {
    if (clips[id]?.ready===false) console.log('待补',id,clips[id].file);
    prepare(id,assets);
  }
  const inputProps = {output:ids.has('terminal')?terminal():{}};
  const serveUrl = await bundle({entryPoint:resolve('film.jsx'),publicDir:assets,
    outDir:join(work,'bundle'),symlinkPublicDir:true});
  const browser = await openBrowser('chrome');
  try {
    const options = {serveUrl, puppeteerInstance:browser, inputProps};
    const compositions = await getCompositions(serveUrl,{inputProps,puppeteerInstance:browser});
    for (const name of names) {
      const composition = compositions.find(c=>c.id===name);
      const shots = edits[name];
      if (stills) {
        const dest = join(out,'stills');
        mkdirSync(dest,{recursive:true});
        for (const [i, shot] of shots.entries()) {
          const frame = length(shots.slice(0,i))+Math.floor(shot.frames*.81);
          await renderStill({...options,composition,frame,scale:.625,
            output:join(dest,shot.id+'.png'),imageFormat:'png'});
          console.log(shot.id,frame);
        }
        continue;
      }
      const tmp = join(work,name+'.mp4');
      let last = -1;
      await renderMedia({...options, composition, outputLocation:tmp, codec:'h264', muted:true,
        concurrency:4, imageFormat:'jpeg', jpegQuality:98, crf:16, pixelFormat:'yuv420p',
        onProgress:({progress})=>{
          const step = Math.floor(10*progress);
          if (step>last) {last=step;console.log(name,step*10+'%');}
        }});
      // Fast-start MP4 for inline playback. Re-encode only if the upload cap requires it.
      const cap = name!=='main' && Number(probe(tmp).format.size)>10000000;
      const file = join(work,'final.mp4');
      execFileSync('ffmpeg',['-v','error','-i',tmp,'-an',
        ...(cap ? ['-c:v','libx264','-crf','19','-maxrate','2350k','-bufsize','3000k'] : ['-c','copy']),
        '-movflags','+faststart',file]);
      const {streams, format} = probe(file);
      const v = streams[0];
      if (streams.length!==1 || v.codec_name!=='h264' || v.width!==1920 || v.height!==1080 ||
          Number(v.nb_frames)!==length(shots) || Number(format.duration)!==length(shots)/fps ||
          (name!=='main' && Number(format.size)>10000000)) throw new Error('Invalid output '+name);
      renameSync(file,join(out,name+'.mp4'));
      console.log(name,v.width+'x'+v.height,format.duration+' s',format.size+' bytes');
    }
  } finally {
    await browser.close({silent:true});
  }
}
try { await main(); } finally { rmSync(work,{recursive:true,force:true}); }
