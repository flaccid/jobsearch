const $ = selector => document.querySelector(selector);
$('#settings').onclick = () => chrome.runtime.openOptionsPage();
const statusText = text => { $('#status').textContent = text; };
const clear = () => chrome.storage.session.remove('packet');
$('#clear').onclick = async () => {
  const [tab] = await chrome.tabs.query({active: true, currentWindow: true});
  await chrome.storage.session.remove(['packet', 'dashboard', `watch:${tab.id}`]);
  await chrome.action.setBadgeText({tabId: tab.id, text: ''});
  await chrome.action.setTitle({tabId: tab.id, title: chrome.runtime.getManifest().name});
  for (const selector of ['#review', '#refresh', '#clear', '#return', '#compare']) $(selector).hidden = true;
  $('#summary').textContent = $('#observed').textContent = '';
  statusText('Cleared. Your saved Jobsearch draft and any entries on the employer form are unchanged.');
};
$('#refresh').onclick = () => location.reload();

async function run(tab, func, ...args) {
  const target = {tabId: tab.id};
  if (tab.reviewedDocument) target.documentIds = [tab.reviewedDocument];
  const [frame] = await chrome.scripting.executeScript({target, func, args}).catch(() => {
    throw new Error('The tab changed or is unavailable. Reopen the extension to inspect again.');
  });
  if (!frame?.result || frame.result.error) throw new Error(frame?.result?.error || 'Inspect the form again.');
  return frame.result;
}

async function savedPDF(packet) {
  const result = await run({id: packet.sourceTab}, async (source, expected) => {
    if (location.href !== source) return {error: 'Re-stage the packet.'};
    const response = await fetch(location.pathname + 'files/document/', {
      mode: 'same-origin', redirect: 'error', cache: 'no-store',
    });
    const file = await response.blob();
    if (!response.ok || file.type !== 'application/pdf' || file.size > 5 * 1024 * 1024)
      return {error: 'Saved PDF unavailable or over 5 MB.'};
    const digest = await crypto.subtle.digest('SHA-256', await file.arrayBuffer());
    const hex = Array.from(new Uint8Array(digest), n => n.toString(16).padStart(2, '0')).join('');
    if (hex !== expected) return {error: 'Wrong PDF. Check the saved packet.'};
    return new Promise(resolve => {
      const reader = new FileReader();
      reader.onload = () => resolve({data: reader.result.split(',')[1]});
      reader.onerror = () => resolve({error: 'Could not read PDF.'});
      reader.readAsDataURL(file);
    });
  }, packet.sourceUrl, packet.checksum);
  return result.data;
}

async function bankFor(packet) {
  if (!packet.include) return {};
  return run({id: packet.sourceTab}, async (source, rippling) => {
    if (location.href !== source || !document.getElementById('saved-handoff')) return {error: 'Re-stage the draft.'};
    const response = await fetch(location.pathname + 'prefill/', {mode: 'same-origin', redirect: 'error', cache: 'no-store'});
    if (!response.ok) return {error: 'Answer bank unavailable. Re-stage the draft.'};
    const bank = await response.json();
    if (rippling) bank.packetAnswers = document.querySelector('#packet-editor textarea[name="answers"]')?.defaultValue || '';
    return bank;
  }, packet.sourceUrl, new URL(packet.url).hostname === 'ats.rippling.com');
}

function offerReview(job, params, hash) {
  const link = new URL(job.sourceUrl);
  link.search = new URLSearchParams({version: job.version, ...params});
  link.hash = hash;
  $('#summary').textContent = `${job.company} · ${job.title}`;
  $('#return').hidden = false;
  $('#return').onclick = () => chrome.tabs.create({url: link.href});
}

