// Short ④ (evaluation) and the main video's evaluation shot: the Evaluation page of the online
// site (scores, the ablation chart), then one trial's replay (drill-down).
// BASE: the site's address, default a local preview of web/ with the published site data
// (the published site works the same way):
//   gh release download site-data -R kevinWangSheng/data-agent -p site-data.tar.gz -D <dir>
//   tar -xzf <dir>/site-data.tar.gz -C <dir>
//   cd web && SITE_DATA=<dir> pnpm exec vite build --base /data-agent/ --outDir <out>
//   SITE_DATA=<dir> pnpm exec vite preview --base /data-agent/ --outDir <out> --port 4319
import { startClip, smoothScroll, scrollTo, pause } from './lib.mjs';

const BASE = process.env.BASE ?? 'http://localhost:4319/data-agent/';
const { page, mark, finish } = await startClip('eval-page');
await page.goto(BASE + 'eval', { waitUntil: 'networkidle' });
await page.getByText('DataAgentBench').first().waitFor();
mark('scores: data-eng-bench and DataAgentBench cards');
await pause(page, 4000);
await scrollTo(page, page.getByText('Holdout and the whole benchmark'), 140);
mark('holdout totals');
await pause(page, 2500);
await scrollTo(page, page.getByText('Ablation on the dev set'), 100);
mark('ablation chart');
await pause(page, 5000);
await scrollTo(page, page.getByText('Every dev trial'), 100);
mark('trial table');
await pause(page, 1500);
await page.getByRole('button', { name: 'full', exact: true }).first().click({ timeout: 5000 });
await pause(page, 1000);
await page.getByRole('button', { name: 'Passed', exact: true }).first().click({ timeout: 5000 });
mark('filtered: full config, passed');
await pause(page, 1500);
const row = page.locator('a[href*="/runs/dbt-"]').first();
await row.hover();
await pause(page, 800);
mark('open one trial (drill-down)');
await row.click();
await page.waitForLoadState('networkidle');
await pause(page, 2500);
mark('trial replay: outcome, verifier, key moments');
await pause(page, 3000);
for (const name of ['Verifier #1', 'Fix after #1', 'Verifier #2']) {
  await page.getByText(name).first().click({ timeout: 3000 }).catch(() => {});
  mark('outline: ' + name);
  await pause(page, 3000);
}
await finish();
