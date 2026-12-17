// An isolated form adapter. No cross-origin access, form submission or persistent state.
(() => {
  const $ = selector => document.querySelector(selector);
  const portal = $('#practice-portal');
  const status = $('#practice-status');
  const prefill = $('#prefill');
  const simulate = $('#simulate');
  const verify = $('#verify');
  const interview = $('#interview-format');
  let receipt = '';
  let revision = 0;
  const fields = new Map([
    ['Full name', '#practice-name'],
    ['Cover letter', '#id_letter'],
    ['Describe your experience with Terraform and AWS.', '#id_answers'],
    ['Résumé or CV', '#practice-document'],
  ]);
  const preference = $('#practice-interview');
  if (preference && ['Video', 'Phone'].includes(preference.value)) {
    fields.set('Preferred interview format', '#practice-interview');
  }

  function inspect() {
    const controls = portal.querySelectorAll('input,textarea,select');
    return Array.from(controls).filter(el => !el.disabled && el.getClientRects().length).map(el => {
      const label = Array.from(el.labels[0].childNodes)
        .filter(node => node.nodeType === Node.TEXT_NODE)
        .map(node => node.textContent).join(' ').trim().replace(/\s*\*$/, '');
      const source = fields.get(label);
      const existing = el.type === 'checkbox' ? el.checked : el.value;
      const reason = existing ? 'already filled' : !source || !$(source).value.trim() ? 'answer manually'
        : el.maxLength > 0 && $(source).value.length > el.maxLength ? 'over character limit' : '';
      return {el, label, source, reason};
    });
  }

  function invalidate() {
    revision++;
    prefill.disabled = true;
    $('#mapping').replaceChildren();
    $('#practice-portal input[type=checkbox]').checked = false;
    status.textContent = '';
  }

  $('#practice-source').addEventListener('input', () => {
    invalidate();
    portal.querySelectorAll('[data-auto]').forEach(el => { el.value = ''; });
  });
  portal.addEventListener('input', event => {
    if (event.target.type === 'checkbox') return;
    delete event.target.dataset.auto;
    invalidate();
    const other = interview.value === 'Other';
    $('#additional').hidden = !other;
    $('#additional input').disabled = !other;
  });
  $('#inspect').onclick = () => {
    const plan = inspect();
    $('#mapping').replaceChildren(...plan.map(({label, reason, el, source}) => {
      const row = document.createElement('li');
      row.textContent = `${label}${el.required ? ' *' : ''}: ${reason || (el.type === 'file'
        ? $(source).selectedOptions[0].text : $(source).value)}`;
      return row;
    }));
    prefill.disabled = !plan.some(field => !field.reason);
  };

  async function attachment() {
    const option = $('#practice-document').selectedOptions[0];
    if (!option.dataset.file) return new File([`Sample ${option.text}`], `${option.value}.txt`, {type: 'text/plain'});
    const response = await fetch(option.dataset.file, {mode: 'same-origin', redirect: 'error'});
    if (!response.ok || response.headers.get('Content-Type') !== 'application/pdf') throw new Error();
    return new File([await response.blob()], `${option.value}.pdf`, {type: 'application/pdf'});
  }

  prefill.onclick = async () => {
    prefill.disabled = true;
    const current = revision;
    const plan = inspect().filter(field => !field.reason);
    try {
      const file = plan.some(field => field.el.type === 'file') ? await attachment() : null;
      if (current !== revision || receipt) return;
      for (const {el, source} of plan) {
        if (el.type === 'file') {
          const transfer = new DataTransfer();
          transfer.items.add(file);
          el.files = transfer.files;
        } else {
          el.value = $(source).value;
        }
        el.dataset.auto = 'true';
      }
      invalidate();
      status.textContent = 'Practice fields filled. Review the actual values and complete the remaining questions.';
    } catch {
      status.textContent = 'Attachment unavailable. Check your session and try again.';
    }
  };

  function confirmReceipt() {
    status.textContent = `Practice complete · ${receipt}. Nothing sent.`;
    verify.hidden = true;
  }
  simulate.onclick = () => {
    if (receipt || !inspect().every(({el}) => el.reportValidity())) return;
    const file = portal.querySelector('input[type=file]');
    if (!file.files[0].name.toLowerCase().endsWith(file.accept)) {
      status.textContent = `Choose a ${file.accept} attachment.`;
      return;
    }
    receipt = 'DEMO-001';
    portal.disabled = simulate.disabled = prefill.disabled = $('#inspect').disabled = true;
    document.querySelectorAll('#practice-source :is(input,textarea,select), #suggest :is(button,input,textarea,select), #suggest-result :is(button,textarea,select)')
      .forEach(el => el.disabled = true);
    if ($('#timeout').checked) {
      status.textContent = 'Verify submission: response lost. Check the receipt instead of retrying.';
      verify.hidden = false;
    } else confirmReceipt();
  };
  verify.onclick = confirmReceipt;
})();
