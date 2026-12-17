(() => {
  const form = document.querySelector('#suggest');
  const result = document.querySelector('#suggest-preview');
  const status = document.querySelector('#suggest-status');
  const text = document.querySelector('#suggest-text');
  const use = document.querySelector('#use-suggestion');
  const prompt = document.querySelector('#prompt-preview');
  const models = form.elements.draft_model;
  if (models) {
    const info = document.querySelector('#model-status');
    fetch(models.dataset.url, {mode: 'same-origin', cache: 'no-store'})
      .then(response => response.json())
      .then(data => {
        for (const [id, label] of Object.entries(data.models || {})) {
          models.add(new Option(label, id, false, id === data.default));
        }
        if (!models.length) {
          info.textContent = data.message || 'No subscription connected yet. Templates are available.';
          return;
        }
        info.textContent = 'Templates are used unless you opt in below.';
        form.elements.model.checked = false;
        form.elements.model.disabled = false;
        document.querySelector('#model-options').hidden = false;
      })
      .catch(() => { info.textContent = 'Could not check subscriptions. Templates are available.'; });
  }
  let revision = 0;
  // Keep versions (including manual edits) in memory, scoped to the current task.
  const history = new Map();
  const picker = document.querySelector('#suggest-versions');
  const submit = document.querySelector('#suggest-submit');
  const question = form.elements.question;
  const kind = form.elements.kind;
  const modelLabel = () => models?.selectedOptions[0]?.text || 'Configured model';
  const previousRuns = () => versions().filter(v => v.label === modelLabel()).length;
  const key = () => JSON.stringify([kind.value, kind.value === 'answer' ? question.value.trim() : '']);
  const versions = () => history.get(key()) || [];
  function updateButton() {
    submit.textContent = form.elements.model?.checked && previousRuns()
      ? 'Regenerate suggestion' : 'Suggest wording';
  }
  function showVersion() {
    const item = versions()[picker.selectedIndex];
    if (!item) return;
    const answer = kind.value === 'answer';
    const limit = Number(form.elements.limit.value || 1800);
    document.querySelector('#suggest-evidence').textContent = item.evidence.map(fact =>
      `${fact.source}${fact.line ? ` (${fact.document || 'CV'} line ${fact.line})` : ''}: ${fact.sentence}`).join(' · ');
    text.value = item.text;
    use.textContent = answer ? 'Add question and answer to review' : 'Use this letter in review';
    text.oninput = () => {
      item.text = text.value;
      use.disabled = !text.value.trim() || text.value.length > limit;
      status.textContent = `${text.value.length} / ${limit} characters` +
        (text.value.length > limit ? ' — shorten before use.' : '');
    };
    text.oninput();
    use.onclick = () => {
      if (answer && document.querySelector('#question-list')) {
        const add = new CustomEvent('suggested-answer', {cancelable: true,
          detail: {wording: question.value.trim(), answer: text.value, limit}});
        if (document.querySelector('#packet-editor').dispatchEvent(add)) {
          status.textContent = 'Could not add the suggestion. Check for an existing answer or a full question list.';
          return;
        }
      } else {
        const target = document.querySelector(answer ? '#id_answers' : '#id_letter');
        target.value = answer ? [target.value.trim(), question.value.trim(), text.value].filter(Boolean).join('\n') : text.value;
        target.dispatchEvent(new Event('input', {bubbles: true}));
      }
      form.closest('details').open = false;
      document.querySelector('#packet-review').focus();
    };
    result.hidden = false;
  }
  function refresh() {
    const items = versions();
    picker.replaceChildren(...items.map((item, i) => new Option(`${i + 1} · ${item.label}`, i)));
    picker.selectedIndex = items.length - 1;
    document.querySelector('#suggest-history').hidden = !items.length;
    question.closest('label').hidden = kind.value !== 'answer';
    result.hidden = true;
    status.textContent = '';
    updateButton();
    showVersion();
  }
  picker.onchange = showVersion;
  refresh();
  form.addEventListener('input', event => {
    if (event.target !== form.elements.model && form.elements.model) form.elements.model.checked = false;
    revision++;
    prompt.hidden = true;
    if (event.target === question || event.target === kind) refresh();
    else if (event.target === form.elements.limit) showVersion();
    updateButton();
  });
  form.addEventListener('submit', async event => {
    event.preventDefault();
    const id = ++revision;
    const data = new FormData(form, event.submitter);
    const model = data.get('model') === 'yes';
    const label = model ? modelLabel() : 'Template';
    if (model || data.get('preview')) data.set('variant', String(previousRuns() % 3));
    prompt.hidden = true;
    if (form.elements.model) form.elements.model.checked = false;
    updateButton();
    submit.disabled = true;
    status.textContent = 'Preparing suggestion…';
    try {
      const response = await fetch(form.action, {method: 'POST', body: data, mode: 'same-origin'});
      const suggestion = await response.json();
      if (revision !== id) return;
      if (suggestion.prompt) {
        prompt.querySelector('textarea').value = suggestion.prompt;
        prompt.hidden = false;
        status.textContent = 'Nothing sent to a model. Review and redact before copying to your preferred chat.';
        return;
      }
      status.textContent = suggestion.message || 'Suggestion only. Your draft is unchanged.';
      if (!suggestion.text) return;
      history.set(key(), [...versions(), {...suggestion, label}]);
      refresh();
    } catch {
      if (revision === id) status.textContent = 'Suggestion unavailable. Check your session or write manually.';
    } finally {
      if (!document.querySelector('#simulate')?.disabled) submit.disabled = false;
    }
  });
})();
