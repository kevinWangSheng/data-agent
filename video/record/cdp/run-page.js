// Short ①, main 20–32 s: a finished dbt run's page on the deployment, replayed at 10x, then its phases (build, verifier). Set RUN_ID, NAME and ROWS.
// Runs in the person's logged-in Chrome through the playwright-cdp MCP server (--extension), as the
// code of its browser_run_code_unsafe tool; Playwright's page.screencast records the page (no
// address bar). Before running, the tab must already show the deployment (any page), since the
// base address is read from the tab and never written here; replace __VIDEO_RAW__ with the
// absolute path of runs/video-raw/ when passing the code.
async (page) => {
  const RUN_ID = '20261214T050525Z-172ee0';
  const NAME = 'dbt-run-verifier-pass';
  const ROWS = ['Write and run dbt', 'Verifier #1'];
  const PLAY_SECONDS = 18;
  const base = new URL(page.url()).origin;
  await page.setViewportSize({ width: 1920, height: 1080 });
  await page.goto(base + '/runs/' + RUN_ID, { waitUntil: 'domcontentloaded', timeout: 60000 });
  await page.getByText('OUTCOME').first().waitFor({ timeout: 30000 }).catch(() => {});
  await page.waitForTimeout(3000);
  await page.screencast.start({ path: '__VIDEO_RAW__/' + NAME + '.webm', size: { width: 1920, height: 1080 } });
  const t0 = Date.now(); const marks = [];
  const mark = (l) => marks.push(((Date.now() - t0) / 1000).toFixed(1) + 's ' + l);
  mark('finished run'); await page.waitForTimeout(3000);
  await page.getByRole('button', { name: 'Replay' }).first().click(); mark('replay at 10x');
  await page.waitForTimeout(PLAY_SECONDS * 1000); mark('replay done');
  await page.waitForTimeout(2000);
  for (const r of ROWS) {
    const loc = page.locator('text=' + r).first();
    if (await loc.count()) { await loc.click({ timeout: 3000 }).catch(() => {}); mark('outline: ' + r); await page.waitForTimeout(3500); }
  }
  await page.waitForTimeout(1500);
  await page.screencast.stop();
  return marks.join('\n');
}
