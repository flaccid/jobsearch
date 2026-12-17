// Packaged independently in both unpacked extensions.
const qualifier = !!chrome.runtime.getManifest().optional_host_permissions;
const defaults = ['http://127.0.0.1:8732'];
if (!qualifier) defaults.push('http://127.0.0.1:8731');

function trustedOrigin(value) {
  const text = value.trim();
  const error = new Error('Enter a trusted HTTPS origin or local HTTP origin without a path, credentials, query or fragment.');
  if (!/^https?:\/\/[a-z0-9.-]+(:\d+)?\/?$/i.test(text)) throw error;
  let url;
  try { url = new URL(text); } catch { throw error; }
  if (url.protocol === 'http:' && !['127.0.0.1', 'localhost'].includes(url.hostname)) throw error;
  return url.origin;
}

async function workbenches() {
  const {origin} = await chrome.storage.local.get('origin');
  return origin === undefined ? defaults : [trustedOrigin(origin)];
}

// Chromium match patterns grant all ports. Always check the exact origin separately.
function hostAccess(origin) {
  const url = new URL(origin);
  return {origins: [`${url.protocol}//${url.hostname}/*`]};
}

async function configure() {
  const input = document.querySelector('#origin');
  const status = document.querySelector('#status');
  const buttons = document.querySelectorAll('button');
  document.querySelector('h1').textContent = chrome.runtime.getManifest().name;
  document.querySelector('#defaults').textContent = `Defaults: ${defaults.join(', ')}. Saving replaces the defaults and clears staged data.`;
  input.value = (await chrome.storage.local.get('origin')).origin ?? defaults[0];
  if (qualifier && !await chrome.permissions.contains(hostAccess(input.value)))
    status.textContent = 'Site access missing. Save to request access, then reload the workbench.';
  buttons.forEach(button => button.disabled = false);
  document.querySelector('form').onsubmit = event => {
    event.preventDefault();
    save(false);
  };
  document.querySelector('#reset').onclick = () => save(true);

  async function save(reset) {
    buttons.forEach(button => button.disabled = true);
    try {
      const origin = reset ? defaults[0] : trustedOrigin(input.value);
      if (qualifier && !await chrome.permissions.request(hostAccess(origin)))
        throw new Error('Access denied. Allow this site in extension settings and try again.');
      const previous = (await chrome.storage.local.get('origin')).origin;
      await chrome.storage.session.clear();
      if (reset) await chrome.storage.local.remove('origin');
      else await chrome.storage.local.set({origin});
      input.value = origin;
      status.textContent = 'Saved. Reload the workbench tab.';
      if (qualifier && previous) {
        const old = hostAccess(previous);
        if (old.origins[0] !== hostAccess(origin).origins[0] && old.origins[0] !== hostAccess(defaults[0]).origins[0])
          await chrome.permissions.remove(old);
      }
    } catch (error) {
      status.textContent = error.message;
    } finally {
      buttons.forEach(button => button.disabled = false);
    }
  }
}

if (typeof document !== 'undefined' && location.pathname === '/options.html') configure();