// Runs on demand in the active Workday tab. Only export visible experience
// controls, never the page HTML, session data, attachments or account fields.
function workdayExperience(url) {
  if (window.top !== window || location.href !== url || !/(^|\n)My Experience\s*(\n|$)/i.test(document.body.innerText))
    return {error: 'Open the My Experience step first.'};
  const fields = [];
  const section = /^(workExperience|education|certification|language|skills?|websites?|professionalExperience)(?=[-_\d]|$)/i;
  const heading = /^(Work Experience|Education|Certifications?|Languages?|Skills|Websites?)(?:\s+\d+)?$/i;
  let group = '';
  const selector = 'h1,h2,h3,h4,h5,[role=heading],input,textarea,select,[role=spinbutton],button[aria-haspopup],[contenteditable=true],[data-automation-id=selectedItem]';
  for (const el of document.querySelectorAll(selector)) {
    if (!el.getClientRects().length || getComputedStyle(el).visibility !== 'visible') continue;
    if (el.matches('h1,h2,h3,h4,h5,[role=heading]')) {
      group = heading.test(el.innerText.trim()) ? el.innerText.trim() : '';
      continue;
    }
    if (el.matches('input') && !['text','number','month','date','checkbox','url','search'].includes(el.type)) continue;
    const field = el.closest('[data-automation-id^="formField-"]');
    const name = field?.dataset.automationId.slice(10) || el.dataset.automationId || '';
    const id = el.id || '';
    const block = el.closest('[data-automation-id^="workExperience-"],[data-automation-id^="education-"],[data-automation-id^="certification-"],[data-automation-id^="language-"]');
    const record = (section.test(id) && id.split('--')[0]) || block?.dataset.automationId || group;
    if (!record || /password|email|phone|address|token|username/i.test(`${name} ${id}`)) continue;
    const label = el.labels?.[0]?.innerText || field?.querySelector('label,legend')?.innerText || name;
    const part = el.getAttribute('aria-label') || el.dataset.automationId || '';
    if (!label && !part && !section.test(id)) continue;
    const value = el.type === 'checkbox' ? el.checked : el.matches('select') ? el.selectedOptions[0]?.text :
      el.value || el.getAttribute('aria-valuetext') || el.getAttribute('aria-valuenow') || el.innerText || '';
    fields.push({record, label, part, field: section.test(id) ? id : name, value});
  }
  return fields.length ? {fields} : {error: 'No experience fields found. Check that the entries are expanded.'};
}

