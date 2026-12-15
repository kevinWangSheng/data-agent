import {clips} from './clips.mjs';

export const fps = 25;
export const screenScale = ([,,w,h]) => Math.min(1670/w, 690/h, 2.84);
export const dbtSteps = ['fail', 'repair', 'pass'];
// Fraction of each step spent on the action before cutting to its result.
const slackPairs = [
  ['ask', 'askAnswer', .38], ['propose', 'pending', .48],
  ['approve', 'approved', .5], ['use', 'useAnswer', .32],
];
export const slackSteps = slackPairs.flatMap(([action,result])=>[action,result]);
const shot = (id, seconds, chapter) => ({id, frames: Math.round(seconds * fps), chapter});
const dbt = (seconds) => dbtSteps.map(id => shot(id, seconds, 'dbt 验证闭环'));
const slack = (seconds) => slackPairs.flatMap(([action,result,fraction],i) => {
  const frames = Math.round((i+1)*seconds*fps) - Math.round(i*seconds*fps);
  const cut = Math.round(frames*fraction);
  const chapter = 'Slack 与 Memory';
  return [{id:action,frames:cut,chapter}, {id:result,frames:frames-cut,chapter}];
});
const query = (id, seconds) => shot(id, seconds, '对话查数');
const deploy = (id, seconds) => shot(id, seconds, '部署与设置');
const evaluate = (id, seconds) => shot(id, seconds, '评测与回放');
const scores = [evaluate('eng', 4), evaluate('dab', 4), evaluate('ablation', 4)];

export const edits = {
  'main': [
    shot('intro', 4),
    query('type', 3.28), query('wait', 2.72), query('answer', 5), query('chart', 5),
    ...dbt(4), ...slack(2.5), ...scores, shot('outro', 5),
  ],
  'clip-1-verifier': clips.fail.ready ? [
    ['model', 3], ['build', 3], ['fail', 3], ['diagnose', 4], ['repair', 5], ['rebuild', 3], ['pass', 4],
  ].map(([id, seconds]) => shot(id, seconds, 'dbt 验证闭环')) : dbt(6),
  'clip-2-slack-memory': slack(5),
  'clip-3-deploy-settings': [
    deploy('terminal', 6), deploy('login', 4), deploy('org', 3), deploy('policy', 3),
    deploy('source', 3), deploy('memory', 4),
  ],
  'clip-4-evals': [
    ...scores, evaluate('trials', 4), evaluate('outline', 3), evaluate('diff', 5), evaluate('recheck', 3),
  ],
};
export const length = shots => shots.reduce((sum, s) => sum + s.frames, 0);
export const framesFor = id => Math.max(...Object.values(edits).flat().filter(s => s.id === id).map(s => s.frames));
export const sample = (frame, frames, count) => Math.round(frame * (count - 1) / (frames - 1)) + 1;
