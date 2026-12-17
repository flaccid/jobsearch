"""Optional real-browser rehearsal against the isolated Django test database."""
import os
from pathlib import Path
import subprocess
from unittest import skipUnless

from django.contrib.auth import get_user_model
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.urls import reverse

from .models import Application, Opportunity
from .test_rehearsal import bundle


@skipUnless(os.getenv("JOBSEARCH_BROWSER_TEST"), "Set JOBSEARCH_BROWSER_TEST=1 with Playwright for Node installed")
class BrowserRehearsalTests(StaticLiveServerTestCase):
    def test_confirm_review(self):
        from hashlib import sha256
        from .ingestion import ingest
        from .letter_pdf import letter_pdf
        from .models import CareerRelease
        user = get_user_model().objects.create_superuser("review")
        self.client.force_login(user)
        files = {"resume": letter_pdf("Resume"), "cv": letter_pdf("CV")}
        CareerRelease.objects.create(owner=user, full_name="Test Applicant", examples="AWS | I used AWS.",
                                     **files, checksums={k: sha256(v).hexdigest() for k, v in files.items()})
        ingest("example", "1", dict(title="AWS Engineer", company="Example", location="Remote",
                                     url="https://jobs.lever.co/example/abc/apply", description="Use Terraform and AWS."))
        url = self.live_server_url + reverse("application", args=[Opportunity.objects.get().pk])
        script = r"""
const {chromium} = require('playwright');
const assert = require('node:assert/strict');
(async () => {
  const browser = await chromium.launch({executablePath: process.env.CHROME_PATH});
  try {
    const page = await browser.newPage();
    page.setDefaultTimeout(5000);
    const url = process.env.TEST_URL;
    await page.context().addCookies([{name:'sessionid', value:process.env.TEST_SESSION, url}]);
    await page.goto(url);
    assert(await page.isHidden('#id_letter'));
    await page.check('#id_available');
    await page.click('#draft-tools > summary');
    await page.click('#suggest-submit');
    await page.fill('#suggest-text', 'Reviewed sample');
    await page.click('#use-suggestion');
    assert.equal(await page.isChecked('#id_available'), false);
    await page.check('#id_available');
    await page.click('button[value=confirm]');
    await page.waitForSelector('#saved-actions');
    assert.match(await page.innerText('#saved-actions'), /Lever · Prefill only/);
    assert.equal(await page.locator('#saved-handoff').count(), 1);
    assert.equal(await page.textContent('#review-letter'), 'Reviewed sample');
    await page.click('#edit-packet > summary');
    await page.selectOption('#id_document', 'cv');
    assert(await page.isHidden('#saved-actions'));
    assert.equal(await page.locator('#saved-handoff').count(), 0);
    assert.match(await page.innerText('#review-file'), /CV/);
    await page.click('#add-question');
    await page.fill('#id_questions-0-wording', 'Describe your experience with AWS.');
    await page.check('#id_questions-0-required');
    await page.click('button[value=save]');
    await page.waitForSelector('#id_questions-0-answer');
    assert.match(await page.innerText('#packet-review'), /Needs answers or review/);
    await page.click('#draft-tools > summary');
    await page.selectOption('#suggest select[name=kind]', 'answer');
    await page.fill('#suggest textarea[name=question]', 'Describe your experience with AWS.');
    await page.click('#suggest-submit');
    await page.click('#use-suggestion');
    assert.equal(await page.locator('.screening-row').count(), 1);
    assert.match(await page.inputValue('#id_questions-0-answer'), /I used AWS/);
    await page.check('#id_questions-0-approved');
    await page.selectOption('#id_questions-0-reuse', 'remember');
    await page.click('button[value=save]');
    await page.waitForSelector('#saved-actions');
    assert.match(await page.innerText('#question-review'), /Reviewed/);
    await page.click('#edit-packet > summary');
    await page.click('.screening-row > summary');
    await page.fill('#id_questions-0-answer', '');
    await page.click('button[value=save]');
    await page.click('.use-saved-answer');
    assert.match(await page.inputValue('#id_questions-0-answer'), /I used AWS/);
    assert.equal(await page.isChecked('#id_questions-0-approved'), false);
  } finally { await browser.close(); }
})().catch(err => {console.error(err);process.exitCode=1});
"""
        subprocess.run(["node", "-e", script], check=True, env={
            **os.environ, "TEST_URL": url, "TEST_SESSION": self.client.session.session_key,
        })
        self.assertEqual(Opportunity.objects.get().stage, "preparing")
        self.assertIsNone(Application.objects.get().submitted)

    def test_rehearsal(self):
        self.client.force_login(get_user_model().objects.create_superuser("practice"))
        self.client.post(reverse("contacts"), {"interview_format": "Video", "confirm": "on"})
        self.assertNotContains(self.client.get(reverse("rehearsal")), "practice-interview")
        source = os.getenv("JOBSEARCH_TEST_BUNDLE")
        if source:
            with open(source, "rb") as data:
                pending = self.client.post(reverse("materials"), {"bundle": data})
        else:
            pending = self.client.post(reverse("materials"), {"bundle": bundle()})
        script = r"""
const {chromium} = require('playwright');
const fs = require('node:fs');
const assert = require('node:assert/strict');
(async () => {
  const browser = await chromium.launch({executablePath: process.env.CHROME_PATH});
  const origin = process.env.TEST_SERVER;
  const page = await browser.newPage();
  const errors = [];
  page.setDefaultTimeout(5000);
  page.on('pageerror', err => errors.push(err.message));
  await page.route('**/*', r => new URL(r.request().url()).origin === origin ? r.continue() : r.abort());
  await page.context().addCookies([{name:'sessionid', value:process.env.TEST_SESSION, url:origin}]);
  try {
    await page.goto(origin + '/applications/materials/' + process.env.RELEASE + '/');
    assert(await page.locator('[name=include]:checked').count() > 0);
    await page.click('button[value=approve]');
    await page.waitForURL(origin + '/applications/materials/');
    await page.goto(origin + '/applications/rehearsal/?release=' + process.env.RELEASE);
    const original = await page.inputValue('#id_letter');
    assert.equal(await page.textContent('#review-letter'), original);
    assert(await page.isHidden('#id_letter'));
    await page.click('#draft-tools > summary');
    await page.selectOption('#suggest [name=kind]', 'letter');
    await page.click('#suggest-submit');
    await page.fill('#suggest-text', 'Edited first letter');
    await page.click('#suggest-submit');
    await page.waitForSelector('#suggest-versions option:nth-child(2)', {state:'attached'});
    await page.selectOption('#suggest-versions', '0');
    assert.equal(await page.inputValue('#suggest-text'), 'Edited first letter');
    assert.equal(await page.inputValue('#id_letter'), original);
    await page.click('#use-suggestion');
    assert.equal(await page.textContent('#review-letter'), 'Edited first letter');
    await page.click('#draft-tools > summary');
    await page.selectOption('#suggest [name=kind]', 'answer');
    assert(await page.isHidden('#suggest-history'));
    await page.click('#suggest button[name=preview]');
    await page.waitForSelector('#suggest-prompt:visible');
    assert.match(await page.inputValue('#suggest-prompt'), /approved_examples/);
    await page.click('#suggest button:not([name])');
    await page.click('#use-suggestion');
    assert.match(await page.textContent('#review-answers'), /Terraform/);
    await page.click('#practice-source > summary');
    await page.click('#practice-form > summary');
    for (const doc of ['resume', 'cv']) {
      await page.selectOption('#practice-document', doc);
      await page.click('#inspect');
      assert.match(await page.innerText('#mapping'), /Résumé or CV \*: (Résumé|CV)/);
      await page.click('#prefill');
      await page.waitForFunction(name => document.querySelector('input[type=file]').files[0]?.name === name, doc+'.pdf');
      assert.match(await page.inputValue('#practice-portal textarea[required]'), /Terraform/);
      assert.equal(await page.inputValue('#interview-format'), doc === 'resume' ? 'Video' : 'Phone');
      assert.equal(await page.isChecked('#practice-portal input[type=checkbox]'), false);
      if (doc === 'resume') await page.selectOption('#interview-format', 'Phone');
      const pdf = await page.locator('input[type=file]').evaluate(async el => {
        const buffer = await el.files[0].arrayBuffer();
        const hash = await crypto.subtle.digest('SHA-256', buffer);
        return Array.from(new Uint8Array(hash), x => x.toString(16).padStart(2,'0')).join('');
      });
      assert.equal(pdf, process.env[doc.toUpperCase() + '_HASH']);
    }
    await page.selectOption('#interview-format', 'Other');
    await page.check('#practice-portal input[type=checkbox]');
    await page.click('#simulate');
    assert.equal(await page.isDisabled('#simulate'), false);
    await page.fill('#additional input', 'Test interview');
    await page.check('#practice-portal input[type=checkbox]');
    await page.check('#timeout');
    await page.click('#simulate');
    await page.click('#verify');
    assert.match(await page.innerText('#practice-status'), /DEMO-001/);
    assert(await page.isDisabled('#simulate'));
    // These origins only exist in the intercepted browser context. No employer traffic.
    const source = fs.readFileSync(process.env.ADAPTER, 'utf8');
    for (const [url, name, attr] of [
      ['https://www.seek.com.au/job/112/apply/questions','SEEK Apply',''],
      ['https://www.linkedin.com/jobs/view/112/', 'LinkedIn Easy Apply','class="jobs-easy-apply-modal"'],
      ['https://example.wd5.myworkdayjobs.com/jobs/job/role/apply','Workday','data-automation-id="applyFlowPage"']
    ]) {
      await page.route(url, route => route.fulfill({contentType:'text/html',body:`<main><form ${attr}>
        <input required><textarea>Private answer</textarea><button>Submit</button></form></main>`}));
      await page.goto(url);
      await page.addScriptTag({content:source});
      const checklist = await page.evaluate(() => manualChecklist(location.href));
      assert.equal(checklist.portal, name);
      assert.match(checklist.message, /Marked required: 1 · Check validation: 1/);
      assert(!JSON.stringify(checklist).includes('Private answer'));
      assert.equal(await page.inputValue('textarea'),'Private answer');
      assert(!await page.evaluate(() => supportedForm(location.href)));
      await page.evaluate(() => document.querySelector('input').type='password');
      assert.match((await page.evaluate(() => manualChecklist(location.href))).message, /sign-in/);
    }
    await page.goto('about:blank');
    await page.addScriptTag({content: source});
    const supported = target => page.evaluate(url => supportedForm(url), target);
    assert(!await supported('https://jobs.lever.co.evil.invalid/example/abc/apply'));
    assert(!await supported('https://jobs.lever.co/example/abc'));
    const eu = 'https://job-boards.eu.greenhouse.io/example/jobs/123';
    assert(await supported(eu));
    assert(!await supported(eu.replace('.io/', '.io.invalid/')));
    await page.route(eu, route => route.fulfill({contentType: 'text/html', body: `
      <form id="application-form">
      <label>Attach<input type="file" id="resume"></label>
      <label>Attach<input type="file" id="cover_letter"></label>
      <label>Enter manually<textarea id="cover_letter_text"></textarea></label>
      <label>Enter manually<textarea id="resume_text"></textarea></label></form>`}));
    await page.goto(eu);
    await page.addScriptTag({content: source});
    const expected = {company:'Example', title:'Platform Engineer', requisition:'REQ-123'};
    const checkJob = () => page.evaluate(expected => compareDestination(expected, inspectDestination(location.href)), expected);
    assert.deepEqual((await checkJob()).missing, ['company','title','requisition']);
    const schema = {'@type':'JobPosting', title:'Platform  Engineer', hiringOrganization:{name:'EXAMPLE'},
                    identifier:{value:'req-123'}};
    const metadata = await page.addScriptTag({type:'application/ld+json',content:JSON.stringify(schema)});
    assert.deepEqual(await checkJob(), {missing:[],conflicts:[]});
    await metadata.evaluate(el => el.textContent = JSON.stringify({'@type':'JobPosting',title:'Platform Engineer',
      hiringOrganization:{name:'Other'},identifier:{value:'REQ-456'}}));
    assert.deepEqual((await checkJob()).conflicts, ['company','requisition']);
    await metadata.evaluate(el => el.remove());
    assert.deepEqual(await page.evaluate(() => inspectOrFill(location.href).plan.map(f => f.key)),
                     ['file', null, 'letter', null]);
    const fillEU = () => page.evaluate(() => inspectOrFill(location.href, {
      plan: inspectOrFill(location.href).plan,
      values: {letter: 'Dear team,\r\n\r\nReviewed text', file: 'JVBERi0='}, filename: 'resume.pdf'
    }));
    await page.locator('#cover_letter_text').evaluate(el => {
      el.addEventListener('input', () => { el.value = 'Changed'; }, {once: true});
    });
    assert((await fillEU()).error);
    assert.equal(await page.inputValue('#resume'), '');
    await page.fill('#cover_letter_text', '');
    await page.evaluate(() => {
      const form = document.querySelector('form');
      form.insertAdjacentHTML('beforeend', '<div role="status">Parsing CV</div>');
    });
    assert.match(await page.evaluate(() => inspectOrFill(location.href).error), /in progress/);
    await page.evaluate(() => {
      document.querySelector('[role=status]').remove();
      document.querySelector('#resume').addEventListener('change', () => {
        const form = document.querySelector('form');
        form.setAttribute('aria-busy','true');
        setTimeout(() => {
          form.removeAttribute('aria-busy');
          form.insertAdjacentHTML('beforeend','<div role=alert>Failed to upload this file</div>');
        }, 650);
      }, {once:true});
    });
    assert.match((await fillEU()).error, /upload error/);
    await page.evaluate(() => {
      document.querySelector('form').reset();
      document.querySelector('[role=alert]').remove();
    });
    assert.deepEqual(await fillEU(), {filled: ['Cover letter', 'Resume/CV']});
    assert.equal(await page.inputValue('#cover_letter_text'), 'Dear team,\n\nReviewed text');
    assert.equal(await page.locator('#resume').evaluate(el => el.files[0].name), 'resume.pdf');
    assert.equal(await page.inputValue('#cover_letter'), '');
    for (const url of ['https://job-boards.greenhouse.io/example/jobs/123', 'https://jobs.lever.co/example/abc/apply']) {
      assert(await supported(url));
      await page.route(url, route => route.fulfill({contentType: 'text/html', body: `
        <form><label>Full name * <input type="text" required></label>
        <label>Cover letter<textarea></textarea></label>
        <label>Resume/CV<input type="file"></label>
        <label>Notice period<input type="text" value="existing answer"></label>
        <label>Consent<input type="checkbox" required></label><button>Submit</button></form>`}));
      await page.goto(url);
      await page.addScriptTag({content: source});
      const invoke = (target, payload) => page.evaluate(({target, payload}) =>
        inspectOrFill(target, payload), {target, payload});
      const {plan} = await invoke(url);
      assert.deepEqual(plan.map(field => field.key), ['name','letter','file',null,null]);
      const payload = {plan, values:{name:'Test Applicant', letter:'Reviewed text', file:'JVBERi0='}, filename:'cv.pdf'};
      assert((await invoke(url + '?changed', payload)).error);
      await page.evaluate(() => document.body.insertAdjacentHTML('afterbegin', '<div aria-current="step">Page 2</div>'));
      assert.match((await invoke(url, payload)).error, /Fields changed/);
      assert.equal(await page.inputValue('input[type=text] >> nth=0'), '');
      await page.evaluate(() => document.querySelector('[aria-current=step]').remove());
      assert(!JSON.stringify(plan).includes('existing answer'));
      await page.evaluate(() => document.querySelector('input[type=file]').accept = '.docx');
      assert((await invoke(url)).plan[2].incompatible);
      assert((await invoke(url, payload)).error);
      await page.evaluate(() => document.querySelector('input[type=file]').removeAttribute('accept'));
      await page.evaluate(() => document.querySelector('input').addEventListener('input', () =>
        document.querySelector('form').insertAdjacentHTML('beforeend', '<div role=status>Autosaving…</div>'), {once:true}));
      assert.match((await invoke(url, payload)).error, /processing/);
      assert.equal(await page.inputValue('textarea'), '');
      assert.equal(await page.inputValue('input[type=file]'), '');
      await page.evaluate(() => {
        document.querySelector('[role=status]').remove();
        document.querySelector('form').reset();
      });
      for (const fragment of ['<input type=password>', '<h2>Existing profile</h2>',
          '<div role=alert>Could not save draft</div>',
          '<div role=alert>Upload failed</div>', '<div class=g-recaptcha>Check</div>', '<h2>Attestation</h2>']) {
        await page.evaluate(html => document.body.insertAdjacentHTML('afterbegin', html), fragment);
        assert((await invoke(url)).error);
        assert((await invoke(url, payload)).error);
        await page.evaluate(() => document.body.firstElementChild.remove());
      }
      await page.evaluate(() => document.querySelector('input').addEventListener('change', () =>
        document.querySelector('form').insertAdjacentHTML('beforeend', '<input id=conditional required>'), {once:true}));
      assert.match((await invoke(url, payload)).error, /Fields changed/);
      assert.equal(await page.inputValue('textarea'), '');
      assert.equal(await page.inputValue('input[type=file]'), '');
      await page.evaluate(() => {
        document.querySelector('#conditional').remove();
        document.querySelector('input').value = '';
        document.querySelector('textarea').addEventListener('change', () =>
          document.querySelector('input').value = 'overwritten', {once:true});
      });
      assert.match((await invoke(url, payload)).error, /answer changed/);
      assert.equal(await page.inputValue('input[type=file]'), '');
      await page.evaluate(() => {
        document.querySelector('form').reset();
        const file = document.querySelector('input[type=file]');
        file.addEventListener('change', () => setTimeout(() => file.value = '', 30), {once:true});
      });
      assert.match((await invoke(url, payload)).error, /attachment/);
      await page.evaluate(() => document.querySelector('form').reset());
      await page.fill('textarea', 'existing');
      assert((await invoke(url, payload)).error);
      assert.equal(await page.inputValue('input[type=text] >> nth=0'), '');
      await page.fill('textarea', '');
      assert.equal((await invoke(url, payload)).filled.length, 3);
      assert.equal(await page.inputValue('textarea'), 'Reviewed text');
      assert.equal(await page.locator('input[type=file]').evaluate(el=>el.files[0].name), 'cv.pdf');
      assert.equal(await page.inputValue('input[type=text] >> nth=1'), 'existing answer');
      assert.equal(await page.isChecked('input[type=checkbox]'), false);
      assert.equal(page.url(), url);
    }
    const rippling = 'https://ats.rippling.com/test/jobs/aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa/apply' +
      '?jobBoardSlug=test&jobId=aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa&step=application';
    await page.route(rippling, route => route.fulfill({contentType:'text/html', body: `
      <form><div><div>CV*</div><div>Total 0 file selected</div>
      <div><label>Attach<input type=file hidden data-testid="input-resume" accept=".pdf"></label></div>
      </div><label>First name<input type=text></label></form>`}));
    await page.goto(rippling);
    await page.addScriptTag({content:source});
    assert(await supported(rippling));
    const inspected = await page.evaluate(() => inspectOrFill(location.href));
    assert.deepEqual(inspected.plan.map(f => f.key), ['file','first_name']);
    await page.evaluate(() => document.querySelector('input[type=file]').addEventListener('change', () => {
      document.querySelector('form').setAttribute('aria-busy', 'true');
      setTimeout(() => {
        document.querySelector('form > div > div:nth-child(2)').textContent = 'Total 1 file selected';
        document.querySelector('input[type=text]').value = 'Parsed name';
        document.querySelector('form').removeAttribute('aria-busy');
      }, 50);
    }, {once:true}));
    const parsing = await page.evaluate(plan => inspectOrFill(location.href, {
      plan, values:{file:'JVBERi0='}, filename:'cv.pdf'
    }), inspected.plan);
    assert.match(parsing.error, /Fields changed/);
    const afterParsing = await page.evaluate(() => inspectOrFill(location.href));
    assert.deepEqual(afterParsing.plan.map(f => f.key), [null]);
    assert(!JSON.stringify(afterParsing).includes('Parsed name'));
    // Chromium can follow HTTP redirects outside Playwright's route handler.
    // Both ends of this redirect must stay on the isolated test server.
    const board = origin + '/demo-board/';
    const destination = origin + '/applications/rehearsal/';
    await page.route(board, route => route.fulfill({status:302, headers:{location:destination}}));
    await page.goto(board);
    await page.addScriptTag({content: source});
    assert.equal(page.url(), destination);
    assert.match(await page.evaluate(board => inspectOrFill(board).error, board), /destination changed/);
    assert.deepEqual(errors, []);
  } catch (err) {
    console.error(errors, await page.locator('#practice-status, #suggest-status').allTextContents());
    throw err;
  } finally { await browser.close(); }
})().catch(err => {console.error(err);process.exitCode=1});
"""
        from .models import CareerRelease
        hashes = CareerRelease.objects.get().checksums
        subprocess.run(["node", "-e", script], check=True, env={
            **os.environ, "TEST_SERVER": self.live_server_url, "TEST_SESSION": self.client.session.session_key,
            "RESUME_HASH": hashes["resume"], "CV_HASH": hashes["cv"],
            "ADAPTER": str(Path(__file__).with_name("apply_extension") / "adapter.js"),
            "RELEASE": pending.url.rstrip("/").split("/")[-1],
        })
        self.assertFalse(Opportunity.objects.exists())
        self.assertFalse(Application.objects.exists())
