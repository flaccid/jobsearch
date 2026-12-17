// Private, stateless renderer. No login, application form interaction or shared browser profile.
import http from 'node:http';
import {chromium} from 'playwright-core';
import binary from '@sparticuz/chromium';

const boards = new Map([
  ...['boards.greenhouse.io', 'job-boards.greenhouse.io', 'job-boards.eu.greenhouse.io'].map(
    host => [host, /^\/[\w-]+\/jobs\/\d+\/?$/]),
  ['ats.rippling.com', /^\/(?:[a-z]{2}-[A-Z]{2}\/)?[\w-]+\/jobs\/[a-f0-9-]{36}\/?$/],
  ['jobs.lever.co', /^\/[\w-]+\/[a-f0-9-]{36}\/?$/],
  ['himalayas.app', /^\/companies\/[\w-]+\/jobs\/[\w-]+\/?$/],
  ['www.linkedin.com', /^\/jobs\/view\/\d+\/?$/],
  ['www.seek.com.au', /^\/job\/\d+\/?$/],
]);
const normal = s => s.toLowerCase().replace(/[^\p{L}\p{N}]/gu, '');
const executablePath = await binary.executablePath();

async function capture({url, title}) {
  const ad = new URL(url);
  if (ad.protocol !== 'https:' || ad.port || ad.username || ad.password || ad.search || ad.hash ||
      !boards.get(ad.hostname)?.test(ad.pathname) || !normal(title)) throw Error('Unsupported ad');
  const browser = await chromium.launch({executablePath, args: ['--disable-gpu', '--disable-dev-shm-usage']});
  const deadline = setTimeout(() => browser.close().catch(() => {}), 35000);
  try {
    const page = await browser.newPage({viewport: {width: 1280, height: 900}, deviceScaleFactor: 1.5,
      serviceWorkers: 'block', acceptDownloads: false, reducedMotion: 'reduce'});
    await page.route('**/*', route => {
      const req = route.request();
      const target = new URL(req.url());
      if (target.protocol !== 'https:' || target.port || req.method() !== 'GET' ||
          (req.isNavigationRequest() && target.origin !== ad.origin) ||
          ['media', 'websocket'].includes(req.resourceType())) return route.abort();
      return route.continue();
    });
    const response = await page.goto(ad.href, {waitUntil: 'domcontentloaded', timeout: 18000});
    if (!response?.ok()) throw Error('Unavailable');
    await page.waitForFunction(() => document.querySelector('h1') && document.body.innerText.length > 450,
      null, {timeout: 7000});
    await page.evaluate(() => document.fonts.ready.then(() => true));
    const heading = await page.locator('h1').first().innerText();
    if (!normal(heading).includes(normal(title)) || new URL(page.url()).pathname !== ad.pathname)
      throw Error('Wrong vacancy');
    const greenhouse = ad.hostname.endsWith('.greenhouse.io');
    const description = greenhouse ? page.locator('.job__description') : page.locator('body');
    const text = await description.innerText({timeout: 3000});
    if (text.length < 350 || /no longer accepting applications|job is no longer available|job (?:has )?expired/i.test(text))
      throw Error('Closed or incomplete');
    await page.evaluate(async () => {
      for (const image of document.images) image.loading = 'eager';
      await Promise.allSettled([...document.images].map(image => image.decode()));
      await document.fonts.ready;
    });
    const [width, height] = await page.evaluate(() =>
      [document.documentElement.scrollWidth, document.documentElement.scrollHeight]);
    if (height < 350 || height > 16000 || width > 1800) throw Error('Invalid dimensions');
    return await page.screenshot({type: 'png', fullPage: true, animations: 'disabled'});
  } finally {
    clearTimeout(deadline);
    await browser.close();
  }
}

let busy = false;
http.createServer(async (req, res) => {
  if (req.method !== 'POST' || req.url !== '/capture') return res.writeHead(404).end();
  if (busy) return res.writeHead(503).end();
  busy = true;
  try {
    let data = '';
    req.setEncoding('utf8');
    for await (const chunk of req) {
      data += chunk;
      if (data.length > 8192) throw Error('Oversize request');
    }
    const png = await capture(JSON.parse(data));
    res.writeHead(200, {'Content-Type': 'image/png'}).end(png);
  } catch (error) {
    console.error(error.message.split('\n')[0].slice(0, 150));
    res.writeHead(422).end();
  } finally {
    busy = false;
  }
}).listen(8741);
