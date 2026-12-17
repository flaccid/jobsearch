(() => {
  const $ = selector => document.querySelector(selector);
  const copy = $('#copy-letter');
  const feedback = $('#copy-status');
  const savedLetter = $('#review-letter').textContent;
  let timer;
  copy?.addEventListener('click', async () => {
    clearTimeout(timer);
    try {
      await navigator.clipboard.writeText(savedLetter);
      feedback.textContent = 'Copied';
      timer = setTimeout(() => { feedback.textContent = ''; }, 2000);
    } catch {
      feedback.textContent = 'Clipboard unavailable — select the letter and copy it manually.';
    }
  });
  const editor = $('#packet-editor') || $('#practice-source');
  if (!editor) return;
  const file = $('#review-file');
  const state = $('#review-state');
  const doc = $('#id_document') || $('#practice-document');
  const confirmation = $('#id_available');
  const saved = $('#saved-actions');
  const list = $('#question-list');
  const field = (row, name) => row.querySelector(`[name$="-${name}"]`);
  function addQuestion(wording = '', answer = '', limit = '') {
    const total = $('#id_questions-TOTAL_FORMS');
    const index = Number(total.value);
    if (index >= Number($('#id_questions-MAX_NUM_FORMS').value)) return null;
    const html = $('#question-template').innerHTML.replaceAll('__prefix__', String(index))
      .replaceAll('__number__', String(index + 1));
    list.insertAdjacentHTML('beforeend', html);
    total.value = index + 1;
    $('#add-question').disabled = total.value === $('#id_questions-MAX_NUM_FORMS').value;
    const row = list.lastElementChild;
    field(row, 'wording').value = wording;
    field(row, 'answer').value = answer;
    field(row, 'limit').value = limit;
    field(row, 'wording').dispatchEvent(new Event('input', {bubbles: true}));
    return row;
  }
  function previewQuestions(event) {
    const edited = event?.target.closest('.screening-row');
    if (edited && !['approved', 'reuse'].some(name => event.target === field(edited, name))) {
      field(edited, 'approved').checked = false;
      field(edited, 'reuse').value = '';
    }
    const review = $('#question-review');
    review.replaceChildren();
    const active = [];
    let pending = 0;
    for (const row of list.children) {
      const value = name => field(row, name).value.trim();
      const wording = value('wording');
      row.querySelector('summary span').textContent = wording.slice(0, 80) || 'New question';
      const parent = active[Number(value('parent')) - 1];
      const show = !field(row, 'DELETE').checked && (!value('parent') || parent?.includes(value('when')));
      const answer = value('answer');
      const suggestion = row.querySelector('[data-saved-question]');
      if (suggestion) {
        suggestion.hidden = !!answer || !show || value('kind') !== 'text' || !!value('parent') ||
          !!value('units') || !!value('pay_basis') || !!value('choices') ||
          wording.toLowerCase().replace(/\s+/g, ' ') !== suggestion.dataset.savedQuestion;
      }
      active.push(show ? (value('kind') === 'multi' ? answer.split('\n') : [answer]) : null);
      const required = field(row, 'required').checked;
      const approved = field(row, 'approved').checked && answer;
      const needsReview = show && !approved && (required || answer);
      if (needsReview) pending++;
      row.querySelector('summary small').textContent = field(row, 'DELETE').checked ? ' · Remove on save' :
        !show ? ' · Not applicable' : needsReview ? ' · Needs review' : approved ? ' · Reviewed' : '';
      row.querySelector('.answer-count').textContent = value('limit') ?
        `${Array.from(answer).length} / ${value('limit')} characters` : '';
      if (!show || !wording) continue;
      const title = document.createElement('p');
      title.textContent = [wording, value('page') && `Page ${value('page')}`, required && 'Required',
        approved && 'Reviewed'].filter(Boolean).join(' · ');
      const body = document.createElement('div');
      body.className = 'review-prose';
      body.textContent = [answer || 'Unanswered', value('units'), value('pay_basis')].filter(Boolean).join(' ');
      review.append(title, body);
    }
    const status = $('#question-status');
    status.hidden = !active.some(Boolean);
    status.textContent = pending ? `Needs answers or review · ${pending}` : 'Screening ready for review';
  }
  if (list) {
    list.addEventListener('click', event => {
      const button = event.target.closest('.use-saved-answer');
      if (!button) return;
      const answer = field(button.closest('.screening-row'), 'answer');
      if (answer.value.trim()) return;
      answer.value = button.closest('aside').querySelector('.review-prose').textContent;
      answer.dispatchEvent(new Event('input', {bubbles: true}));
      answer.focus();
    });
    $('#add-question').disabled = Number($('#id_questions-TOTAL_FORMS').value) >= Number($('#id_questions-MAX_NUM_FORMS').value);
    $('#add-question').onclick = () => {
      const row = addQuestion();
      if (row) field(row, 'wording').focus();
    };
    editor.addEventListener('suggested-answer', event => {
      const {wording, answer, limit} = event.detail;
      const row = [...list.children].find(item => !field(item, 'DELETE').checked &&
        field(item, 'wording').value.trim() === wording);
      if (!row) {
        if (addQuestion(wording, answer, limit)) event.preventDefault();
      } else if (!field(row, 'answer').value.trim()) {
        field(row, 'answer').value = answer;
        field(row, 'answer').dispatchEvent(new Event('input', {bubbles: true}));
        event.preventDefault();
      }
    });
  }
  function render() {
    const letter = $('#id_letter').value.trim();
    $('#review-letter').textContent = letter || 'No cover letter included.';
    const counts = $('#letter-counts');
    if (counts) counts.textContent = `${letter ? letter.split(/\s+/).length : 0} words · ${Array.from(letter).length} characters`;
    $('#review-answers').textContent = $('#id_answers').value.trim() ||
      ($('#question-review')?.childElementCount ? '' : 'No answers added.');
    if ($('#practice-name')) $('#review-name').textContent = $('#practice-name').value;
    if ($('#id_destination')) $('#review-destination').textContent = $('#id_destination').value || 'Add an application URL below';
    if (doc.value === 'resume' || doc.value === 'cv') {
      const label = doc.selectedOptions[0].text;
      if (file.dataset[doc.value]) {
        file.href = file.dataset[doc.value];
        file.textContent = `Preview ${label} PDF ↗`;
      } else file.textContent = `Sample ${label} (.txt)`;
    }
  }
  function changed(event) {
    if (event?.target === confirmation) return;
    if ($('#saved-checks') && (!event || event.target === doc || event.target === $('#id_letter'))) {
      $('#saved-checks').hidden = true;
      $('#recheck-hint').hidden = false;
    }
    if (list && (!event || list.contains(event.target))) previewQuestions(event);
    render();
    if (confirmation) confirmation.checked = false;
    if (saved) {
      saved.hidden = true;
      if (copy) {
        copy.hidden = true;
        feedback.hidden = true;
      }
      $('#saved-handoff')?.remove();
      $('#destination-review')?.remove();
    }
    state.textContent = saved ? 'Unsaved changes · Save before continuing.' :
      confirmation ? 'Updated preview · Not submitted' : 'Practice preview · Nothing sent to an employer';
  }
  editor.addEventListener('input', changed);
  editor.addEventListener('invalid', event => {
    for (let node = event.target.closest('details'); node; node = node.parentElement.closest('details')) node.open = true;
  }, true);
  if (editor.querySelector('.errorlist')) changed();
  else render();
})();
