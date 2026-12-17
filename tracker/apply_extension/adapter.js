// Read-only assistance on hosted, multi-step applications. Isolated world:
// return only counters and fixed labels, never field values or employer text.
function manualChecklist(url) {
  if (window.top !== window || location.href !== url) return null;
  const site = new URL(url);
  if (site.protocol !== 'https:' || site.username || site.password || site.port) return null;
  const visible = el => el.getClientRects().length && getComputedStyle(el).visibility === 'visible';
  const find = selector => [...document.querySelectorAll(selector)].filter(visible);
  let portal, root;
  if (['www.linkedin.com', 'linkedin.com'].includes(site.hostname) && site.pathname.startsWith('/jobs/')) {
    portal = 'LinkedIn Easy Apply';
    root = find('.jobs-easy-apply-modal, [role=dialog][aria-label*="Easy Apply" i]');
  } else if (['www.seek.com.au', 'seek.com.au'].includes(site.hostname) &&
             /^\/job\/\d+\/apply(?:\/|$)/.test(site.pathname)) {
    portal = 'SEEK Apply';
    root = find('main form');
  } else if (/^[a-z0-9.-]+\.myworkdayjobs\.com$/.test(site.hostname) && /\/apply(?:\/|$)/.test(site.pathname)) {
    portal = 'Workday';
    root = find('[data-automation-id="applyFlowPage"],[data-automation-id="applyFlow"]');
    if (!root.length) root = find('main form');
  } else return {portal: ''};
  if (root.length !== 1) return {portal, message: 'Open one application step to inspect it. Check all fields manually.'};
  const controls = [...root[0].querySelectorAll('input,textarea,select,[role=combobox]')]
    .filter(el => visible(el) && !el.disabled && el.type !== 'hidden');
  if (controls.some(el => el.type === 'password' || el.autocomplete === 'one-time-code'))
    return {portal, message: 'Complete sign-in manually, then reopen the extension.'};
  const required = controls.filter(el => el.required || el.getAttribute('aria-required') === 'true');
  const errors = controls.filter(el => el.getAttribute('aria-invalid') === 'true' || el.validity?.valid === false);
  return {portal, message: `Visible controls: ${controls.length} · Marked required: ${required.length} · ` +
    `Check validation: ${errors.length}. Verify attachments and answers manually. Reopen on each step.`};
}

// Only direct employer forms. No broad host permission, cookie access or submit action.
function supportedForm(url) {
  const site = new URL(url);
  if (site.protocol !== 'https:' || site.username || site.password || site.port) return false;
  if (site.hostname === 'ats.rippling.com') {
    const match = site.pathname.match(/^\/(?:[a-z]{2}-[A-Z]{2}\/)?([\w-]+)\/jobs\/([a-f0-9-]{36})\/apply$/);
    return !!match && !site.hash &&
      site.search === `?jobBoardSlug=${match[1]}&jobId=${match[2]}&step=application`;
  }
  if (['boards.greenhouse.io', 'job-boards.greenhouse.io', 'job-boards.eu.greenhouse.io'].includes(site.hostname)) {
    return /^\/[\w-]+\/jobs\/\d+\/?$/.test(site.pathname);
  }
  return site.hostname === 'jobs.lever.co' && /^\/[\w-]+\/[\w-]+\/apply\/?$/.test(site.pathname);
}

