// Short ③ (deploy and settings): the deployment's sign-in page in a fresh browser (no session),
// which in cloud mode with Slack configured offers only "Sign in with Slack". The recording has
// no address bar. DA_URL: the deployment's address, given only in the environment so it is never
// written into this repository.
import { startClip, pause } from './lib.mjs';

const url = process.env.DA_URL;
if (!url) throw new Error('set DA_URL to the deployment address');
const { page, mark, finish } = await startClip('login-page', { proxy: process.env.DA_PROXY });
await page.goto(url + '/', { waitUntil: 'networkidle' });
await page.getByText(/Sign in with Slack/i).first().waitFor({ timeout: 30000 });
mark('sign-in page: Sign in with Slack only');
await pause(page, 3000);
await page.getByText(/Sign in with Slack/i).first().hover();
mark('hover the button');
await pause(page, 3000);
await finish();
