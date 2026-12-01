function flowCiteParse(src) {
  const text = String(src || '').trim();
  let match = text.match(/^\[([^\]]+)\]$/);
  if (match) {
    const items = [];
    let hideName = false;
    for (const piece of match[1].split(';')) {
      const one = piece.trim().match(/^(-?)@([^,\s;\]]+)(?:\s*,\s*(.+))?$/);
      if (!one) return null;
      if (!items.length) hideName = one[1] === '-';
      items.push({ key: one[2].trim(), page: (one[3] || '').trim() });
    }
    return items.length ? { items, sentence: false, hideName } : null;
  }
  match = text.match(/^@([^\s[]+)(?: ?\[([^\]]+)\])?$/);
  if (match) return { items: [{ key: match[1], page: (match[2] || '').trim() }], sentence: true, hideName: false };
  return null;
}

function flowCiteSource(parts) {
  const items = parts.items.filter((item) => item.key);
  if (parts.sentence && items.length === 1) {
    const page = items[0].page.trim();
    return `@${items[0].key}${page ? ` [${page}]` : ''}`;
  }
  const hide = parts.hideName && items.length === 1 ? '-' : '';
  return `[${hide}${items.map((item) => `@${item.key}${item.page.trim() ? `, ${item.page.trim()}` : ''}`).join('; ')}]`;
}

function flowCiteLabel(src, parts, fallback) {
  const inner = src.replace(/^\[|\]$/g, '');
  const known = S.cites && (src.startsWith('[') ? S.cites[src] : S.cites[src] || S.cites[inner]);
  const name = (key) => String((S.sources && S.sources[key]) || key).replace(/ (\d{4}\w?)$/, ', $1');
  if (known || fallback) return known || fallback;
  if (parts.sentence) return name(parts.items[0].key).replace(/, (\d{4}\w?)$/, ' ($1)');
  return `(${parts.items.map((item) => name(item.key)).join('; ')})`;
}

function flowCiteTitle(key) {
  const info = S.sources && S.sources[key];
  return String((info && (info.label || info.title)) || info || key);
}

function flowCiteMergeAt(pos) {
  const { state } = FLOW.editor;
  const node = state.doc.nodeAt(pos);
  if (!node || node.type.name !== 'chip' || node.attrs.kind !== 'cite') return pos;
  const mine = flowCiteParse(node.attrs.src);
  if (!mine || mine.sentence) return pos;
  let gap = 0;
  let before = state.doc.resolve(pos).nodeBefore;
  if (before && before.isText && before.text === ' ') {
    gap = 1;
    before = state.doc.resolve(pos - 1).nodeBefore;
  }
  if (!before || before.type.name !== 'chip' || before.attrs.kind !== 'cite') return pos;
  const theirs = flowCiteParse(before.attrs.src);
  if (!theirs || theirs.sentence) return pos;
  const at = pos - gap - 1;
  const keys = new Set(theirs.items.map((item) => item.key));
  const parts = { items: [...theirs.items, ...mine.items.filter((item) => !keys.has(item.key))], sentence: false, hideName: false };
  const src = flowCiteSource(parts);
  const tr = state.tr.delete(at + 1, pos + 1).setNodeMarkup(at, null, { ...before.attrs, src, label: flowCiteLabel(src, parts) });
  FLOW.editor.view.dispatch(tr.setSelection(TT.TextSelection.create(tr.doc, at + 1)));
  return at;
}

