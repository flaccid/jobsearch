importScripts('signals.js');

async function check(tabId, signal) {
  const key = `watch:${tabId}`;
  const watch = (await chrome.storage.session.get(key))[key];
  if (!watch) return;
  if (watch.expires <= Date.now()) {
    await chrome.action.setBadgeText({tabId, text: ''});
    return chrome.storage.session.remove(key);
  }
  if (watch.detected) return;
  if (!signal) {
    // activeTab is revoked on cross-origin navigation. Never request more access.
    const tab = await chrome.tabs.get(tabId);
    if (!tab.url || new URL(tab.url).origin !== new URL(watch.url).origin) return;
    const [frame] = await chrome.scripting.executeScript({
      target: {tabId}, func: watchConfirmation, args: [watch.url, watch.expires],
    });
    if (!frame.result) return;
  } else if (signal !== watch.expires) return;
  if ((await chrome.storage.session.get(key))[key]?.expires !== watch.expires) return;
  await chrome.storage.session.set({[key]: {...watch, detected: true}});
  await chrome.action.setBadgeText({tabId, text: '✓'});
  await chrome.action.setTitle({tabId, title: 'Possible submission — review in Jobsearch'});
}

chrome.runtime.onMessage.addListener((message, sender) => {
  if (message.type === 'confirmation' && sender.tab && sender.frameId === 0) {
    check(sender.tab.id, message.expires).catch(() => {});
  }
});
chrome.tabs.onUpdated.addListener((id, change) => {
  if (change.status === 'complete') check(id).catch(() => {});
});
chrome.tabs.onRemoved.addListener(id => chrome.storage.session.remove(`watch:${id}`));
