const HELP_QUESTIONS = [
  ['How is my word count worked out?', 'Like the IB: only your main text. The cover, contents, captions, tables, code, footnotes, citations, references and appendices are not counted. The outline shows the count for each section. Click the word count for more.'],
  ['Can the contents page show word counts?', 'Yes. Open Design, Fonts, margins and page, and under Contents set Word counts. To choose a single heading, open its text style menu and tick Word count in contents.'],
  ['How do I cite a source?', 'Type @ and pick the source, or press Add in the toolbar and choose Citation. To add a new source, press Add source in that list and paste a DOI, ISBN or link.'],
  ['How do I add a chart, table or picture?', 'Press Add in the toolbar, or type / on an empty line. You can also drag a picture onto the page.'],
  ['How do I change a chart or table?', 'Click it. Tables are edited right on the page, everything else in the panel on the right.'],
  ['How do I change fonts, margins or the cover?', 'Press Design at the top. Fonts, margins and page changes the whole essay. Cover page designs the title page.'],
  ['How do tabs work?', 'Open Document tabs with the button at the top left and press + to add a tab. Each tab is its own page for notes, extracts or a part of your essay. Use the ⋮ menu to rename it, add a subtab, pick an emoji or choose Print this tab. Tabs that are not printed never go in your PDF or word count. Drag a tab to move it, or drop it on another tab to make it a subtab.'],
  ['How do I add a footnote?', 'Press Add in the toolbar and choose Footnote, or type /footnote. Footnotes do not count toward your words.'],
  ['Can I get an older version back?', 'Click Saved at the bottom left. Every version is kept and you can restore any of them.'],
  ['How do I hand in a Word file?', 'Use the arrow next to Export PDF and pick Word document.'],
  ['Is what I see what I hand in?', 'Yes. The pages you write on are the pages of your PDF, with the same breaks, page numbers and footnotes. They settle a moment after you stop typing.'],
  ['Is my work saved?', 'Yes, as you type. Nothing is lost if the app closes.'],
  ['How do I change the citation style (APA, MLA, Harvard, Chicago, IEEE)?', 'Open Design, Fonts, margins and page, and pick the Citation style. Every citation and the reference list change at once. Chicago footnotes turns every citation into a numbered footnote, the style most History essays use.'],
  ['How do I leave an appendix or a section out of the word count?', 'Start the heading with Appendix and it is left out automatically, like References. For any other section, open the heading text style menu and untick Counts toward the word limit.'],
  ['How do I add an appendix?', 'Add a heading at the end that starts with Appendix, for example Appendix A: Raw data. It is not numbered and not counted.'],
  ['How do I refer to a figure or table?', 'Type @ and pick the figure or table. The number updates by itself when things move.'],
  ['Where is my reference list (bibliography or works cited)?', 'It is made for you from the sources you cite, under References at the end. Its title follows your citation style.'],
];

const HELP_ALSO = {
  mla: 'citation style', apa: 'citation style', harvard: 'citation style', chicago: 'citation style', ieee: 'citation style',
  referencing: 'cite citation', reference: 'reference', references: 'reference', bibliography: 'reference', 'works cited': 'reference',
  appendices: 'appendix', footnotes: 'footnote', pictures: 'picture', images: 'picture', image: 'picture', photo: 'picture',
  graph: 'chart', graphs: 'chart', words: 'word', wordcount: 'word count', toc: 'contents', margin: 'margins', font: 'fonts',
  docx: 'word', pdf: 'export', backup: 'version', undo: 'version', history: 'version',
};

function helpMatch(text, term) {
  const low = text.toLowerCase();
  if (low.includes(term)) return true;
  return term.split(/\s+/).filter(Boolean).every((word) => low.includes(word) || (HELP_ALSO[word] || '').split(' ').some((other) => other && low.includes(other)) || (word.length > 4 && low.includes(word.slice(0, -1))));
}

function helpClose() {
  const sheet = document.getElementById('helpSheet');
  if (sheet) sheet.remove();
}

