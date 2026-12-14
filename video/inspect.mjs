import {execFileSync} from 'node:child_process';
import {mkdirSync} from 'node:fs';
import {edits, fps, length} from './edit.mjs';
import {probe} from './media.mjs';

const args = process.argv.slice(2);
for (const name of args.length ? args : Object.keys(edits)) {
  if (!Object.hasOwn(edits,name)) throw new Error('Unknown edit '+name);
  const video = 'out/'+name+'.mp4';
  const {streams:[stream],format} = probe(video);
  const dir = 'out/review/'+name;
  mkdirSync(dir, {recursive:true});
  const count = length(edits[name])/fps;
  if (Number(format.duration)!==count) throw new Error('Unexpected duration for '+name);
  const ffmpeg = (...args) => execFileSync('ffmpeg', ['-v','error','-y',...args]);
  // Sample halfway through each second. Each numbered sheet runs left to right, top to bottom.
  ffmpeg('-i',video,'-vf','fps=1','-start_number','0',dir+'/%02d.png');
  ffmpeg('-framerate','1','-start_number','0','-i',dir+'/%02d.png',
    '-vf','trim=end_frame='+count+',scale=512:288:flags=lanczos,tile=3x5:nb_frames=15:padding=3:color=0x425059',
    '-fps_mode','passthrough',dir+'/sheet-%d.png');
  console.log(name,stream.width+'×'+stream.height,stream.nb_frames+' frames',format.duration+' s',
    format.size+' bytes',count+' stills in '+dir);
}
