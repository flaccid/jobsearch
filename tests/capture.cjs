// Disposable Chromium profile, synthetic pages only.
const {chromium} = require('playwright');
const path = require('node:path');
const assert = require('node:assert/strict');

async function test() {
  const ext = path.resolve(__dirname, '../tracker/browser_capture');
  const ctx = await chromium.launchPersistentContext('', {executablePath: process.env.CHROME_PATH,
    args: [`--disable-extensions-except=${ext}`, `--load-extension=${ext}`, '--enable-unsafe-extension-debugging']});
  try {
    ctx.setDefaultTimeout(5000);
    const cdp = await ctx.browser().newBrowserCDPSession();
    const {extensions} = await cdp.send('Extensions.getExtensions');
    const {id} = extensions.find(e => e.name === 'JobSearch - Qualifier');
    const options = ctx.pages()[0];
    await options.goto(`chrome-extension://${id}/options.html`);
    // The form is enabled only after storage and site permissions have loaded.
    await options.waitForSelector('#reset:enabled');
    const origin = 'http://127.0.0.1:9123';
    const qualify = '/tracker/opportunity/qualify/';
    const local = 'http://127.0.0.1:8732';
    assert.equal(await options.inputValue('#origin'), local);
    await ctx.route(/^https?:/, route => route.fulfill({contentType: 'text/html',
      body: route.request().url().includes(qualify) ? `
        <span id="extension-status"></span><span id="capture-status"></span>
        <form id="posting-details" onsubmit="event.preventDefault();this.dataset.sent='yes'">
        ${['url','title','company','job_type','location','description'].map(name => `<input name="${name}">`).join('')}
        <button>Preview</button></form>` :
        '<main><h1>Example Engineer</h1><div id="job-details">Synthetic job</div></main>'}));
    const page = await ctx.newPage();
    await page.goto(local + qualify);
    await page.waitForSelector('#extension-status:text("Installed and enabled")');
    async function save(value) {
      await options.fill('#origin', value);
      await options.click('button:first-of-type');
      await options.waitForSelector('button:enabled');
      return options.innerText('#status');
    }
    for (const bad of ['http://example.org', 'https://a@b.test', 'https://*.test',
      'https://host.test/path', 'https://host.test?x', 'https://host.test#fragment', 'file:///tmp'])
      assert.match(await save(bad), /Enter a trusted/);
    // Stub only the native permission prompt; verify the precise requested grant.
    await options.evaluate(() => {
      chrome.permissions.request = async access => { window.requested = access; return false; };
    });
    assert.match(await save('https://private.example.org:8443'), /Access denied/);
    assert.deepEqual(await options.evaluate(() => window.requested), {origins:['https://private.example.org/*']});
    await options.reload();
    await options.waitForSelector('#reset:enabled');
    assert.equal(await options.inputValue('#origin'), local);
    assert.match(await save(origin + '/'), /Saved/);
    await page.reload();
    const job = await ctx.newPage();
    await job.goto('https://www.linkedin.com/jobs/view/123/');
    const {targetInfos} = await cdp.send('Target.getTargets', {filter: [{type:'tab'}]});
    const {targetId} = targetInfos.find(t => t.url === job.url());
    // Navigate through Playwright so interception also covers the first request.
    const [worker] = ctx.serviceWorkers();
    await worker.evaluate(() => {
      self.opened = new Promise(resolve => {
        chrome.tabs.create = ({url}) => resolve(url);
      });
    });
    await cdp.send('Extensions.triggerAction', {id, targetId});
    const previewURL = await worker.evaluate(() => Promise.race([
      self.opened, new Promise((_, reject) => setTimeout(() => reject(Error('Missing preview')), 5000))
    ]));
    assert.ok(previewURL.startsWith(origin + qualify + '?capture='));
    const preview = await ctx.newPage();
    await preview.goto(previewURL);
    await preview.waitForSelector('form[data-sent=yes]');
    assert.equal(await preview.inputValue('[name=title]'), 'Example Engineer');
    assert.equal(await page.innerText('#extension-status'), '');
    await preview.reload();
    await preview.waitForSelector('#capture-status:text("Capture expired")');
    async function seekCapture(url, html) {
      await job.goto(url);
      await job.setContent(html);
      await job.bringToFront();
      await worker.evaluate(() => {
        self.opened = new Promise(resolve => { chrome.tabs.create = ({url}) => resolve(url); });
      });
      const tabs = await cdp.send('Target.getTargets', {filter: [{type:'tab'}]});
      const target = tabs.targetInfos.find(t => t.url === url);
      await cdp.send('Extensions.triggerAction', {id, targetId: target.targetId});
      const opened = await worker.evaluate(() => Promise.race([
        self.opened, new Promise((_, reject) => setTimeout(() => reject(Error('Missing SEEK preview')), 5000))
      ]));
      assert.ok(opened.startsWith(origin + qualify + '?capture='), opened);
      await preview.goto(opened);
    }
    const seekAd = `<h1 data-automation="job-detail-title">Platform Engineer</h1>
      <div data-automation="advertiser-name">Example</div>
      <span data-automation="job-detail-location">Melbourne VIC (Remote)</span>
      <span data-automation="job-detail-work-type">Full time</span>
      <div data-automation="job-detail-salary">$160,000</div>
      <div data-automation="jobAdDetails">Fully remote. Permanent role.</div>`;
    await seekCapture('https://www.seek.com.au/job/456?ref=tracking', seekAd);
    await preview.waitForSelector('form[data-sent=yes]');
    assert.equal(await preview.inputValue('[name=url]'), 'https://www.seek.com.au/job/456');
    assert.equal(await preview.inputValue('[name=company]'), 'Example');
    assert.equal(await preview.inputValue('[name=job_type]'), 'Full time');
    assert.match(await preview.inputValue('[name=description]'), /\$160,000.*Permanent/);
    await seekCapture('https://www.seek.com.au/platform-jobs?jobId=789', `<div data-job-id="456">${seekAd}</div>`);
    await preview.waitForSelector('#capture-status:text("Incomplete capture")');
    assert.equal(await preview.inputValue('[name=url]'), 'https://www.seek.com.au/job/789');
    assert.equal(await preview.inputValue('[name=title]'), '');
    assert.equal(await preview.locator('form[data-sent=yes]').count(), 0);
    await options.click('#reset');
    await options.waitForSelector('button:enabled');
    assert.equal(await options.inputValue('#origin'), local);
    await page.reload();
    await page.waitForSelector('#extension-status:text("Installed and enabled")');
    // A saved target without a current site grant must not fall back to loopback.
    await options.evaluate(() => chrome.storage.local.set({origin:'https://private.example.org'}));
    await options.reload();
    await options.waitForSelector('#status:text("Site access missing")');
    assert.equal(await worker.evaluate(() => destination()), undefined);
  } finally {
    await ctx.close();
  }
}
test().catch(error => { console.error(error); process.exitCode = 1; });
