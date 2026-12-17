// Runs only on a form tab explicitly inspected by the user. No page text leaves it.
function watchConfirmation(target, expires) {
  if (window.top !== window || Date.now() >= expires) return false;
  const expected = new URL(target);
  const path = expected.pathname.replace(/\/$/, '');
  const root = expected.hostname === 'jobs.lever.co' ? path.replace(/\/apply$/, '') : path;
  function detect() {
    const current = location.pathname.replace(/\/$/, '');
    const allowed = [path, root, `${root}/confirmation`, `${root}/thanks`, `${root}/thank-you`];
    if (expected.hostname.endsWith('.greenhouse.io')) allowed.push(`/${path.split('/')[1]}/confirmation`);
    if (expected.origin !== location.origin || !allowed.includes(current)) return false;
    if (Array.from(document.querySelectorAll('form input[type=file],form button[type=submit]'))
        .some(el => el.getClientRects().length && (el.type === 'file' || /submit application/i.test(el.innerText)))) return false;
    return Array.from(document.querySelectorAll('h1,h2,h3,[role=heading],[role=status],main p,.confirmation'))
      .some(el => el.getClientRects().length && getComputedStyle(el).visibility === 'visible' &&
        /^(?:thank(?:s| you) for (?:applying|your application)|(?:your )?application (?:has been |was )?(?:successfully )?(?:submitted|received)|we(?:’ve|'ve| have) received your application)\b/i.test(el.innerText.trim()));
  }
  if (detect()) return true;
  if (globalThis.jobsearchObserver) globalThis.jobsearchObserver.disconnect();
  const observer = new MutationObserver(() => {
    if (Date.now() >= expires) return observer.disconnect();
    if (detect()) {
      observer.disconnect();
      chrome.runtime.sendMessage({type: 'confirmation', expires});
    }
  });
  globalThis.jobsearchObserver = observer;
  observer.observe(document.documentElement, {subtree: true, childList: true, characterData: true});
  setTimeout(() => observer.disconnect(), expires - Date.now());
  return false;
}

// Keep matching local. Return only a status code or a reason to review manually.
function dashboardStatus(job) {
  const detail = location.pathname.match(/^\/applications\/(\d{1,20})\/?$/);
  if (!['https://my.greenhouse.io', 'https://my.greenhouse.com'].includes(location.origin) ||
      (!detail && !/^\/(?:dashboard|applications)\/?$/.test(location.pathname))) return {reason: 'page'};
  if (detail && job.applicationId && detail[1] !== job.applicationId) return {reason: 'different'};
  const norm = s => s.toLowerCase().trim().replace(/[‐–—]/g, '-').replace(/\s+/g, ' ');
  if (!job.company || !job.title) return {reason: 'missing'};
  const company = norm(job.company), title = norm(job.title);
  const visible = el => el.getClientRects().length && getComputedStyle(el).visibility === 'visible';
  const statuses = new Map([
    ['active', 'active'], ['inactive', 'inactive'], ['in process', 'in_process'],
    ['not sharing updates', 'not_shared'],
    ['resume screening', 'resume_screening'], ['résumé screening', 'resume_screening'],
    ['applied', 'submitted'], ['application submitted', 'submitted'], ['submitted', 'submitted'],
    ['application received', 'submitted'], ['in review', 'review'], ['under review', 'review'],
    ['interview', 'interview'], ['interviewing', 'interview'], ['offer', 'offer'],
    ['not selected', 'rejected'], ['rejected', 'rejected'], ['withdrawn', 'withdrawn'],
  ]);
  const group = text => norm(text).match(/^(active|inactive)(?: applications?)?(?:\s*\(?\d+\)?)?$/)?.[1];
  const rows = 'article,li,tr,[role=row],[role=listitem],[data-testid="application-card"],.application-card';
  const lines = el => el.innerText.split(/[\n\t]/).map(norm).filter(Boolean);
  const labels = el => {
    const names = new Set(lines(el));
    for (const child of el.querySelectorAll('h1,h2,h3,h4,h5,h6,span,p,a,strong,[role=heading],[role=status]')) {
      if (visible(child)) names.add(norm(child.innerText));
    }
    return names;
  };
  const readStatus = el => {
    const names = labels(el);
    for (const node of el.querySelectorAll('[aria-label],[role=status],dt,dd')) {
      if (!visible(node) || node.closest('button,[role=button],nav,[role=menu]')) continue;
      names.add(norm(node.getAttribute('aria-label') || node.innerText));
    }
    // A dated "Applied" event and the process timeline are not the current stage.
    // Prefer the explicitly labelled value even when the label and value wrap.
    const marker = /^current stage\b\s*[:·-]?\s*/;
    const current = new Set();
    const parts = lines(el);
    let labelled = false;
    for (const node of el.querySelectorAll('span,strong,dt,div,p,h2,h3,h4,label')) {
      if (!visible(node) || !/^current stage\s*[:·-]?$/.test(norm(node.innerText))) continue;
      labelled = true;
      const next = node.nextElementSibling;
      if (next && visible(next)) {
        const value = norm(next.innerText);
        if (statuses.has(value)) current.add(statuses.get(value));
      }
    }
    for (const [index, line] of parts.entries()) {
      if (!marker.test(line)) continue;
      labelled = true;
      const value = line.replace(marker, '') || parts[index + 1];
      if (statuses.has(value)) current.add(statuses.get(value));
    }
    for (const name of names) {
      if (!marker.test(name)) continue;
      labelled = true;
      const value = name.replace(marker, '');
      if (statuses.has(value)) current.add(statuses.get(value));
    }
    if (current.size > 1) return {reason: 'conflict'};
    if (current.size === 1) return {status: [...current][0]};
    if (labelled) return {reason: 'unknownStage'};
    const values = new Set([...names].map(line =>
      statuses.get(line.replace(/^(?:application )?status:?\s+/, ''))).filter(Boolean));
    if (values.size > 1) return {reason: 'conflict'};
    if (values.size === 1) return {status: [...values][0]};
    return {reason: 'status'};
  };
  if (detail) {
    const main = document.querySelector('main,[role=main]') || document.body;
    if (!job.applicationId) {
      const names = labels(main);
      if (!names.has(company) || !names.has(title)) return {reason: 'missing'};
    }
    return readStatus(main);
  }
  const cards = [];
  for (const el of document.querySelectorAll(`${rows},a,button,div,section`)) {
    if (!visible(el) || !norm(el.textContent).includes(company) || el.querySelector(rows)) continue;
    const parts = lines(el);
    if (parts.length > 30) continue;
    const names = labels(el);
    if (!names.has(company) || !names.has(title)) continue;
    cards.push(el);
  }
  const matches = cards.filter(el => !cards.some(other => other !== el && el.contains(other)));
  if (matches.length !== 1) return {reason: matches.length ? 'multiple' : 'missing'};
  const card = matches[0];
  // Stop at the enclosing row. Never use a neighbouring application's status.
  const row = card.closest(rows) || card.closest('a[href*="/applications/"]') || card;
  const link = row.matches('a') ? row : row.querySelector('a[href*="/applications/"]');
  const linkedId = link?.pathname.match(/^\/applications\/(\d+)\/?$/)?.[1];
  if (job.applicationId && linkedId && linkedId !== job.applicationId) return {reason: 'different'};
  if (lines(row).filter(line => line === title).length > 1) return {reason: 'multiple'};
  const result = readStatus(row);
  if (result.reason !== 'status') return result;
  // Some employers show only an Active/Inactive group, not a stage on each row.
  for (let el = row; el && el !== document.body; el = el.parentElement) {
    const header = el.previousElementSibling;
    if (header && visible(header)) {
      const selected = '[aria-selected=true],[aria-pressed=true],[role=tab][data-state=active]';
      const selector = `h1,h2,h3,h4,h5,h6,[role=heading],${selected}`;
      const headings = header.matches(selector) ? [header] : Array.from(header.querySelectorAll(selector));
      const groups = new Set(headings.filter(visible).map(h => group(h.innerText)).filter(Boolean));
      if (groups.size === 1) return {status: [...groups][0]};
      if (groups.size > 1) return {reason: 'conflict'};
    }
    if (el.matches('[role=tabpanel],section')) {
      const label = document.getElementById(el.getAttribute('aria-labelledby') || '');
      const status = group(el.getAttribute('aria-label') || label?.innerText || '');
      if (status) return {status};
    }
  }
  return {reason: 'status'};
}