function flowCiteCard(anchor, pos, focusPage = false) {
  const node = FLOW.editor.state.doc.nodeAt(pos);
  const parts = node && flowCiteParse(node.attrs.src);
  if (!parts) return flowCitePop(anchor, { pos, remove: () => flowCiteRemove(pos) });
  flowPopClose();
  const box = h('div', { class: 'fmenu fcite' });
  const write = () => {
    const live = FLOW.editor.state.doc.nodeAt(pos);
    if (!live || live.type.name !== 'chip') return;
    if (!parts.items.length) {
      flowCiteRemove(pos);
      return;
    }
    const src = flowCiteSource(parts);
    if (src === live.attrs.src) return;
    const { selection } = FLOW.editor.state;
    const after = selection.from === pos + 1 || selection.to === pos + 1 || (selection.from <= pos && selection.to >= pos + 1);
    const tr = FLOW.editor.state.tr.setNodeMarkup(pos, null, { ...live.attrs, src, label: flowCiteLabel(src, parts, parts.items.length === 1 ? live.attrs.label : '') });
    if (after) tr.setSelection(TT.TextSelection.create(tr.doc, pos + 1));
    FLOW.editor.view.dispatch(tr);
  };
  const reopen = (focus) => setTimeout(() => {
    const dom = FLOW.editor.view.nodeDOM(pos);
    flowCiteCard(dom && dom.nodeType === 1 ? dom : anchor, pos, focus);
  }, 0);
  const pick = (keep) => {
    flowPopClose();
    flowCitePop(anchor, { pos, remove: () => flowCiteRemove(pos), keep });
  };
  const inputs = [];
  const rows = parts.items.map((item, index) => {
    const source = h('button', { type: 'button', class: 'fcite-source', title: 'Change the source' }, h('span', { class: 'fcite-icon', html: icon('bibliography', 16) }), h('span', { class: 'fcite-name', text: flowCiteTitle(item.key) }), h('span', { class: 'fcite-change', text: 'Change' }));
    source.addEventListener('mousedown', (event) => {
      event.preventDefault();
      pick((key) => {
        item.key = key;
        write();
        reopen(false);
      });
    });
    const page = h('input', { type: 'text', class: 'fpop-input fcite-page', placeholder: 'Page, e.g. 45 or 45-47', spellcheck: 'false', value: item.page });
    inputs.push(page);
    page.addEventListener('input', () => {
      item.page = page.value;
      paintForms();
      clearTimeout(FLOW.citeTimer);
      FLOW.citeTimer = setTimeout(write, 300);
    });
    page.addEventListener('keydown', (event) => {
      event.stopPropagation();
      if (event.key === 'Enter' || event.key === 'Escape') {
        event.preventDefault();
        clearTimeout(FLOW.citeTimer);
        write();
        flowPopClose();
        FLOW.editor.chain().setTextSelection(pos + 1).focus().run();
      }
    });
    const row = h('div', { class: 'fcite-item' }, source, page);
    if (parts.items.length > 1) {
      const drop = h('button', { type: 'button', class: 'fcite-drop', title: 'Take this source out', html: icon('close', 14) });
      drop.addEventListener('mousedown', (event) => {
        event.preventDefault();
        parts.items.splice(index, 1);
        write();
        reopen(false);
      });
      row.append(drop);
    }
    return row;
  });
  const more = h('button', { type: 'button', class: 'fcite-more', html: `${icon('plus', 14)}<span>Add another source</span>` });
  more.addEventListener('mousedown', (event) => {
    event.preventDefault();
    pick((key) => {
      if (!parts.items.some((item) => item.key === key)) parts.items.push({ key, page: '' });
      parts.sentence = false;
      write();
      reopen('last');
    });
  });
  const style = String((typeof headerValue === 'function' && headerValue('citations')) || (S.settings && S.settings.citations) || 'apa').toLowerCase();
  const samples = { mla: ['(Smith 45)', 'Smith (45)'], chicago: ['(Smith 2020, 45)', 'Smith (2020, 45)'], 'chicago-notes': ['footnote ¹', 'Smith ¹'], ieee: ['[1, p. 45]', 'Smith [1, p. 45]'] };
  const [brackets, sentence] = samples[style] || ['(Smith, 2020, p. 45)', 'Smith (2020, p. 45)'];
  const plain = (text) => {
    const shown = parts.items[0] ? parts.items[0].page.trim() : '';
    if (shown) return text.replace(/45/, shown.replace(/^pp?\.\s*/i, ''));
    return text.replace(/ \(45\)/, '').replace(/,? (p\. )?45/, '').replace(' ()', '').replace('()', '');
  };
  const seg = h('div', { class: 'fcite-forms' });
  const paintForms = () =>
    seg.replaceChildren(
      ...[
        { sentence: false, text: style === 'chicago-notes' ? 'As a footnote' : 'In brackets', example: plain(brackets) },
        { sentence: true, text: 'Name in my sentence', example: plain(sentence) },
      ].map((form) => {
        const button = h('button', { type: 'button', class: `fcite-form${parts.sentence === form.sentence ? ' on' : ''}` }, h('b', { text: form.text }), h('span', { text: form.example }));
        button.addEventListener('mousedown', (event) => {
          event.preventDefault();
          parts.sentence = form.sentence;
          if (form.sentence) parts.hideName = false;
          write();
          paintForms();
        });
        return button;
      }),
    );
  paintForms();
  const remove = h('button', { type: 'button', class: 'fcite-remove', html: `${icon('trash', 14)}<span>Remove citation</span>` });
  remove.addEventListener('mousedown', (event) => {
    event.preventDefault();
    flowPopClose();
    flowCiteRemove(pos);
  });
  box.append(...rows);
  if (!parts.sentence) box.append(more);
  if (parts.items.length === 1) box.append(h('div', { class: 'fcite-label', text: 'How it appears' }), seg);
  box.append(remove);
  flowPlacePop(box, anchor);
  if (focusPage) setTimeout(() => (focusPage === 'last' ? inputs[inputs.length - 1] : inputs[0]).focus(), 30);
}

function flowCiteRemove(pos) {
  const { state } = FLOW.editor;
  const live = state.doc.nodeAt(pos);
  if (!live) return;
  const before = pos > 0 ? state.doc.textBetween(pos - 1, pos, '', '￼') : '';
  const after = state.doc.textBetween(pos + 1, Math.min(state.doc.content.size, pos + 2), '', '￼');
  const from = before === ' ' && (!after || /[\s.,;:!?)\]]/.test(after)) ? pos - 1 : pos;
  FLOW.editor.view.dispatch(state.tr.delete(from, pos + 1));
  FLOW.editor.commands.focus();
}
