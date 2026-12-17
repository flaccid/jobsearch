(() => {
  const menu = document.getElementById('account-menu');
  const install = document.getElementById('install-app');
  let installPrompt;
  window.addEventListener('beforeinstallprompt', event => {
    event.preventDefault();
    installPrompt = event;
    install.hidden = false;
  });
  function clearPrompt() {
    installPrompt = null;
    install.hidden = true;
  }
  window.addEventListener('appinstalled', clearPrompt);
  install.addEventListener('click', () => {
    if (!installPrompt) return;
    installPrompt.prompt();
    clearPrompt();
    menu.open = false;
  });
  function dismiss(event) {
    if (menu.open && !menu.contains(event.target)) menu.open = false;
  }
  document.addEventListener('click', dismiss);
  document.addEventListener('focusin', dismiss);
  document.addEventListener('keydown', event => {
    if (menu.open && event.key === 'Escape') {
      menu.open = false;
      menu.querySelector('summary').focus();
    }
  });
})();
