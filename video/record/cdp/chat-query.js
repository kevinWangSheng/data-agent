// Main video 4–20 s: a live question on the deployment's conversation page, answer with table and chart.
// Runs in the person's logged-in Chrome through the playwright-cdp MCP server (--extension), as the
// code of its browser_run_code_unsafe tool; Playwright's page.screencast records the page (no
// address bar). Before running, the tab must already show the deployment (any page), since the
// base address is read from the tab and never written here; replace __VIDEO_RAW__ with the
// absolute path of runs/video-raw/ when passing the code.
async (page) => {
  const QUESTION = '按客户统计订单总额，从高到低排列，并画一张柱状图。';
  const base = new URL(page.url()).origin;
  await page.setViewportSize({ width: 1920, height: 1080 });
  await page.goto(base + '/', { waitUntil: 'networkidle' });
  await page.waitForTimeout(1000);
  await page.screencast.start({ path: '__VIDEO_RAW__/chat-query-live.webm', size: { width: 1920, height: 1080 } });
  await page.waitForTimeout(2000);
  await page.getByRole('button', { name: 'New conversation' }).first().click();
  await page.waitForTimeout(1500);
  const box = page.getByLabel('Message');
  await box.click();
  await box.pressSequentially(QUESTION, { delay: 90 });
  await page.waitForTimeout(800);
  await page.keyboard.press('Enter');
  // Wait for the turn to end (the run usually takes 20-60 s), then hold on the answer.
  await page.getByText('SUCCESS').first().waitFor({ timeout: 300000 });
  await page.waitForTimeout(3000);
  await page.mouse.move(1000, 600);
  for (let i = 0; i < 160; i++) { await page.mouse.wheel(0, 20); await page.waitForTimeout(16); }
  await page.waitForTimeout(8000);
  await page.screencast.stop();
  return page.url().replace(base, '');
}