async function openPopup() {
  const [tab] = await chrome.tabs.query({active: true, currentWindow: true});
  if (!tab?.url) return statusText('Allow access to this tab and reopen the extension.');
  const url = new URL(tab.url);
  if (url.protocol === 'https:' && (['www.linkedin.com','linkedin.com','www.seek.com.au','seek.com.au'].includes(url.hostname)
      || url.hostname.endsWith('.myworkdayjobs.com'))) {
    const result = await run(tab, manualChecklist, tab.url);
    if (result.portal) $('#checklist').textContent = `${result.portal} · Read only\n${result.message}`;
  }
  if (url.protocol === 'https:' && url.hostname.endsWith('.myworkdayjobs.com') && url.pathname.includes('/apply')) {
    statusText('Save a local JSON copy of visible experience fields for review. Nothing is uploaded or edited.');
    $('#experience').hidden = false;
    $('#experience').onclick = async () => {
      try {
        const {fields} = await run(tab, workdayExperience, tab.url);
        const file = new Blob([JSON.stringify({fields}, null, 2)], {type: 'application/json'});
        const link = document.createElement('a');
        link.href = URL.createObjectURL(file);
        link.download = 'jobsearch-experience.json';
        link.click();
        setTimeout(() => URL.revokeObjectURL(link.href), 30000);
        statusText(`Exported ${fields.length} fields to ${link.download}. Check your downloads.`);
      } catch (error) { statusText(error.message); }
    };
    return;
  }
  const key = `watch:${tab.id}`;
  const {packet, dashboard, [key]: watch} = await chrome.storage.session.get(['packet', 'dashboard', key]);
  if (packet && packet.expires <= Date.now()) await clear();
  $('#clear').hidden = !(packet?.expires > Date.now() || dashboard?.expires > Date.now());
  if (['https://my.greenhouse.io', 'https://my.greenhouse.com'].includes(url.origin) && dashboard?.expires > Date.now()) {
    const {status, reason} = await run(tab, dashboardStatus, dashboard);
    const reasons = {
      page: 'Open the Applications list or the individual application on My Greenhouse.',
      different: 'This application ID differs from the one saved in Jobsearch. Open the linked application instead.',
      missing: 'Could not match both company and title. Make sure the application is visible.',
      multiple: 'More than one matching application. Check the status manually.',
      conflict: 'Multiple statuses on the matching application. Check the status manually.',
      unknownStage: 'Current stage found, but its wording was not recognised. Review the stage manually.',
      status: 'Matched the application. No explicit status found. Choose Review in Jobsearch to enter the status you see.',
    };
    const label = {not_shared: 'Not sharing updates', in_process: 'In process',
      resume_screening: 'Resume screening', review: 'In review'}[status] || status;
    statusText(status ? `Possible status: ${label}. Verify before saving.` : reasons[reason]);
    return offerReview(dashboard, status ? {status} : {tracking: 1}, 'tracking');
  }
  if (['https://my.greenhouse.io', 'https://my.greenhouse.com'].includes(url.origin)) {
    return statusText('Open the recorded application in Jobsearch and click the extension there → Check My Greenhouse. The check lasts 10 minutes.');
  }
  if (watch?.expires > Date.now() && new URL(watch.url).origin === url.origin &&
      (await chrome.scripting.executeScript({target:{tabId:tab.id},
        func:watchConfirmation, args:[watch.url,watch.expires]}))[0].result) {
    statusText('Possible submission detected. Check the receipt before recording it.');
    return offerReview(watch, {detected: 1}, 'submission');
  }
  const describe = data => `${data.company} · ${data.title}\n${data.url}\nDraft ${data.version}` +
    (data.requisition ? ` · Requisition ${data.requisition}` : '') + (data.document ? ` · ${data.document}.pdf` : '');
  if ((await workbenches()).includes(url.origin)
      && /^\/applications\/\d+\/$/.test(url.pathname)) {
    const data = await run(tab, expected => {
      if (location.href !== expected) return {error: 'The draft changed. Reopen the extension.'};
      const tracker = document.getElementById('dashboard-job');
      if (tracker) return {...JSON.parse(tracker.textContent), tracking: true};
      const packet = document.getElementById('saved-handoff');
      const identity = document.getElementById('destination-review');
      if (!packet && identity) return {...JSON.parse(identity.textContent), reviewOnly: true};
      return packet ? JSON.parse(packet.textContent) : {error: 'Save the draft and check the destination first.'};
    }, tab.url);
    if (data.tracking) {
      $('#summary').textContent = `${data.company} · ${data.title}`;
      $('#dashboard').hidden = false;
      $('#dashboard').onclick = async () => {
        await chrome.storage.session.set({dashboard: {...data, sourceUrl: tab.url, expires: Date.now() + 600000}});
        const path = /^\d{1,20}$/.test(data.applicationId) ? `applications/${data.applicationId}` : 'dashboard';
        await chrome.tabs.create({url: `https://my.greenhouse.io/${path}`});
      };
      return statusText('Open the extension again on My Greenhouse to check this application.');
    }
    $('#summary').textContent = describe(data);
    if (data.reviewOnly) {
      $('#stage').textContent = 'Open link for destination review';
      $('#existing').textContent = 'Compare an already open page';
      statusText('Review only. Open the extension on the final job page. No applicant details are staged.');
    } else if (!supportedForm(data.url)) return statusText('Save a direct Greenhouse, Lever or Rippling form URL for prefill.');
    $('#stage').hidden = false;
    $('#existing').hidden = false;
    $('#bank').hidden = !!data.reviewOnly;
    $('#stage').onclick = () => stage(true);
    $('#existing').onclick = () => stage(false);
    async function stage(open) {
      await chrome.storage.session.set({packet: {...data, include: $('#include').checked, sourceTab: tab.id,
        sourceUrl: tab.url, expires: Date.now() + 600000}});
      statusText('Staged. Keep this tab open and click this extension on the form within 10 minutes.');
      $('#stage').hidden = true;
      $('#existing').hidden = true;
      $('#clear').hidden = false;
      $('#bank').hidden = true;
      if (open) await chrome.tabs.create({url: data.openUrl || data.url});
    }
    return;
  }
  async function compare() {
    const observed = await run(tab, inspectDestination, tab.url);
    const {missing, conflicts} = compareDestination(packet, observed);
    $('#observed').textContent = `Current page · ${url.hostname}\nEmployer: ${observed.company || 'Unknown'}\n` +
      `Role: ${observed.title || 'Unknown'}\nRequisition: ${observed.requisition || 'Unknown'}` +
      (missing.length ? `\nCheck manually: ${missing.join(', ')}` : '');
    if (conflicts.length) throw new Error(`Different ${conflicts.join(', ')}. Check the posting manually. Prefill paused.`);
    return {observed, missing};
  }
  if (!packet || packet.expires <= Date.now() || packet.reviewOnly || !supportedForm(tab.url) || packet.url !== tab.url) {
    if (!packet && watch?.url === tab.url && watch.expires > Date.now() && watch.attempt) {
      return statusText('Last attempt: ' + watch.attempt + ' Check the form before continuing. The staged packet was cleared after use.');
    }
    if (packet?.expires > Date.now()) {
      $('#summary').textContent = describe(packet);
      if (url.protocol !== 'https:') return statusText('Switch to the final HTTPS job page.');
      $('#compare').hidden = false;
      $('#compare').onclick = async () => {
        try {
          if (packet.expires <= Date.now()) throw new Error('Review expired. Re-stage the job.');
          const {missing} = await compare();
          statusText((missing.length ? 'Incomplete match.' : 'Job details match.') +
            ' Verify the URL and save the final form in Jobsearch before staging again.');
        } catch (error) { statusText(error.message); }
      };
      return statusText('Review only. A new URL needs a fresh review in Jobsearch.');
    }
    return statusText((packet ? 'Packet expired.' : 'No packet staged.') +
      ' To stage a new packet in Jobsearch, open the saved draft and choose “Stage for an already open form”.');
  }
  $('#summary').textContent = describe(packet);
  const session = {url: tab.url, sourceUrl: packet.sourceUrl, company: packet.company,
    title: packet.title, version: packet.version, expires: Date.now() + 3600000};
  await chrome.storage.session.set({[key]: session});
  await chrome.action.setBadgeText({tabId:tab.id, text:''});
  await chrome.action.setTitle({tabId:tab.id, title:chrome.runtime.getManifest().name});
  const [initial] = await chrome.scripting.executeScript({target: {tabId: tab.id},
    func: watchConfirmation, args: [session.url, session.expires]});
  if (initial.result) return offerReview(session, {detected: 1}, 'submission');
  if (!initial.documentId) return statusText('Cannot identify this document. Update the browser or use manual handoff.');
  tab.reviewedDocument = initial.documentId;
  $('#refresh').hidden = false;
  const identity = await compare();
  $('#verify-job').hidden = !identity.missing.length;
  const {plan} = await run(tab, inspectOrFill, tab.url);
  const bank = await bankFor(packet);
  const rippling = url.hostname === 'ats.rippling.com';
  const choices = rippling ? screeningChoices(bank.packetAnswers || '', packet.company) : [];
  // A screening choice can reveal a new question or a manual step. Reinspect
  // before offering another, rather than clicking through a stale list.
  const pending = choices.length ? (await run(tab, ripplingChoices, tab.url, choices)).pending.slice(0, 1) : [];
  if (pending.length) {
    $('#answers').textContent = pending.map(c => `${c.question}\n${c.answer}`).join('\n\n');
    $('#choices').hidden = false;
    $('#choices').onclick = () => fill('choices');
  }
  const values = {};
  const attachments = [];
  $('#fields').textContent = plan.map(field => {
    let value = field.incompatible ? 'File format not accepted — attach manually'
      : field.existing ? 'Already filled — verify manually' : 'Review manually';
    let saved = field.key === 'letter' ? packet.letter?.replace(/\r\n?/g, '\n')
      : field.key === 'name' ? bank.full_name || packet.name
      : field.key?.startsWith('answer:') ? bank.screening?.[field.key.slice(7)] : bank[field.key];
    if (field.key === 'phone' && field.dialCode) {
      const number = saved?.replace(/[\s().-]/g, '');
      // Only omit the prefix if the widget already displays the matching calling code.
      saved = /^\+\d{1,3}$/.test(field.dialCode) && number?.startsWith(field.dialCode)
        ? number.slice(field.dialCode.length) : null;
    }
    if (field.key === 'file') {
      if (!rippling) attachments.push(`${packet.document}.pdf`);
      value = `${rippling ? 'Separate upload' : 'Optional'}: ${packet.document}.pdf`;
    } else if (field.key === 'letterFile' && packet.letter) {
      attachments.push('cover-letter.docx');
      value = 'Optional cover-letter.docx';
    } else if (field.key && saved && (field.limit < 0 || saved.length <= field.limit) &&
               (field.type !== 'select-one' || field.options.split('|').includes(saved))) {
      value = values[field.key] = saved;
    }
    const disclosure = field.key && field.type === 'file'
      ? (rippling && field.key === 'file' ? 'May upload and parse immediately' : 'May upload immediately')
      : values[field.key] ? 'May autosave on entry' : '';
    return `${field.label || field.type}${field.required ? ' *' : ''}: ${value}${disclosure ? '\n' + disclosure : ''}`;
  }).join('\n\n');
  $('#review').hidden = false;
  $('#fill').hidden = !Object.keys(values).length;
  if (rippling) {
    const needsCV = plan.some(field => field.key === 'file');
    $('#resume').hidden = !needsCV;
    $('#resume').onclick = () => fill('resume');
    $('#refresh').hidden = false;
    $('#fill').hidden = !Object.keys(values).length;
    statusText(needsCV
      ? 'Upload the CV first. Wait for Rippling to finish parsing, then recheck empty fields before filling the rest.'
      : 'Check the CV, phone and location. Review screening answers separately below.');
  }
  if (attachments.length) {
    $('#all').textContent = 'Fill & attach ' + attachments.join(' + ');
    $('#all').hidden = false;
    $('#fill').textContent = 'Fill without files';
    $('#fill').hidden = !Object.keys(values).length;
  }
  $('#all').onclick = () => fill('all');
  $('#fill').onclick = () => fill('text');
  async function fill(mode) {
    if (identity.missing.length && !$('#checked-job').checked)
      return statusText('Check the employer, role and posting, then tick the box before continuing.');
    $('#choices').disabled = true;
    $('#resume').disabled = true;
    $('#all').disabled = true;
    $('#fill').disabled = true;
    try {
      const selected = mode === 'resume' ? {} : {...values};
      if (mode === 'resume' || (mode === 'all' && !rippling && plan.some(field => field.key === 'file')))
        selected.file = await savedPDF(packet);
      if (mode === 'all' && attachments.includes('cover-letter.docx')) selected.letterFile = letterDocument(packet.letter);
      if (mode !== 'choices' && !Object.keys(selected).length) throw new Error('No fields to fill. Complete this form manually.');
      const latest = (await chrome.storage.session.get('packet')).packet;
      if (latest?.expires !== packet.expires || packet.expires <= Date.now()) throw new Error('Re-stage the packet.');
      const fresh = await run({id: packet.sourceTab}, async sourceUrl => {
        const current = document.getElementById('saved-handoff');
        if (!current || location.href !== sourceUrl) return {valid: false};
        const response = await fetch(sourceUrl, {mode: 'same-origin', redirect: 'error', cache: 'no-store'});
        const doc = new DOMParser().parseFromString(await response.text(), 'text/html');
        return {valid: response.ok && current.textContent === doc.getElementById('saved-handoff')?.textContent,
                answers: doc.querySelector('#packet-editor textarea[name="answers"]')?.defaultValue || '',
                data: JSON.parse(current.textContent)};
      }, packet.sourceUrl);
      if (!fresh.valid || Object.keys(fresh.data).some(key => fresh.data[key] !== packet[key])) {
        throw new Error('The saved packet changed. Re-stage it in Jobsearch.');
      }
      const currentBank = await bankFor(packet);
      if (mode === 'choices' && fresh.answers !== bank.packetAnswers) throw new Error('Saved answers changed. Re-stage the draft.');
      if (Object.keys(bank).some(k => k === 'screening'
          ? Object.keys(bank.screening).some(q => currentBank.screening?.[q] !== bank.screening[q])
          : currentBank[k] !== bank[k])) throw new Error('Answers changed. Inspect again.');
      const latestJob = await compare();
      if (Object.keys(identity.observed).some(k => latestJob.observed[k] !== identity.observed[k]))
        throw new Error('The job details changed. Inspect again.');
      // Rippling parses the CV asynchronously and can rebuild the form. Allow
      // re-inspection within the original staging window, without extending it.
      if (!rippling) {
        await clear();
        $('#clear').hidden = true;
        $('#refresh').hidden = true;
      }
      let attempt = 'Prefill was interrupted. Check which fields and attachments are present.';
      try {
        if (mode === 'choices') {
          const current = await run(tab, inspectOrFill, tab.url);
          if (JSON.stringify(current.plan) !== JSON.stringify(plan)) throw new Error('Fields changed. Inspect again.');
          await run(tab, ripplingChoices, tab.url, pending, true);
          attempt = 'Applied one screening answer. Verify it and recheck empty fields for the next question.';
          return statusText(attempt);
        }
        statusText('Checking the form for changes and validation errors. Keep this popup open.');
        const result = await run(tab, inspectOrFill, tab.url, {plan, values: selected, filename: packet.document + '.pdf'});
        if (mode === 'resume') {
          attempt = 'Check the CV upload. When parsing finishes, click Recheck empty fields or reopen the extension.';
          return statusText(attempt);
        }
        attempt = `Prefilled ${result.filled.length} fields. ` +
          (selected.file || selected.letterFile ? 'Check upload completion and parsed details.' : 'No files selected.');
        statusText(`${attempt} ${pending.length ? 'Recheck empty fields to review screening answers.' : 'Verify before submitting. After submission, open this extension on the confirmation page to record it.'}`);
      } catch (error) {
        attempt = 'Prefill paused. Review entries and uploads before retrying.';
        statusText(error.message + (rippling ? ' Recheck after manual changes.' : ' Re-stage the saved draft to resume.'));
      } finally {
        const current = (await chrome.storage.session.get(key))[key];
        if (current?.expires === session.expires) await chrome.storage.session.set({[key]: {...current, attempt}});
      }
    } catch (error) { statusText(error.message); }
  }
}
openPopup().catch(error => statusText(error.message));
