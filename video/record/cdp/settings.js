// Short ③ and ②: the deployment's settings page (layers and sources, deployment keys, Memory). The row server.public_url is blurred in the page.
// Runs in the person's logged-in Chrome through the playwright-cdp MCP server (--extension), as the
// code of its browser_run_code_unsafe tool; Playwright's page.screencast records the page (no
// address bar). Before running, the tab must already show the deployment (any page), since the
// base address is read from the tab and never written here; replace __VIDEO_RAW__ with the
// absolute path of runs/video-raw/ when passing the code.
async (page) => {
  const base = new URL(page.url()).origin;
  const blur = () => page.evaluate(() => {
    for (const tr of document.querySelectorAll('tr')) {
      const c = tr.querySelector('td,th');
      if (c && c.textContent.trim().startsWith('server.public_url'))
        tr.querySelectorAll('td').forEach((td, i) => { if (i > 0) td.style.filter = 'blur(9px)'; });
    }
  });
  await page.setViewportSize({ width: 1920, height: 1080 });
  await page.goto(base + '/settings', { waitUntil: 'networkidle' });
  await page.waitForTimeout(1500);
  await blur();
  await page.screencast.start({ path: '__VIDEO_RAW__/settings-page.webm', size: { width: 1920, height: 1080 } });
  const t0 = Date.now(); const marks = [];
  const mark = (l) => marks.push(((Date.now() - t0) / 1000).toFixed(1) + 's ' + l);
  const scroll = async (dy) => {
    await page.mouse.move(960, 650);
    for (let i = 0; i < Math.abs(dy) / 18; i++) { await page.mouse.wheel(0, Math.sign(dy) * 18); await page.waitForTimeout(16); await blur(); }
    await page.waitForTimeout(400);
  };
  const at = async (text, off) => { const b = await page.getByText(text, { exact: true }).first().boundingBox(); if (b) await scroll(b.y - off); };
  mark('organisation layer, keys with their source'); await page.waitForTimeout(4000);
  await scroll(500); mark('sandbox.network locked by policy'); await page.waitForTimeout(3000);
  await at('Data sources', 140); mark('data sources and deployment keys'); await page.waitForTimeout(3000);
  await at('Memory', 160); mark('memory'); await page.waitForTimeout(5000);
  await scroll(-4000); await page.waitForTimeout(800);
  await page.getByText('Personal (you)').first().click({ timeout: 3000 }).catch(() => {}); mark('personal layer'); await page.waitForTimeout(3000);
  await page.screencast.stop();
  return marks.join('\n');
}
