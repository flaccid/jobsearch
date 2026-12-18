importScripts("config.js", "deliver.js");
const qualifyPath = "/tracker/opportunity/qualify/";

async function destination() {
  const [origin] = await workbenches();
  if (await chrome.permissions.contains(hostAccess(origin))) return origin + qualifyPath;
}

// Only tabs with host access expose their URL. Never inject on another port or path.
chrome.tabs.onUpdated.addListener((tabId, change, tab) => {
  if (change.status !== "complete" || !tab.url || new URL(tab.url).pathname !== qualifyPath) return;
  destination().then(qualify => {
    const url = new URL(tab.url);
    if (url.origin + url.pathname !== qualify) return;
    return chrome.scripting.executeScript({target: {tabId}, func: deliver, args: [tab.url]});
  }).catch(() => {}); // The tab may have closed or lost site access.
});

// Runs only when the user clicks the extension on a LinkedIn job detail tab.
async function readPosting() {
  const directId = () => location.pathname.match(/^\/jobs\/view\/(?:[^/]+-)?(\d+)\/?$/)?.[1];
  const selectedId = () => location.pathname.startsWith("/jobs/") && new URL(location.href).searchParams.get("currentJobId");
  const id = directId() || selectedId();
  if (!id || !/^\d+$/.test(id)) return null;
  // In split view never read the list of other jobs as this posting.
  const root = directId() ? document : [...document.querySelectorAll(
    ".jobs-search__job-details--container, .jobs-search__job-details, .jobs-details"
  )].find(node => node.getClientRects().length && node.querySelector(`a[href*="/jobs/view/${id}/"], a[href$="/jobs/view/${id}"]`));
  if (!root) return null;
  const selection = window.getSelection();
  const selectedText = selection && root.contains(selection.anchorNode) && root.contains(selection.focusNode)
    ? selection.toString().trim() : "";
  const text = (selectors, accept = () => true) => {
    for (const selector of selectors.split(",")) {
      for (const node of root.querySelectorAll(selector)) {
        const value = node.getClientRects().length && node.innerText?.trim();
        if (value && accept(value)) return value;
      }
    }
    return "";
  };
  function isTitle(value) {
    // Reject a compensation pill, not titles containing a company valuation.
    return value.length <= 300 && /[a-z]/i.test(value) &&
      !/^(?:[$£€A\s]*\d[\d.,]*\s*[km]?\s*(?:AUD|USD|GBP|EUR|CAD|\/\s*(?:yr|year|hr|hour))|(?:salary|pay range)\s*:)/i.test(value) &&
      !/^(?:jobs?|linkedin|job search|remote|full[- ]time|about the job|apply|easy apply)$/i.test(value);
  }
  const jobHeading = ".job-details-jobs-unified-top-card__job-title, .top-card-layout__title, main h1, [role=heading][aria-level='1'], h1";
  const jobLink = `a[href*="/jobs/view/${id}/"], a[href$="/jobs/view/${id}"]`;
  let title, description;
  for (let attempt = 0; attempt < 9; attempt++) {
    title = text(jobHeading, isTitle);
    if (!title && directId() && document.title.includes(" | ")) {
      const candidate = document.title.split(" | ")[0].replace(/^\(\d+\)\s*/, "").trim();
      if (isTitle(candidate)) title = candidate;
    }
    if (!title) title = text(jobLink, isTitle);
    description = text("#job-details, .jobs-description__content, .show-more-less-html__markup, .jobs-box__html-content");
    if (!description) {
      const heading = [...root.querySelectorAll("h2, h3, [role=heading], strong, p")]
        .find(node => node.innerText?.trim().toLowerCase() === "about the job");
      const section = heading?.closest("section, article");
      if (section && section.innerText.length > 100 && !section.querySelector("h1")) {
        description = section.innerText.trim();
      } else {
        const details = heading?.nextElementSibling?.innerText?.trim();
        if (details?.length > 100) description = details;
      }
    }
    if (!description && selectedText.length >= 40) description = selectedText;
    if (title && description) break;
    if (attempt < 8) await new Promise(resolve => setTimeout(resolve, 250));
  }
  const company = text(".job-details-jobs-unified-top-card__company-name, .topcard__org-name-link");
  let locationText = text(".job-details-jobs-unified-top-card__primary-description-container, .topcard__flavor--bullet");
  if (!description || !title) return null;
  // LinkedIn also renders preferences as separate pills without its former
  // preference container. Read exact labels in this posting's header only.
  const heading = [...root.querySelectorAll(`${jobHeading}, ${jobLink}, main h2, main p, main span`)]
    .find(node => node.getClientRects().length && node.innerText.trim() === title);
  const main = root === document ? heading?.closest("main, [role=main]") || document.querySelector("main") : root;
  const boundary = main?.querySelector("#job-details, .jobs-description__content, .show-more-less-html__markup") ||
    [...(main?.querySelectorAll("h2,h3,[role=heading]") || [])].find(node => node.innerText.trim().toLowerCase() === "about the job");
  if (!locationText && main) {
    // LinkedIn also renders the location as plain text immediately below the
    // title. Restrict the search to short header lines, not the job body.
    const lines = main.innerText.split("\n").map(line => line.trim()).filter(Boolean);
    const start = lines.indexOf(title);
    if (start >= 0) {
      for (const line of lines.slice(start + 1, start + 9)) {
        if (/^(about the job|apply|easy apply|save)$/i.test(line)) break;
        const parts = line.split(/[·•]/).map(part => part.trim());
        locationText = parts.find(part => part.length <= 100 &&
          /^(?:[\p{L} .'-]+,\s*)*(?:Australia|Australia\s*\((?:Remote|Hybrid|On-site)\))$/iu.test(part)) || "";
        if (locationText) break;
      }
    }
  }
  const pay = new Set();
  function readLabels() {
    const labels = new Set();
    function collect(node) {
      if (!node.getClientRects().length) return;
      for (const line of node.innerText.split(/\n|[·•]/)) {
        const value = line.trim().toLowerCase();
        if (value.length <= 150 && /[$£€]|\b(?:aud|usd|eur|gbp|cad|nzd)\b/i.test(value) && /\d/.test(value)) {
          pay.add(line.trim());
        }
        if (/^(remote|hybrid|on[- ]site|full[- ]time|part[- ]time|contract|temporary|internship|permanent)$/.test(value)) labels.add(value);
      }
    }
    for (const node of root.querySelectorAll(".job-details-fit-level-preferences, .jobs-unified-top-card__workplace-type, .description__job-criteria-item .description__job-criteria-text, .top-card-layout, .job-details-jobs-unified-top-card__container--two-pane")) collect(node);
    if (main && heading && boundary) {
      for (const node of main.querySelectorAll("button, [role=button], span, li, p, div")) {
        if ((!node.children.length || node.matches("button, [role=button]")) &&
            !node.closest("aside, nav, [role=complementary]") && !node.contains(boundary) &&
            (heading.compareDocumentPosition(node) & Node.DOCUMENT_POSITION_FOLLOWING) &&
            (node.compareDocumentPosition(boundary) & Node.DOCUMENT_POSITION_FOLLOWING)) collect(node);
      }
    }
    return [...labels];
  }
  let labels = readLabels();
  if (!labels.length) {
    await new Promise(resolve => setTimeout(resolve, 400));
    labels = readLabels();
  }
  if ((directId() || selectedId()) !== id || (root !== document && !root.isConnected)) return null;
  const workplace = labels.filter(label => /^(remote|hybrid|on[- ]site)$/.test(label));
  const arrangement = workplace.some(label => label !== "remote") ? "Hybrid work arrangement" :
    workplace.includes("remote") ? "Fully remote" : "";
  return {url: `https://www.linkedin.com/jobs/view/${id}/`, title, company,
    job_type: labels.filter(label => !workplace.includes(label)).join(", "),
    location: locationText.slice(0, 500), description: [
      arrangement ? `LinkedIn workplace: ${workplace.join(", ")} (${arrangement}).` : "",
      ...[...pay].filter(line => line !== title), description
    ].filter(Boolean).join("\n")};
}

// Click-granted tab only. Never pair a search result card with another ad's text.
async function readSeekPosting(id, expected) {
  const direct = location.pathname.match(/^\/job\/(\d+)\/?$/)?.[1] === id;
  const url = `https://www.seek.com.au/job/${id}`;
  for (let attempt = 0; attempt < 9; attempt++) {
    if (location.href !== expected) return null;
    const root = direct ? document : [...document.querySelectorAll(`[data-job-id="${id}"]`)]
      .find(node => node.getClientRects().length && node.querySelector('[data-automation="jobAdDetails"]'));
    if (!root) return null;
    function text(...selectors) {
      for (const selector of selectors) {
        for (const node of root.querySelectorAll(selector)) {
          if (node.getClientRects().length && node.innerText?.trim()) return node.innerText.trim();
        }
      }
      return "";
    }
    const title = text('[data-automation="job-detail-title"]', "main h1", "h1");
    const company = text('[data-automation="advertiser-name"]', '[data-automation="job-detail-company-name"]');
    const locationText = text('[data-automation="job-detail-location"]');
    const jobType = text('[data-automation="job-detail-work-type"]');
    const salary = text('[data-automation="job-detail-salary"]');
    const selection = window.getSelection();
    const selected = selection && root.contains(selection.anchorNode) && root.contains(selection.focusNode)
      ? selection.toString().trim() : "";
    const body = text('[data-automation="jobAdDetails"]', '[data-automation="job-detail-description"]')
      || (selected.length >= 40 ? selected : "");
    if ((title && body) || attempt === 8) {
      return {url, title, company, location: locationText, job_type: jobType,
        description: body ? [salary, body].filter(Boolean).join("\n") : ""};
    }
    await new Promise(resolve => setTimeout(resolve, 250));
  }
}

chrome.action.onClicked.addListener(async (tab) => {
  const qualify = await destination().catch(() => null);
  if (!qualify) return chrome.runtime.openOptionsPage();
  const url = new URL(tab.url || qualify);
  const seek = ["www.seek.com.au", "seek.com.au", "au.seek.com"].includes(url.hostname);
  if ((!seek && !["www.linkedin.com", "au.linkedin.com", "linkedin.com"].includes(url.hostname)) || url.protocol !== "https:") {
    await chrome.tabs.create({url: qualify});
    return;
  }
  const seekId = url.pathname.match(/^\/job\/(\d+)\/?$/)?.[1] || url.searchParams.get("jobId");
  if (seek && !/^\d{1,20}$/.test(seekId)) {
    return chrome.tabs.create({url: qualify + "?capture=unreadable"});
  }
  let posting;
  try {
    const [frame] = await chrome.scripting.executeScript({target: {tabId: tab.id},
      ...(seek ? {func: readSeekPosting, args: [seekId, tab.url]} : {func: readPosting})});
    posting = frame.result;
  } catch { /* The tab may have navigated before the click was handled. */ }
  if (seek && !posting) posting = {url: `https://www.seek.com.au/job/${seekId}`};
  if (!posting) {
    const id = url.pathname.match(/^\/jobs\/view\/(?:[^/]+-)?(\d+)\/?$/)?.[1]
      || (url.pathname.startsWith("/jobs/") && url.searchParams.get("currentJobId"));
    if (id && /^\d+$/.test(id)) {
      await chrome.tabs.create({url: qualify + "?linkedin_job=" + id});
    } else {
      await chrome.tabs.create({url: qualify + "?capture=unreadable"});
    }
    return;
  }
  const token = crypto.randomUUID();
  // Ephemeral extension storage, not URL parameters or browser sync storage.
  const now = Date.now();
  const entries = await chrome.storage.session.get(null);
  await chrome.storage.session.remove(Object.keys(entries).filter(key => entries[key].expires <= now));
  await chrome.storage.session.set({[token]: {posting, qualify, expires: now + 600000}});
  await chrome.tabs.create({url: qualify + "?capture=" + token});
});

chrome.runtime.onMessage.addListener((message, sender, reply) => {
  if (sender.frameId !== 0 || !sender.tab || !/^[a-f0-9-]{36}$/.test(message?.token)) return;
  destination().then(async qualify => {
    if (!qualify || sender.url !== qualify + "?capture=" + message.token) return reply(null);
    const entries = await chrome.storage.session.get(message.token);
    const entry = entries[message.token];
    await chrome.storage.session.remove(message.token);
    reply(entry?.qualify === qualify && entry.expires > Date.now() ? entry.posting : null);
  }).catch(() => reply(null));
  return true;
});
