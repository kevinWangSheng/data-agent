// Seconds in the source. All rectangles are [left, top, width, height] in the
// 1920 x 1080 image, before cropping. Times with no "to" hold a real frame.
const chat = 'chat-query-live.webm';
const settings = 'settings-page.webm';
const settingsTable = [442, 134, 1036, 552]; // End at the divider below skills.dirs.
const evaluation = 'eval-page.webm';
const dbt = {file: 'dbt-run-verifier-failpass.webm', ready: true};

// Only enable a pickup after checking the source, crop and opaque masks.
// Rename the approval file here if the recording is a .mov.
export const clips = {
  // customer_payment_summary, one run from exploration to the verifier grid.
  model: {...dbt, from: 5.2, to: 6.28, crop: [510, 92, 920, 374],
    caption: '用 *dbt* 汇总每位客户的订单和付款'},
  build: {...dbt, from: 31, crop: [512, 94, 916, 310], box: [531, 338, 739, 50],
    caption: '*构建通过*，订单数就一定对吗？'},
  fail: {...dbt, from: 32, crop: [2, 262, 506, 188], box: [12, 399, 486, 26],
    caption: '验证器发现*订单被重复计数*', label: '首次检查'},
  diagnose: {...dbt, from: 39, crop: [512, 726, 916, 184], box: [533, 828, 874, 53],
    caption: '一笔订单分多次付款，*关联后就有多行*'},
  repair: {...dbt, from: 42, crop: [512, 158, 916, 374], box: [533, 390, 872, 75],
    caption: '助手修正模型，*分别汇总订单和付款*', label: '修复模型'},
  rebuild: {...dbt, from: 45, crop: [512, 532, 916, 192], box: [529, 668, 640, 48],
    caption: '重新运行 *dbt*，生成修正后的结果'},
  pass: {...dbt, from: 47, crop: [1436, 600, 480, 240], box: [1446, 670, 458, 23],
    caption: '验证器再次核对，*检查通过*', label: '复查通过'},

  ask:     {file: 'slack-ask.mov', ready: false, from: 0, to: 5, crop: [384, 110, 1440, 864], masks: [],
    caption: '在 *Slack* 提问，直接收到答案', label: '提问查数'},
  propose: {file: 'slack-memory-propose.mov', ready: false, from: 0, to: 5, crop: [384, 110, 1440, 864], masks: [],
    caption: '请助手记住“*VIP 客户*”的定义', label: '提议口径'},
  approve: {file: 'web-memory-approve.webm', ready: false, from: 0, to: 5, crop: [440, 134, 1040, 306],
    masks: [[0, 0, 1920, 132], [1110, 180, 228, 260]],
    caption: '管理员在网页上*批准提议*', label: '网页批准'},
  use:     {file: 'slack-memory-use.mov', ready: false, from: 0, to: 5, crop: [384, 110, 1440, 864], masks: [],
    caption: '新对话沿用*已批准的口径*', label: '新对话复用'},

  type: {file: chat, from: 3.22, to: 7.04, crop: [668, 984, 844, 96],
    caption: '按客户统计订单总额，*画一张柱状图*'},
  wait: {file: chat, from: 7.8, to: 34.46, crop: [666, 84, 848, 150],
    caption: '助手正在*查询数据*', box: [696, 140, 209, 61]},
  answer: {file: chat, from: 38, crop: [688, 86, 482, 334],
    caption: '*按客户汇总*，从高到低列出订单总额', box: [700, 171, 210, 27]},
  chart: {file: chat, from: 42, crop: [690, 630, 800, 322],
    caption: '*Finley* 的订单总额最高', box: [768, 679, 66, 247]},

  login: {file: 'login-page.webm', from: 5.8, to: 9.8, crop: [694, 48, 532, 166],
    caption: '用 *Slack 账号* 登录', box: [762, 124, 396, 40]},
  org: {file: settings, from: 2, crop: settingsTable,
    masks: [[580, 48, 240, 54]], box: [1236, 186, 210, 240],
    caption: '在组织设置里查看*配置来源*'},
  policy: {file: settings, from: 2, crop: settingsTable,
    masks: [[580, 48, 240, 54]], box: [464, 598, 990, 36],
    caption: '沙箱联网开关由*策略锁定*'},
  source: {file: settings, from: 12, crop: [442, 108, 1036, 148],
    // One solid block includes team, allowed users, public URL and admins.
    masks: [[0, 270, 1920, 810]], box: [949, 176, 125, 39],
    caption: '演示数据源仅允许*只读访问*'},
  memory: {file: settings, from: 19, crop: [442, 126, 1036, 274],
    masks: [[0, 0, 1920, 124], [1114, 264, 216, 44]], box: [582, 261, 522, 50],
    caption: '在 *Memory* 查看已批准的业务定义'},

  eng: {file: evaluation, from: 3, crop: [366, 110, 594, 166],
    caption: '*data-eng-bench*　103 题 × 3 次', box: [385, 156, 305, 36]},
  dab: {file: evaluation, from: 3, crop: [960, 110, 594, 166],
    caption: '*DataAgentBench*　盲跑成绩于 2026-12-01 上榜', box: [975, 156, 167, 36]},
  ablation: {file: evaluation, from: 11, crop: [360, 78, 1200, 348],
    caption: '开发集消融实验中，*差异不显著*', box: [382, 362, 614, 58]},
  trials: {file: evaluation, from: 15.48, to: 18.36, crop: [360, 528, 1200, 384],
    caption: '筛选通过的运行，*打开单题回放*', box: [384, 666, 1148, 32], delay: 0.71},
  outline: {file: evaluation, from: 25, crop: [2, 220, 506, 268],
    caption: '沿时间线找到*失败的检查*', box: [12, 398, 486, 27]},
  diff: {file: evaluation, from: 35, crop: [512, 596, 916, 218],
    caption: 'SQL 中增加 *cart_id*，确定并列时的顺序', box: [531, 691, 873, 61]},
  recheck: {file: evaluation, from: 36, crop: [2, 220, 506, 268],
    caption: '同一次运行中，*复查通过*', box: [12, 449, 486, 30]},
};
