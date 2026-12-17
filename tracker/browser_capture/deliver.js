// Injected into the top frame after navigation. Recheck before touching the DOM.
async function deliver(expected) {
  if (location.href !== expected) return;
  const statusLabel = document.querySelector("#extension-status");
  if (statusLabel) {
    statusLabel.textContent = `Installed and enabled on this page (v${chrome.runtime.getManifest().version}).`;
  }
  const token = new URL(expected).searchParams.get("capture");
  const form = document.querySelector("#posting-details");
  if (!form || !token || token === "unreadable") return;
  const posting = await chrome.runtime.sendMessage({token});
  if (location.href !== expected) return;
  if (!posting) {
    document.querySelector("#capture-status").textContent = "Capture expired. Click the extension again on the LinkedIn job.";
    return;
  }
  for (const [key, value] of Object.entries(posting)) form.elements.namedItem(key).value = value;
  form.requestSubmit(form.querySelector("button"));
}
