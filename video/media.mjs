import {execFileSync} from 'node:child_process';
import {readFileSync} from 'node:fs';
import {join} from 'node:path';
import {clips} from './clips.mjs';
import {fps, framesFor, screenScale} from './edit.mjs';

const input = '../runs/video-raw';
export const probe = file => JSON.parse(execFileSync('ffprobe', [
  '-v', 'error', '-show_entries', 'stream=width,height,codec_name,nb_frames:format=duration,size', '-of', 'json', file,
], {encoding: 'utf8'}));

function rectangle([x, y, w, h]) {
  if (![x,y,w,h].every(Number.isInteger) || x < 0 || y < 0 || w < 1 || h < 1 ||
      x + w > 1920 || y + h > 1080) throw new Error('Invalid 1920 × 1080 rectangle');
}

// Each patch copies [source rectangle, destination point, optional vertical flip]
// from the same masked frame. Split once so later copies never read earlier ones.
function patchesFilter(patches) {
  if (!patches.length) return [];
  const layers = patches.map(([source,[left,top],flip],i) => {
    const [x,y,w,h] = source;
    rectangle(source);
    rectangle([left,top,w,h]);
    return `[src${i}]crop=${w}:${h}:${x}:${y}${flip==='vflip'?',vflip':''}[part${i}];`+
      `[base${i}][part${i}]overlay=${left}:${top}:format=rgb`+
      (i+1<patches.length ? `[base${i+1}];` : '');
  });
  const sources = patches.map((_,i)=>`[src${i}]`).join('');
  return [`split=${patches.length+1}[base0]${sources};`+layers.join('')];
}

export function filters({file, from, to, crop, masks = [], patches = [], box}, frames) {
  if (!/^[\w.-]+\.(mov|webm|mp4)$/i.test(file) || !Number.isFinite(from) || from < 0 ||
      (to !== undefined && (!Number.isFinite(to) || to <= from))) throw new Error('Invalid recording or range');
  [crop,...masks].forEach(rectangle);
  if (box) {
    rectangle(box);
    if (box[0] < crop[0] || box[1] < crop[1] || box[0]+box[2] > crop[0]+crop[2] ||
        box[1]+box[3] > crop[1]+crop[3]) throw new Error('Highlight outside crop');
  }
  const [x,y,w,h] = crop;
  const blocks = [[1860, 280, 60, 160], ...masks];
  if (file === 'chat-query-live.webm') blocks.push([0, 0, 272, 1080]);
  // Burn in the safeguards before cropping. Camera movement never sees the raw image.
  return [
    ...(to ? ['settb=AVTB', 'setpts=(PTS-STARTPTS)*'+(frames/fps/(to-from)),
      'fps='+fps+':start_time=0:round=near', 'tpad=stop_mode=clone:stop='+frames] : []),
    'scale=1920:1080:flags=lanczos', 'setsar=1', 'format=rgb24',
    ...blocks.map(([l,t,width,height,color='263445']) => {
      if (!/^[0-9a-f]{6}$/i.test(color)) throw new Error('Expected an opaque RGB mask');
      return 'drawbox=x='+l+':y='+t+':w='+width+':h='+height+':color=0x'+color+'@1:t=fill';
    }),
    ...patchesFilter(patches),
    'crop='+[w,h,x,y].join(':'),
  ].join(',');
}

export function prepare(id, dir, source = input) {
  const clip = clips[id];
  if (!clip || clip.ready === false) return;
  const frames = clip.to ? framesFor(id) : 1;
  let filter = filters(clip, frames);
  // Upscale small recorded glyphs once at the settled display size.
  if (['approve','approved','askAnswer','pending','useAnswer'].includes(id)) {
    const scale = screenScale(clip.crop);
    const [,,w,h] = clip.crop;
    filter += `,scale=${Math.round(w*scale)}:${Math.round(h*scale)}:flags=lanczos,setsar=1`;
  }
  const path = join(source, clip.file);
  const {format, streams} = probe(path);
  const video = streams.find(s => s.width);
  if (!video || Math.abs(video.width/video.height - 16/9) > 0.025 ||
      clip.from >= Number(format.duration) || (clip.to && clip.to > Number(format.duration))) throw new Error('Check dimensions and time range of '+id);
  execFileSync('ffmpeg', [
    '-hide_banner', '-loglevel', 'error', '-ss', String(clip.from),
    ...(clip.to ? ['-t', String(clip.to-clip.from)] : []), '-i', path,
    ...(clip.to ? ['-t', String(frames/fps)] : []),
    '-an', '-vf', filter, '-frames:v', String(frames), '-fps_mode', 'passthrough',
    '-compression_level', '2', join(dir, id+'-%d.png'),
  ]);
  // A missing last frame must stop the build instead of silently changing the cut.
  readFileSync(join(dir, id+'-'+frames+'.png'));
}

export function terminal() {
  const lines = readFileSync(join(input, 'deploy-terminal.txt'), 'utf8').split(/\r?\n/);
  const ps = lines.find(l => l.startsWith('$ docker compose '));
  const row = lines.find(l => l.startsWith('data-agent-data-agent-'));
  const curl = lines.find(l => l.startsWith('$ curl http://127.0.0.1:'));
  const result = lines.find(l => l === '{"ready":true}');
  if (!ps || !curl || !result || !row?.includes('(healthy)')) throw new Error('Unexpected deploy-terminal.txt');
  const [name,,,,,status] = row.split(/\s{2,}/);
  if (!status?.includes('(healthy)')) throw new Error('Missing Docker status');
  return {ps, name, status, curl, result};
}