// Only read job metadata, never controls, applicant details or the page body.
// Executed independently in the active tab; no packet is passed into the page.
function inspectDestination(url) {
  if (location.href !== url || location.protocol !== 'https:' || window.top !== window)
    return {error: 'The destination changed.'};
  const clean = value => typeof value === 'string' ? value.replace(/\s+/g, ' ').trim().slice(0, 200) : '';
  const jobs = [];
  for (const script of [...document.querySelectorAll('script[type="application/ld+json"]')].slice(0, 20)) {
    if (script.textContent.length > 200000) continue;
    let data;
    try { data = JSON.parse(script.textContent); } catch { continue; }
    for (const item of [data].flat()) {
      for (const entry of [item, ...(Array.isArray(item?.['@graph']) ? item['@graph'] : [])]) {
        if ([entry?.['@type']].flat().includes('JobPosting')) jobs.push(entry);
      }
    }
  }
  if (jobs.length > 1) return {error: 'Multiple vacancies found. Open the individual job and review it again.'};
  const job = jobs[0];
  const heading = selector => {
    const el = [...document.querySelectorAll(selector)].find(el => el.getClientRects().length &&
      getComputedStyle(el).visibility === 'visible' && !el.closest('form,[contenteditable]'));
    return clean(el?.innerText);
  };
  const id = job?.identifier?.value ?? job?.identifier;
  const req = heading('[data-testid="requisition-id"],.requisition-id,[itemprop="identifier"]');
  const title = clean(job?.title) || heading('.posting-headline h2,.app-title,h1');
  return {
    company: clean(job?.hiringOrganization?.name) || heading('[itemprop="hiringOrganization"],.company-name,[data-testid="company-name"]'),
    title: /^(?:apply(?: now| for this job)?|(?:job )?application(?: form)?|personal information)$/i.test(title) ? '' : title,
    requisition: clean(typeof id === 'number' ? String(id) : id) ||
      req.replace(/^(?:job\s+)?req(?:uisition)?(?:\s+(?:id|number|no\.?))?\s*[:#]?\s*/i, ''),
  };
}

function compareDestination(packet, observed) {
  const normalize = value => (value || '').trim().replace(/\s+/g, ' ').toLowerCase();
  const missing = [], conflicts = [];
  for (const key of ['company', 'title', 'requisition']) {
    if (!normalize(packet[key]) || !normalize(observed[key])) missing.push(key);
    else if (normalize(packet[key]) !== normalize(observed[key])) conflicts.push(key);
  }
  return {missing, conflicts};
}

// Only exact, per-application answers. Never infer work rights from location
// or carry SMS consent from another opportunity.
function screeningChoices(text, company) {
  const lines = text.split(/\r?\n/).map(line => line.trim());
  const choices = [];
  for (const question of ['Are you currently legally authorised to work in Australia?',
    'Will you require employment sponsorship in the future?']) {
    const matches = lines.filter(line => line.startsWith(question));
    if (matches.length !== 1) continue;
    const answer = matches[0].slice(question.length).trim().match(/^(Yes|No)\.?$/);
    if (answer) choices.push({question, answer: answer[1]});
  }
  const prefix = `SMS updates about this ${company} application: `;
  const sms = lines.filter(line => line.startsWith(prefix));
  if (company && sms.length === 1 && sms[0] === prefix + 'Yes, I consent.') {
    choices.push({question: `Tick Yes or No to indicate your agreement to receive text message updates from ${company} regarding your job application. Frequency may vary. Message and data rates may apply. Reply HELP for assistance. Reply STOP to opt out of future messaging.`,
      answer: 'Yes', sms: true});
  }
  return choices;
}

// Runs separately from uploads, on an explicit review click. Resolve each
// question again after React updates the form and only use its own listbox.
async function ripplingChoices(url, choices, apply = false) {
  const valid = () => location.href === url && location.hostname === 'ats.rippling.com' && window.top === window;
  const visible = el => el?.getClientRects().length && getComputedStyle(el).visibility === 'visible';
  function control(choice) {
    const fields = [...document.querySelectorAll('form [data-testid="field"]')].filter(field =>
      visible(field) && field.previousElementSibling?.innerText.trim() === choice.question);
    if (fields.length !== 1) return;
    const field = fields[0];
    if (choice.sms) {
      const radios = [...field.querySelectorAll('[role="radio"][data-testid="radio-label-sms_opt_in"]')];
      if (radios.length !== 2 || !radios.every(r => visible(r) && r.getAttribute('aria-checked') === 'false' &&
          !r.querySelector('input:checked') && r.getAttribute('aria-disabled') !== 'true')) return;
      return radios.find(r => r.dataset.value === 'true' && r.innerText.trim() === 'Yes – I consent to receiving text messages');
    }
    const boxes = field.querySelectorAll('[data-testid^="customQuestions."] [role="combobox"]');
    const box = boxes[0];
    if (boxes.length === 1 && visible(box) && box.innerText.trim() === 'Select' &&
        box.getAttribute('aria-disabled') === 'false' && box.getAttribute('aria-expanded') === 'false') return box;
  }
  if (!valid()) return {error: 'The destination changed.'};
  if (!apply) return {pending: choices.filter(control)};
  const wait = async check => {
    for (let i = 0; i < 30 && valid(); i++) {
      if (check()) return true;
      await new Promise(resolve => setTimeout(resolve, 50));
    }
    return false;
  };
  const changed = {error: 'Screening fields changed. Check the answers and recheck empty fields.'};
  for (const choice of choices) {
    const el = control(choice);
    if (!valid() || !el) return changed;
    el.click();
    if (choice.sms) {
      if (!await wait(() => el.getAttribute('aria-checked') === 'true')) return changed;
      continue;
    }
    const list = () => document.getElementById(el.getAttribute('aria-controls'));
    if (!await wait(() => visible(list()) && list().getAttribute('role') === 'listbox' &&
        list().querySelectorAll('[role="option"]').length === 2)) return changed;
    const options = [...list().querySelectorAll('[role="option"]')];
    if (!valid() || !el.isConnected || el.getAttribute('aria-expanded') !== 'true' ||
        !options.every(o => visible(o) && o.getAttribute('aria-disabled') === 'false' &&
          o.getAttribute('aria-selected') === 'false') ||
        options.map(o => o.innerText.trim()).sort().join('|') !== 'No|Yes') return changed;
    options.find(o => o.innerText.trim() === choice.answer).click();
    if (!await wait(() => el.isConnected && el.innerText.trim() === choice.answer)) return changed;
  }
  return {count: choices.length};
}

// Executed in an isolated world. Inspection returns labels and types, never existing answers.
function inspectOrFill(url, approved = null, checking = false) {
  if (location.href !== url || window.top !== window) return {error: 'The destination changed.'};
  const rippling = location.hostname === 'ats.rippling.com';
  const shown = el => el.getClientRects().length && getComputedStyle(el).visibility === 'visible';
  const has = selector => [...document.querySelectorAll(selector)].some(shown);
  if (has('input[type=password],input[autocomplete="one-time-code"],iframe[title*="captcha" i],.g-recaptcha,.h-captcha'))
    return {error: 'Complete login or verification manually, then recheck the form.'};
  if (has('[aria-invalid=true],input:user-invalid,textarea:user-invalid,select:user-invalid') ||
      [...document.querySelectorAll('[role=alert],.error-message')].some(el => shown(el) &&
        /invalid|required|too large|unsupported|not allowed|(?:upload|save|autosave) failed|rejected|failed to (?:upload|save)|could not (?:upload|parse|save)|error (?:uploading|saving)/i.test(el.innerText)))
    return {error: 'Resolve the validation or upload error manually, then recheck the form.'};
  const processing = () => has('form[aria-busy=true],form [aria-busy=true],form progress:not([value])') ||
    [...document.querySelectorAll('form progress,form [role=progressbar],form [role=status],form [aria-live]')]
      .some(el => shown(el) && (el.matches('progress') ? el.position < 1 :
        el.matches('[role=progressbar]') ? !el.hasAttribute('aria-valuenow') ||
          Number(el.getAttribute('aria-valuenow')) < Number(el.getAttribute('aria-valuemax') || 100) :
          /\b(?:(?:auto[- ]?)?saving|uploading|parsing|processing (?:file|document|r[eé]sum[eé]|cv))\b/i.test(el.innerText)));
  if (!checking && processing()) return {error: 'Save, upload or parsing in progress. Wait for it to finish, then recheck.'};
  if ([...document.querySelectorAll('h1,h2,h3,legend,[role=heading],[role=dialog]')].some(el => shown(el) &&
      /\b(?:existing (?:account|profile)|already (?:applied|submitted)|sign in to apply|start assessment|attestation|skills assessment)\b/i.test(el.innerText)))
    return {error: 'Check the existing application, profile or required manual step before continuing.'};
  // Rippling hides the file controls behind visible drop targets, and can clear
  // input.value after uploading. Require the empty counter as well.
  function uploadLabel(el) {
    if (!rippling || el.type !== 'file' || !el.form || !el.labels?.[0]?.getClientRects().length) return '';
    const text = el.parentElement?.parentElement?.parentElement?.innerText || '';
    if (!/^Total 0 file selected$/m.test(text)) return '';
    if (el.dataset.testid === 'input-resume' && /^CV\*?$/m.test(text)) return 'Resume/CV';
    if (el.dataset.testid === 'input-cover_letter' && /^Cover letter\*?$/m.test(text)) return 'Cover letter';
    return '';
  }
  const visible = el => el.type === 'file' && rippling ? !!uploadLabel(el) : el.getClientRects().length;
  const rules = {
    'full name': ['name', 'text'],
    'first name': ['first_name', 'text'],
    'last name': ['last_name', 'text'],
    'preferred first name': ['preferred_name', 'text'],
    'email': ['email', 'email text'],
    'email address': ['email', 'email text'],
    'phone': ['phone', 'tel text'],
    'phone number': ['phone', 'tel text'],
    'linkedin profile': ['linkedin', 'url text'],
    'linkedin url': ['linkedin', 'url text'],
    'portfolio url': ['portfolio', 'url text'],
    'preferred interview format': ['interview_format', 'select-one text'],
    'cover letter': ['letter', 'textarea'],
    'résumé': ['file', 'file'],
    'resume': ['file', 'file'],
    'resume/cv': ['file', 'file'],
    'résumé/cv': ['file', 'file'],
    'resume or cv': ['file', 'file'],
  };
  const controls = Array.from(document.querySelectorAll('input,textarea,select'))
    .filter(el => visible(el) && !el.disabled && !el.readOnly &&
      !['hidden', 'password', 'submit', 'button', 'reset'].includes(el.type) &&
      getComputedStyle(el).visibility === 'visible');
  const step = [...document.querySelectorAll('[aria-current=step]')].filter(shown)
    .map(el => el.innerText.trim().slice(0, 120)).join('|');
  const plan = controls.map(el => {
    const container = el.labels?.[0];
    const caption = container?.contains(el)
      ? Array.from(container.childNodes).filter(node => node !== el).map(node => node.textContent).join(' ')
      : container?.innerText;
    let label = (caption || el.getAttribute('aria-label') || '')
      .replace(/\s+/g, ' ').trim().replace(/\s*\*$/, '');
    // Greenhouse labels both uploads "Attach" and both manual text fields "Enter manually".
    const greenhouse = location.hostname.endsWith('.greenhouse.io') && el.form?.id === 'application-form';
    if (greenhouse) {
      if (el.id === 'resume' && el.type === 'file' && label === 'Attach') label = 'Resume/CV';
      if (el.id === 'cover_letter_text' && el.type === 'textarea' && label === 'Enter manually') label = 'Cover letter';
    }
    if (rippling) {
      const aria = document.getElementById(el.getAttribute('aria-labelledby'))?.innerText;
      label = uploadLabel(el) || aria?.trim().replace(/\s*\*$/, '') || label;
    }
    const normalized = label.toLowerCase();
    const rule = Object.hasOwn(rules, normalized) && rules[normalized];
    let key = null;
    if (!el.value && el.getAttribute('role') !== 'combobox') {
      if (rule && rule[1].split(' ').includes(el.type)) key = rule[0];
      if (greenhouse && normalized === 'website' && ['text', 'url'].includes(el.type)) key = 'portfolio';
      if (rippling) {
        // The phone country selector and location autocomplete require manual selection.
        if (key === 'phone') key = null;
        if (el.type === 'file' && label === 'Cover letter') key = 'letterFile';
        if (el.type === 'text' && normalized === 'linkedin link' && el.dataset.input === 'linkedin_link') key = 'linkedin';
        if (el.type === 'text' && normalized === 'website link' && el.dataset.input === 'website_link') key = 'portfolio';
      }
      if (['textarea', 'text'].includes(el.type) && normalized.length <= 220 &&
          /^(please )?(describe|outline|explain|tell us about) your (experience|work) /.test(normalized)) {
        key = `answer:${normalized}`;
      }
    }
    // Greenhouse renders the country selector beside the phone widget, not inside it.
    const country = greenhouse && key === 'phone' && el.closest('.phone-input')?.querySelector('.phone-input__country');
    const dial = country ? country.querySelector('.select__single-value')
      : key === 'phone' ? el.closest('.iti')?.querySelector('.iti__selected-dial-code') : null;
    const dialCode = dial?.getClientRects().length ? dial.innerText.trim() : '';
    if (country && !dialCode) {
      key = null;
      label += ' (select Country first, then reopen the extension)';
    }
    const options = el.type === 'select-one' && key ? Array.from(el.options)
      .filter(o => !o.disabled && o.text.trim() === o.value && ['Video', 'Phone'].includes(o.value))
      .map(o => o.value).join('|') : '';
    const accept = el.type === 'file' ? el.accept.toLowerCase().trim() : '';
    const formats = key === 'letterFile'
      ? ['.docx', 'application/vnd.openxmlformats-officedocument.wordprocessingml.document']
      : ['.pdf', 'application/pdf'];
    const incompatible = !!(key && accept && !accept.split(',').some(token =>
      [...formats, '*/*', 'application/*'].includes(token.trim())));
    if (incompatible) key = null;
    const existing = el.matches('input[type=checkbox],input[type=radio]') ? el.checked : !!el.value;
    return {label: label.slice(0, 250), type: el.type, key, options, dialCode, accept, incompatible, existing, step,
      required: el.required || el.getAttribute('aria-required') === 'true', limit: el.maxLength ?? -1};
  });
  for (const key of new Set(plan.map(row => row.key).filter(Boolean))) {
    const matching = plan.filter(row => row.key === key);
    if (matching.length > 1) matching.forEach(row => { row.key = null; });
  }
  if (!approved) return {plan};
  // Chromium reorders object keys and drops null properties across the extension boundary.
  if (plan.length !== approved.plan.length || plan.some((row, i) =>
    Object.keys(row).some(key => row[key] !== (approved.plan[i]?.[key] ?? null)))) {
    return {error: 'Fields changed. Inspect again.'};
  }
  const filled = [];
  const written = new Map();
  // Phone widgets insert punctuation as you type. Keep the plus sign and every digit significant.
  const phone = text => text.replace(/[\s().-]/g, '');
  function verify() {
    const current = inspectOrFill(url, null, true);
    if (current.error) return current;
    for (const [index, expected] of written) {
      const el = controls[index];
      if (el.type === 'file') {
        if (!el.isConnected || el.files.length !== 1 || el.files[0] !== expected)
          return {error: 'Could not verify the attachment. Check the upload before retrying.'};
      } else if (!el.isConnected || (el.value !== expected &&
          !(plan[index].key === 'phone' && phone(el.value) === phone(expected))) || !el.validity.valid) {
        return {error: 'A filled answer changed or failed validation. Review it manually before continuing.'};
      }
    }
    // Rippling removes its empty upload control during parsing. Never continue
    // through that change to another field without a fresh inspection.
    if (current.plan.length !== plan.length || current.plan.some((row, i) =>
        row.step !== plan[i].step || (!written.has(i) && Object.keys(row).some(key => row[key] !== plan[i][key]))))
      return {error: 'Fields changed during prefill. Check entries and uploads, then inspect again.'};
  }
  // Upload last: file selection can trigger a re-render or immediate autosave.
  const rank = field => field.key === 'file' ? 2 : field.type === 'file' ? 1 : 0;
  const ordered = Array.from(plan.entries()).sort((a, b) => rank(a[1]) - rank(b[1]));
  for (const [index, field] of ordered) {
    const el = controls[index];
    const raw = field.key && approved.values[field.key];
    if (!raw) continue;
    if (processing()) return {error: 'The portal started processing. Verify existing entries and recheck before continuing.'};
    // Textarea.value always uses LF, even when the saved HTML form used CRLF.
    const value = field.type === 'textarea' ? raw.replace(/\r\n?/g, '\n') : raw;
    if (!el.isConnected || location.href !== url || el.value || el.disabled || el.readOnly || !visible(el) ||
        (field.limit >= 0 && value.length > field.limit)) {
      return {error: 'Form changed during prefill. Check the fields already filled.'};
    }
    const filename = field.key === 'letterFile' ? 'cover-letter.docx' : approved.filename;
    if (field.type === 'file') {
      if (rippling && uploadLabel(el) !== field.label) return {error: 'Upload changed. Check the attachments.'};
      const transfer = new DataTransfer();
      const bytes = Uint8Array.from(atob(value), char => char.charCodeAt(0));
      const type = field.key === 'letterFile' ? 'application/vnd.openxmlformats-officedocument.wordprocessingml.document' : 'application/pdf';
      const file = new File([bytes], filename, {type});
      transfer.items.add(file);
      el.files = transfer.files;
      written.set(index, file);
    } else if (el.type === 'select-one') {
      if (!field.options.split('|').includes(value)) return {error: 'Check the interview format manually.'};
      el.value = value;
    } else {
      const prototype = el.type === 'textarea' ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
      Object.getOwnPropertyDescriptor(prototype, 'value').set.call(el, value);
    }
    if (field.type !== 'file') written.set(index, value);
    el.dispatchEvent(new Event('input', {bubbles: true}));
    el.dispatchEvent(new Event('change', {bubbles: true}));
    const problem = verify();
    if (problem) return problem;
    filled.push(field.label);
  }
  // Many portals respond after dispatching change. Wait for a quiet period,
  // but never interpret file selection or a disappearing spinner as a receipt.
  const upload = [...written.keys()].some(i => plan[i].type === 'file');
  return (async () => {
    const start = performance.now();
    let quiet = start;
    while (performance.now() - start < 6000) {
      await new Promise(resolve => setTimeout(resolve, 200));
      const problem = verify();
      if (problem) return problem;
      if (processing()) quiet = performance.now();
      else if (performance.now() - quiet >= (upload ? 1200 : 350)) return {filled};
    }
    return {error: 'Upload or validation is still pending. Check the portal before retrying.'};
  })();
}