function helpOpen() {
  if (document.getElementById('helpSheet')) {
    helpClose();
    return;
  }
  const open = Boolean(S.name) && !document.documentElement.classList.contains('home');
  const action = (iconName, label, run, show = true) => {
    if (!show) return null;
    const button = h('button', { type: 'button', class: 'help-act', html: `${icon(iconName, 18)}<span>${label}</span>` });
    button.addEventListener('click', () => {
      helpClose();
      run();
    });
    return button;
  };
  const actions = h(
    'div',
    { class: 'help-acts' },
    ...[
      action('sparkle', 'Take the tour', () => startTour(true), open),
      action('textIcon', 'Keyboard shortcuts', () => flowShortcuts(), typeof flowShortcuts === 'function'),
      action('box', 'What each block does', () => {
        reveal($('#palette'));
        const toggle = $('#palette .palette-help');
        if (toggle && !$('#palette').classList.contains('helping')) toggle.click();
      }, open),
      action('copy', 'Save as template', () => saveAsTemplate(), open && typeof saveAsTemplate === 'function'),
      action('folder', 'Show this essay in its folder', () => api('/api/reveal', {}), open),
      action('bibliography', 'Look at the sample essay', () => openSample()),
      action('clock', "What's new", () => whatsNew(true), typeof whatsNew === 'function'),
      action('warn', 'Report a problem', () => reportOpen(), typeof reportOpen === 'function'),
    ].filter(Boolean),
  );
  const search = h('input', { type: 'search', class: 'fpop-input help-search', placeholder: 'Search questions', spellcheck: 'false' });
  const list = h('div', { class: 'help-list' });
  const draw = () => {
    const term = search.value.trim().toLowerCase();
    const rows = HELP_QUESTIONS.filter(([q, a]) => !term || helpMatch(`${q} ${a}`, term))
      .map((row, order) => ({ row, order, top: term && helpMatch(row[0], term) ? 0 : 1 }))
      .sort((x, y) => x.top - y.top || x.order - y.order)
      .map((item) => item.row);
    if (term && typeof TEMPLATES !== 'undefined' && typeof HELP !== 'undefined') {
      TEMPLATES.forEach((template) => {
        const [what, how] = HELP[template.id] || HELP[template.kind] || [];
        if (!what) return;
        const guide = typeof GUIDE !== 'undefined' && (GUIDE[template.id] || GUIDE[template.kind]);
        const extra = guide ? `${guide.intro || ''} ${(guide.items || []).map((item) => item.join(' ')).join(' ')}` : '';
        const text = `${template.label} ${template.group || ''} ${what} ${how || ''} ${extra}`.toLowerCase();
        if (helpMatch(text, term)) rows.push([`${template.label} (block)`, `${what}${how ? ` ${how}` : ''} Add it with the Add button.`]);
      });
    }
    list.replaceChildren(...rows.slice(0, 40).map(([q, a]) => h('details', { class: 'help-q' }, h('summary', { text: q }), h('p', { text: a }))));
    if (!rows.length) list.append(h('div', { class: 'fempty', text: 'Nothing found' }));
  };
  search.addEventListener('input', draw);
  search.addEventListener('keydown', (event) => event.stopPropagation());
  draw();
  const back = h('div', { id: 'helpSheet', class: 'keys-back' });
  const card = h(
    'div',
    { class: 'keys-card help-card' },
    h('div', { class: 'keys-head' }, h('span', { text: 'Help' }), h('button', { type: 'button', class: 'round', html: icon('close', 16), title: 'Close', onclick: helpClose })),
    actions,
    h('div', { class: 'keys-title help-title', text: 'Questions' }),
    search,
    list,
  );
  back.append(card);
  back.addEventListener('mousedown', (event) => {
    if (event.target === back) helpClose();
  });
  document.body.append(back);
  setTimeout(() => search.focus({ preventScroll: true }), 0);
}

document.addEventListener('keydown', (event) => {
  const sheet = [...document.querySelectorAll('.keys-back')].pop();
  if (!sheet || sheet.contains(event.target) || event.key === 'Escape' || event.key === 'F1') return;
  const field = sheet.querySelector('input:not([type=checkbox]):not([type=radio]), textarea');
  if (field && event.key === 'Tab') return;
  event.preventDefault();
  event.stopPropagation();
  if (!field) return;
  field.focus({ preventScroll: true });
  if (event.key.length === 1 && !event.ctrlKey && !event.metaKey && !event.altKey) {
    field.setRangeText(event.key, field.selectionStart, field.selectionEnd, 'end');
    field.dispatchEvent(new Event('input', { bubbles: true }));
  }
}, true);

document.addEventListener('keydown', (event) => {
  if (event.key === 'Escape' && document.getElementById('helpSheet')) {
    event.preventDefault();
    event.stopPropagation();
    helpClose();
  } else if (event.key === 'F1') {
    event.preventDefault();
    helpOpen();
  }
}, true);

window.addEventListener('DOMContentLoaded', () => {
  const search = document.getElementById('searchBtn');
  if (!search || document.getElementById('helpBtn')) return;
  const button = h('button', { id: 'helpBtn', class: 'round', type: 'button', title: 'Help (F1)', html: '<b class="help-q-mark">?</b>' });
  button.addEventListener('click', helpOpen);
  search.after(button);
});

async function openSample() {
  const state = await api('/api/sample').catch((error) => ({ error: String(error) }));
  if (state.error) toast(state.error, true);
  else load(state);
}
