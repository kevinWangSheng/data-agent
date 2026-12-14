// Shared helpers for the recording scripts: a 1920x1080 context that records video, smooth
// scrolling, and time marks (seconds from the start of the recording) saved next to the clip,
// so the edit can find the highlights.
import { chromium } from 'playwright';
import { mkdirSync, renameSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';

export const SIZE = { width: 1920, height: 1080 };
export const OUT = process.env.VIDEO_RAW ?? new URL('../../runs/video-raw/', import.meta.url).pathname;

export async function startClip(name, { storageState, colorScheme = 'light', proxy } = {}) {
  mkdirSync(join(OUT, '.tmp'), { recursive: true });
  const browser = await chromium.launch(proxy ? { proxy: { server: proxy } } : {});
  const context = await browser.newContext({
    viewport: SIZE,
    deviceScaleFactor: 1,
    colorScheme,
    recordVideo: { dir: join(OUT, '.tmp'), size: SIZE },
    ...(storageState ? { storageState } : {}),
  });
  const page = await context.newPage();
  const t0 = Date.now();
  const marks = [];
  const mark = (label) => {
    const t = (Date.now() - t0) / 1000;
    marks.push({ t: Math.round(t * 10) / 10, label });
    console.log(`[${t.toFixed(1)}s] ${label}`);
  };
  async function finish() {
    mark('end');
    const video = page.video();
    await context.close();
    await browser.close();
    const file = join(OUT, `${name}.webm`);
    renameSync(await video.path(), file);
    writeFileSync(join(OUT, `${name}.marks.json`), JSON.stringify(marks, null, 2) + '\n');
    console.log('saved', file);
  }
  return { page, context, mark, finish };
}

/** Scrolls by dy pixels at about px pixels per frame, like a person with a trackpad. */
export async function smoothScroll(page, dy, px = 18) {
  const steps = Math.max(1, Math.round(Math.abs(dy) / px));
  await page.mouse.move(SIZE.width / 2, SIZE.height * 0.6);
  for (let i = 0; i < steps; i++) {
    await page.mouse.wheel(0, Math.sign(dy) * px);
    await page.waitForTimeout(16);
  }
  await page.waitForTimeout(300);
}

/** Scrolls until the element's top sits at offset pixels from the top of the viewport. */
export async function scrollTo(page, locator, offset = 120, px = 18) {
  await locator.first().waitFor();
  const box = await locator.first().boundingBox();
  if (box) await smoothScroll(page, box.y - offset, px);
}

export const pause = (page, ms) => page.waitForTimeout(ms);
