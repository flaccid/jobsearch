// The extension sets this label from its isolated content script, including
// older versions already installed in users' browsers.
document.getElementById("qualify-url")?.addEventListener("submit", event => {
  const status = document.getElementById("extension-status");
  if (status?.textContent.includes("Installed and enabled")) {
    event.currentTarget.elements.browser_capture.value = "enabled";
  }
});
