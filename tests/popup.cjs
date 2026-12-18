// Disposable Chromium profile. Every HTTP request is intercepted.
const {chromium} = require('playwright');
const path = require('node:path');
const assert = require('node:assert/strict');
const crypto = require('node:crypto');

async function test() {
  const ext = path.resolve(__dirname, '../tracker/apply_extension');
  const ctx = await chromium.launchPersistentContext('', {executablePath: process.env.CHROME_PATH,
    args: [`--disable-extensions-except=${ext}`, `--load-extension=${ext}`, '--enable-unsafe-extension-debugging']});
  try {
    const src = ctx.pages()[0];
    const cdp = await ctx.browser().newBrowserCDPSession();
    const {extensions} = await cdp.send('Extensions.getExtensions');
    const {id} = extensions.find(e => e.name === 'JobSearch - Review & Prefill');
    await cdp.send('Target.setDiscoverTargets', {discover: true, filter: [{type: 'other'}]});
    const source = 'https://jobsearch.example.invalid/applications/123/';
    const pdf = Buffer.from('%PDF-test');
    const packet = {name: 'Alex Example', company: 'Fictional', title: 'Engineer', version: 1,
      document: 'resume', letter: 'My example', url: 'https://jobs.lever.co/example/abc/apply',
      checksum: crypto.createHash('sha256').update(pdf).digest('hex')};
    let submitted = false;
    const tracking = {...packet, url: 'https://job-boards.eu.greenhouse.io/example/jobs/123'};
    const dashboard = 'https://my.greenhouse.io/dashboard';
    const workday = 'https://example.wd5.myworkdayjobs.com/careers/job/role/apply/autofillWithResume';
    const bank = {email: 'test@example.org', first_name: 'Alex', interview_format: 'Video', phone: '+61491570006',
      portfolio: 'https://example.org/',
      screening: {'describe your experience with aws.': 'I built test environments.'}};
    const rights = 'Are you currently legally authorised to work in Australia?';
    const sponsor = 'Will you require employment sponsorship in the future?';
    const answers = `${rights} Yes.\n${sponsor} No.\nSMS updates about this Fictional application: Yes, I consent.`;
    await ctx.route(/^https?:/, r => {
      const url = r.request().url();
      if (url === workday) return r.fulfill({contentType:'text/html', body:`<h2>My Experience</h2>
        <h3>Work Experience 1</h3><label>Title<input id="workExperience-1--jobTitle" value="Engineer"></label>
        <input id="workExperience-1--startDate-dateSectionYear-input" aria-label="Year" value="2020">
        <input type="password" value="private"><input type="hidden" value="private">
        <h3>Work Experience 2</h3><label>Role Description<textarea>Managed infrastructure</textarea></label>
        <h3>My Information</h3><label>First Name<input value="private"></label>`});
      if (url === source + 'prefill/') return r.fulfill({json: bank});
      if (url === source + 'files/document/') return r.fulfill({contentType:'application/pdf', body: pdf});
      if (url === tracking.url) return r.fulfill({contentType:'text/html', body:`<form id="application-form">
        <div class="phone-input"><div class="phone-input__country"></div>
        <div class="iti"><label>Phone<input type="tel"></label></div></div>
        <label>Website<input type="url"></label></form>`});
      if (url === packet.url && url.startsWith('https://ats.rippling.com/')) {
        const upload = (id, title) => `<div>${title}<div>Total 0 file selected</div>
          <div><label>Drop or select<input hidden type="file" data-testid="input-${id}"></label></div></div>`;
        return r.fulfill({contentType:'text/html', body:`<form>
          ${upload('resume', 'CV*')}${upload('cover_letter','Cover letter')}
          <span id="first-label">First name</span><input aria-labelledby="first-label" id="first">
          <label>Phone number<input type="tel"></label><input type="radio" name="sms_opt_in"></form>`});
      }
      if (url === dashboard) return r.fulfill({contentType:'text/html', body: `
        <article>Other<br>Engineer<br>Rejected</article>
        <article>Fictional<br>Engineer<br>In review</article>`});
      if (url === source && submitted) return r.fulfill({contentType:'text/html',
        body:`<script id="dashboard-job" type="application/json">${JSON.stringify(tracking)}</script>`});
      if (url === source) return r.fulfill({contentType: 'text/html',
        body: `<script id="saved-handoff" type="application/json">${JSON.stringify(packet)}</script>
          <form id="packet-editor"><textarea name="answers">${answers}</textarea></form>`});
      if (url === packet.url) return r.fulfill({contentType: 'text/html', body: `
        <form><label>Full name<input></label>
        <div class="iti"><span class="iti__selected-dial-code">+61</span>
        <label>Phone<input type="tel" oninput="this.value=this.value.replace(/(\\d{3})(\\d{3})(\\d{3})/,'$1 $2 $3')"></label></div>
        <label>Cover letter<textarea></textarea></label>
        <label>Email<input type="email"></label><label>First Name<input id="first"></label>
        <label>Describe your experience with AWS.<textarea id="technical"></textarea></label>
        <label>Preferred interview format<select><option value="">Choose</option><option>Video</option></select></label>
        <label>Salary<input id="salary"></label>
        <label>Resume/CV<input type="file"></label><label>Consent<input type="checkbox"></label></form>`});
      return r.abort();
    });
    async function popup(tab) {
      await tab.bringToFront();
      const {targetInfos} = await cdp.send('Target.getTargets', {filter: [{type: 'tab'}]});
      const {targetId} = targetInfos.find(t => t.url === tab.url());
      const opened = new Promise((resolve, reject) => {
        const timer = setTimeout(() => reject(Error('Missing popup')), 5000);
        function found({targetInfo}) {
          if (targetInfo.url !== `chrome-extension://${id}/popup.html`) return;
          clearTimeout(timer);
          cdp.off('Target.targetInfoChanged', found);
          cdp.off('Target.targetCreated', found);
          resolve(targetInfo);
        }
        cdp.on('Target.targetInfoChanged', found);
        cdp.on('Target.targetCreated', found);
      });
      await cdp.send('Extensions.triggerAction', {id, targetId});
      const target = await opened;
      const {sessionId} = await cdp.send('Target.attachToTarget', {targetId: target.targetId});
      let seq = 0;
      return async expression => {
        const call = {id: ++seq, method: 'Runtime.evaluate', params: {expression, awaitPromise: true, returnByValue: true}};
        return new Promise((resolve, reject) => {
          const receive = event => {
            if (event.sessionId !== sessionId) return;
            const reply = JSON.parse(event.message);
            if (reply.id !== call.id) return;
            cdp.off('Target.receivedMessageFromTarget', receive);
            clearTimeout(timer);
            if (reply.error || reply.result.exceptionDetails) reject(Error(JSON.stringify(reply)));
            else resolve(reply.result.result.value);
          };
          const timer = setTimeout(() => reject(Error('Popup timeout')), 5000);
          cdp.on('Target.receivedMessageFromTarget', receive);
          cdp.send('Target.sendMessageToTarget', {sessionId, message: JSON.stringify(call)}).catch(reject);
        });
      };
    }
    await src.goto(source);
    const waitFor = selector => `new Promise(resolve => {
      function check() {
        if (document.querySelector('${selector}')) resolve(document.body.innerText);
        else requestAnimationFrame(check);
      }
      check();
    })`;
    const before = await popup(src);
    assert.match(await before(waitFor('#status:not(:empty)')), /No packet staged/);
    const options = await ctx.newPage();
    await options.goto(`chrome-extension://${id}/options.html`);
    await options.waitForSelector('#reset:enabled');
    assert.match(await options.innerText('#defaults'), /127\.0\.0\.1:8732.*127\.0\.0\.1:8731/);
    await options.fill('#origin', new URL(source).origin + '/');
    await options.click('button:first-of-type');
    await options.waitForSelector('#status:text("Saved.")');
    await options.close();
    const p = await popup(src);
    assert.match(await p(waitFor('#stage:not([hidden]), #status:not(:empty)')), /Stage saved packet/);
    const stage = `async () => {
      let requested;
      chrome.tabs.create = ({url}) => { requested = url; };
      document.querySelector('#include').click();
      await document.querySelector('#stage').onclick();
      return requested;
    }`;
    assert.equal(await p(`(${stage})()`), packet.url);
    assert.match(await p('document.body.innerText'), /Staged\./);
    const dest = await ctx.newPage();
    await dest.goto(packet.url);
    const q = await popup(dest);
    assert.match(await q(waitFor('#review:not([hidden]), #status:not(:empty)')), /Consent: Review manually/);
    await q(`document.querySelector('#all').onclick()`);
    assert.match(await q('document.body.innerText'), /tick the box before continuing/);
    const approve = button => `document.querySelector('#checked-job').checked = true; document.querySelector('#${button}').onclick()`;
    await q(approve('all'));
    assert.match(await q('document.body.innerText'), /Prefilled 8 fields/);
    assert.equal(await dest.inputValue('[type=tel]'), '491 570 006');
    assert.equal(await dest.locator('[type=file]').evaluate(el => el.files[0].name), 'resume.pdf');
    assert.equal(await dest.inputValue('#first'), bank.first_name);
    assert.equal(await dest.inputValue('[type=email]'), bank.email);
    assert.equal(await dest.inputValue('#technical'), 'I built test environments.');
    assert.equal(await dest.inputValue('select'), 'Video');
    assert.equal(await dest.inputValue('#salary'), '');
    assert.equal(await dest.inputValue('textarea'), packet.letter);
    assert.equal(await dest.isChecked('[type=checkbox]'), false);
    assert.equal(await q('chrome.storage.session.get("packet").then(x => !!x.packet)'), false);
    await src.bringToFront();
    const summary = await popup(dest);
    assert.match(await summary(waitFor('#status:not(:empty)')), /Last attempt: Prefilled 8 fields/);
    const restage = await popup(src);
    await restage(waitFor('#stage:not([hidden])'));
    await restage(`(${stage})()`);
    await restage(`chrome.storage.session.get('packet').then(({packet}) =>
      chrome.storage.session.set({packet: {...packet, expires: Date.now() - 1}}))`);
    const expired = await popup(dest);
    assert.match(await expired(waitFor('#status:not(:empty)')), /stage a new packet/);
    assert.equal(await expired('chrome.storage.session.get("packet").then(x => !!x.packet)'), false);
    await dest.evaluate(() => { document.body.innerHTML = '<h1>Thank you for applying!</h1>'; });
    assert.match(await expired(`new Promise(resolve => {
      async function check() {
        const data = await chrome.storage.session.get();
        if (Object.values(data).some(v => v.detected)) resolve('detected');
        else requestAnimationFrame(check);
      }
      check();
    })`), /detected/);
    await src.bringToFront();
    const receipt = await popup(dest);
    assert.match(await receipt(waitFor('#return:not([hidden])')), /Possible submission/);
    packet.url = tracking.url;
    await src.reload();
    const greenhouse = await popup(src);
    await greenhouse(waitFor('#stage:not([hidden])'));
    await greenhouse(`(${stage})()`);
    await dest.goto(packet.url);
    const noCode = await popup(dest);
    const preview = await noCode(waitFor('#review:not([hidden])'));
    assert.match(preview, /select Country first/);
    assert.doesNotMatch(preview, /491570006/);
    await dest.locator('.phone-input__country').evaluate(el => {
      el.innerHTML = '<div class="select__single-value"><span>+61</span></div>';
    });
    await src.bringToFront();
    const withCode = await popup(dest);
    await withCode(waitFor('#review:not([hidden])'));
    await withCode(approve('fill'));
    assert.equal(await dest.inputValue('[type=tel]'), '491570006');
    assert.equal(await dest.inputValue('[type=url]'), bank.portfolio);
    const uid = '12345678-1234-1234-1234-123456789abc';
    packet.url = `https://ats.rippling.com/en-GB/example/jobs/${uid}/apply?jobBoardSlug=example&jobId=${uid}&step=application`;
    await src.reload();
    const rippling = await popup(src);
    await rippling(waitFor('#stage:not([hidden])'));
    assert.equal(await rippling(`(${stage.replace('#stage', '#existing')})()`), undefined);
    await dest.goto(packet.url);
    await dest.evaluate(() => {
      document.querySelector('[data-testid=input-resume]').onchange = () => {
        setTimeout(() => {
          document.querySelector('#first').outerHTML = '<input aria-labelledby="first-label" id="first">';
          document.querySelector('form').dataset.parsed = 'true';
        }, 50);
      };
    });
    const form = await popup(dest);
    assert.match(await form(waitFor('#review:not([hidden]), #status:not(:empty)')), /cover-letter.docx/);
    await form(approve('resume'));
    await dest.waitForSelector('form[data-parsed=true]');
    assert.equal(await dest.inputValue('#first'), '');
    assert.equal(await dest.inputValue('[data-testid=input-cover_letter]'), '');
    await src.bringToFront();
    const parsed = await popup(dest);
    await parsed(waitFor('#review:not([hidden])'));
    assert.equal(await parsed('document.querySelector("#resume").hidden'), true);
    await parsed(approve('all'));
    assert.match(await parsed('document.body.innerText'), /Prefilled 2 fields/);
    assert.equal(await dest.inputValue('#first'), bank.first_name);
    assert.equal(await dest.inputValue('[type=tel]'), '');
    assert.equal(await dest.isChecked('[type=radio]'), false);
    assert.deepEqual(await dest.locator('[type=file]').evaluateAll(xs => xs.map(x=>x.files[0].name)),
      ['resume.pdf','cover-letter.docx']);
    await dest.fill('#first', '');
    await src.bringToFront();
    const retry = await popup(dest);
    await retry(waitFor('#review:not([hidden])'));
    assert.equal(await retry('document.querySelector("#all").hidden'), true);
    await retry(approve('fill'));
    assert.equal(await dest.inputValue('#first'), bank.first_name);
    await dest.evaluate(([rights, sponsor]) => {
      const form = document.querySelector('form');
      for (const question of [rights, sponsor]) {
        form.insertAdjacentHTML('beforeend', `<p>${question}</p><div data-testid="field">
          <div data-testid="customQuestions.test"><div role="combobox" aria-expanded="false" aria-disabled="false">Select</div></div></div>`);
      }
      for (const box of form.querySelectorAll('[role=combobox]')) box.onclick = () => {
        box.setAttribute('aria-expanded','true');
        box.setAttribute('aria-controls','options');
        const list = document.createElement('div');
        list.id = 'options';
        list.role = 'listbox';
        for (const answer of ['No','Yes']) {
          list.insertAdjacentHTML('beforeend', `<div role="option" aria-disabled="false" aria-selected="false">${answer}</div>`);
          list.lastChild.onclick = () => { box.innerText = answer; list.remove(); };
        }
        document.body.append(list);
      };
      form.insertAdjacentHTML('beforeend', `<p>Tick Yes or No to indicate your agreement to receive text message updates from Fictional regarding your job application. Frequency may vary. Message and data rates may apply. Reply HELP for assistance. Reply STOP to opt out of future messaging.</p>
        <div data-testid="field"><div data-testid="radio-label-sms_opt_in" role="radio" aria-checked="false" data-value="true">Yes – I consent to receiving text messages</div>
        <div data-testid="radio-label-sms_opt_in" role="radio" aria-checked="false" data-value="false">No</div></div>`);
      form.querySelector('[role=radio]').onclick = e => e.target.setAttribute('aria-checked','true');
    }, [rights, sponsor]);
    await src.bringToFront();
    let choices = await popup(dest);
    await choices(waitFor('#choices:not([hidden])'));
    assert.equal(await choices(`screeningChoices(${JSON.stringify(answers)}, 'Other').length`), 2);
    assert.equal(await dest.locator('[aria-checked=true]').count(), 0);
    for (let index = 0; index < 3; index++) {
      if (index) {
        await src.bringToFront();
        choices = await popup(dest);
        await choices(waitFor('#choices:not([hidden])'));
      }
      await choices(approve('choices'));
      assert.match(await choices('document.body.innerText'), /Applied one screening answer/);
      assert.equal(await dest.locator('[aria-checked=true]').count(), index === 2 ? 1 : 0);
    }
    assert.deepEqual(await dest.locator('[role=combobox]').allInnerTexts(), ['Yes','No']);
    assert.equal(await dest.locator('[aria-checked=true]').getAttribute('data-value'), 'true');
    await choices(`document.querySelector('#clear').onclick()`);
    assert.match(await choices('document.body.innerText'), /Cleared\./);
    assert.equal(await choices('chrome.storage.session.get("packet").then(x => !!x.packet)'), false);
    assert.equal(await dest.inputValue('#first'), bank.first_name);
    submitted = true;
    await src.goto(source);
    const tracker = await popup(src);
    await tracker(waitFor('#dashboard:not([hidden])'));
    // Keep even the first navigation of a chrome.tabs.create tab inside the intercepted context.
    const target = await tracker(`(async () => {
      let requested;
      chrome.tabs.create = ({url}) => { requested = url; };
      await document.querySelector('#dashboard').onclick();
      return requested;
    })()`);
    assert.equal(target, dashboard);
    const dash = await ctx.newPage();
    await dash.goto(target);
    const match = await popup(dash);
    assert.match(await match(waitFor('#return:not([hidden])')), /Possible status: In review/);
    const detect = async (html, job = tracking) => {
      await dash.setContent(html);
      return match(`(async () => {
        const [tab] = await chrome.tabs.query({active:true,currentWindow:true});
        return run(tab, dashboardStatus, ${JSON.stringify(job)});
      })()`);
    };
    const card = '<li><h3>Engineer</h3><span>Fictional</span></li>';
    assert.deepEqual(await detect(`<h2>Active applications (2)</h2><ul><li>Other</li>${card}</ul>`), {status:'active'});
    assert.deepEqual(await detect(`<button id="tab">Inactive (1)</button><div role="tabpanel" aria-labelledby="tab">${card}</div>`),
      {status:'inactive'});
    assert.deepEqual(await detect('<article>Fictional<br>Engineer<br>Not sharing updates</article>'), {status:'not_shared'});
    assert.deepEqual(await detect(`<ul>${card}${card}</ul>`), {reason:'multiple'});
    assert.deepEqual(await detect(`<ul>${card}<li>Other<br>Engineer<br>Rejected</li></ul>`), {reason:'status'});
    assert.deepEqual(await detect('<div><article>Fictional<br>Other</article><article>Company<br>Engineer<br>Active</article></div>'),
      {reason:'missing'});
    assert.deepEqual(await detect(`<header><button aria-pressed="true">Active (1)</button>
      <button aria-pressed="false">Inactive</button></header><ul>${card}</ul>`), {status:'active'});
    await dash.evaluate(() => history.pushState({}, '', '/applications/456'));
    const linked = {...tracking, applicationId:'456'};
    assert.deepEqual(await detect(`<main><span>Applied</span> · 35 minutes ago
      <dl><dt>Current stage</dt><dd>Resume screening</dd></dl><p>Interview</p></main>`, linked),
      {status:'resume_screening'});
    assert.deepEqual(await detect('<main>Applied<br>Current stage: Résumé screening</main>', linked),
      {status:'resume_screening'});
    assert.deepEqual(await detect('<main>Applied<br><span>Current stage</span><span>Resume screening</span></main>', linked),
      {status:'resume_screening'});
    assert.deepEqual(await detect('<main>Applied<br>Current stage<br>Team assessment</main>', linked),
      {reason:'unknownStage'});
    assert.deepEqual(await detect('<main>Applied<br>Current stage: Interview<br>Current stage: Offer</main>', linked),
      {reason:'conflict'});
    assert.deepEqual(await detect('<main>Application status: Active</main>', linked), {status:'active'});
    assert.deepEqual(await detect('<main><button>Move to inactive</button></main>', linked), {reason:'status'});
    assert.deepEqual(await detect('<main>Active</main>', {...linked, applicationId:'789'}), {reason:'different'});
    assert.deepEqual(await detect('<main>Fictional<br>Engineer<br>In process</main>'), {status:'in_process'});
    assert.deepEqual(await detect('<main>Other<br>Engineer<br>Active</main>'), {reason:'missing'});
    await dest.goto(workday);
    const experience = await popup(dest);
    await experience(waitFor('#experience:not([hidden])'));
    const fs = require('node:fs');
    const dir = fs.mkdtempSync(path.join(require('node:os').tmpdir(), 'jobsearch-test-'));
    await cdp.send('Browser.setDownloadBehavior', {behavior:'allow', downloadPath:dir, eventsEnabled:true});
    const download = new Promise((resolve, reject) => {
      const timer = setTimeout(() => reject(Error('No Workday export')), 5000);
      cdp.on('Browser.downloadProgress', event => {
        if (event.state === 'completed') {
          clearTimeout(timer);
          resolve();
        }
      });
    });
    await experience(`document.querySelector('#experience').onclick()`);
    await download;
    const {fields} = JSON.parse(fs.readFileSync(path.join(dir,'jobsearch-experience.json'), 'utf8'));
    fs.rmSync(dir, {recursive:true});
    assert.deepEqual(fields.map(f => f.value), ['Engineer', '2020', 'Managed infrastructure']);
    console.log('Popup prefill, expiry, submission detection and dashboard match passed');
  } finally {
    await ctx.close();
  }
}
test().catch(e => { console.error(e); process.exitCode = 1; });
