const statusLabel = document.querySelector("#extension-status");
if (statusLabel) {
  statusLabel.textContent = `Installed and enabled on this page (v${chrome.runtime.getManifest().version}).`;
}

const token = new URL(location.href).searchParams.get("capture");
const form = document.querySelector("#posting-details");
if (form && token && token !== "unreadable") {
  chrome.runtime.sendMessage({token}).then(posting => {
    if (!posting) {
      document.querySelector("#capture-status").textContent = "Capture expired. Click the extension again on the LinkedIn job.";
      return;
    }
    for (const [key, value] of Object.entries(posting)) form.elements.namedItem(key).value = value;
    form.requestSubmit(form.querySelector("button"));
  });
}
