# data-agent 展示视频

从仓库根目录执行以下命令，依次生成五个无声 H.264 MP4。第一次安装和下载 Remotion 的无头浏览器需要联网。之后可复用依赖和浏览器缓存。

```sh
pnpm --dir video install --frozen-lockfile && pnpm --dir video render
```

本机使用 Node.js 24、pnpm 10.33.0、FFmpeg 和 ffprobe 8.1.2。Remotion、renderer 和 bundler 均锁定为 4.0.549。中文用系统的苹方，其他平台可安装 Noto Sans CJK SC。[Remotion 许可](https://www.remotion.dev/pricing)允许个人免费使用。

素材放在仓库根目录的 `runs/video-raw/`，清单见该目录的 `manifest.md`。脚本只在本地读取文件。保留 `video/record/` 作为独立录屏工程，剪辑不调用录屏脚本。原始录屏、`node_modules/` 和 `out/` 均不进 Git。

| 输出到 `video/out/` | 时长 | 内容 |
| --- | ---: | --- |
| `main.mp4` | 59 秒 | 0–4 片头，4–20 查数，20–32 dbt，32–42 Slack 与 Memory，42–54 评测，54–59 项目入口 |
| `clip-1-verifier.mp4` | 25 秒 | 构建通过后，验证器发现重复计数，助手修正模型并重新验证 |
| `clip-2-slack-memory.mp4` | 20 秒 | Slack 提问、提议口径、网页批准、新对话复用 |
| `clip-3-deploy-settings.mp4` | 23 秒 | 容器状态与健康检查、Slack 登录页、配置来源、策略、数据源和记忆 |
| `clip-4-evals.mp4` | 27 秒 | 两个分数、消融图、筛选开发集试次、查看单题修复和复查 |

## 补录和替换

只编辑 [clips.mjs](./clips.mjs) 中的素材映射。编排和成片时长由 [edit.mjs](./edit.mjs) 管理。当前主片 32–42 秒与短片②保留“待补”画面。

| 映射 | 素材 |
| --- | --- |
| `ask` | `slack-ask.mov` |
| `propose` | `slack-memory-propose.mov` |
| `approve` | `web-memory-approve.webm`，按实际扩展名填写 |
| `use` | `slack-memory-use.mov` |
| `dbt` | 已接入 `dbt-run-verifier-failpass.webm`。将共享的 `dbt.ready` 设为 `false` 可恢复三个占位镜头和 18 秒短片① |

1. 按实际录屏更新 `file`、起止秒数 `from`、`to`，以及 `caption`。省略 `to` 会定格在 `from` 处。星号包围的文字用强调色显示。主片和短片共用素材区间，各自按目标帧数变速。
2. 使用接近 16∶9 的素材。矩形都基于归一到 1920 × 1080 后的原图，按 `[左, 上, 宽, 高]` 填写。`crop` 是镜头范围，`masks` 是全程实色遮挡矩形列表，`box` 是可选的高亮框，`delay` 表示高亮开始时已播放的比例。
3. Slack 预设范围尚未对照实拍。先核对全段画面，裁掉侧栏、地址栏和无关私信，盖住 Slack ID、公开地址等。发生滚动时用能覆盖所有位置的矩形，或选取位置稳定的片段。完成后将对应镜头的 `ready` 改为 `true`，重新运行渲染命令。多个镜头可分批替换。
4. 只需重做 Slack 相关成片时可运行 `pnpm --dir video render main clip-2-slack-memory`。缺文件、越界或时间不合法会报错。渲染失败时，已有成片可能还是上一次的版本。

## 取材与复查

- [media.mjs](./media.mjs) 调用 FFmpeg，先做不可透视的实色遮挡再裁切。对话左栏和翻译按钮有独立遮挡。设置页只取 2、12、19 秒的稳定画面。12 秒的部署区整块遮挡后移出画面，19 秒的记忆作者单独遮挡。终端从 `deploy-terminal.txt` 提取原始命令、服务名、状态和健康检查响应。
- [film.jsx](./film.jsx) 和 [brand.jsx](./brand.jsx) 负责字幕、框选、图形和过渡。查数等待从 26.66 秒缩至 2.72 秒。dbt 全部取自同一次 `customer_payment_summary` 运行。评测短片单独展示开发集回放。分数、上榜时间和消融结论见 [README](../README.md) 与 [评测报告](../docs/report.md)。
- `pnpm --dir video test` 检查时间线、取帧、遮挡、MOV 输入和 dbt 素材一致性。`pnpm --dir video render --stills` 在 `out/stills/` 生成每个镜头的预览。
- [render.mjs](./render.mjs) 检查 1920 × 1080、25 fps 对应的帧数和时长、无音轨及短片 10,000,000 字节上限。只在必要时对超限短片重新限码率编码。
- 渲染结束运行 `pnpm --dir video inspect`。每秒抽取一张全尺寸 PNG，按时间顺序生成每页最多 15 张的 `out/review/<片名>/sheet-*.png`。重点复查字幕、切点、框选和遮挡。发布时只取验收过的 MP4。
