const FLOW_ACTIONS = [
  { id: 'cite', label: 'Citation', icon: 'bibliography', group: 'Text', hint: '@', words: 'cite source reference quote', action: () => flowCitePop(flowCaretAnchor()) },
  { id: 'footnote', label: 'Footnote', icon: 'footnote', group: 'Text', words: 'note endnote', action: () => flowNewChip('note') },
  { id: 'inline-math', label: 'Maths in a sentence', icon: 'equation', group: 'Text', hint: 'Ctrl+M', words: 'math maths equation formula inline', action: () => flowNewChip('math') },
  { id: 'ref', label: 'Figure or table reference', icon: 'hash', group: 'Text', hint: '@', words: 'reference refer figure table see', action: () => flowRefPop(flowCaretAnchor()) },
];

function flowRunAction(item) {
  const go = () => {
    FLOW.editor.commands.focus();
    item.action();
  };
  if (FLOW.on && FLOW.editor) return go();
  flowShow(true);
  requestAnimationFrame(() => requestAnimationFrame(go));
}

function flowPaletteActions() {
  const head = [...document.querySelectorAll('#palette .palette-group')].find((node) => node.textContent === 'Text');
  const grid = head && head.nextElementSibling;
  if (!grid || grid.querySelector('.palette-action')) return;
  const tint = getComputedStyle(grid.firstElementChild || grid).getPropertyValue('--tint') || '#fbbc04';
  FLOW_ACTIONS.forEach((item, i) => {
    const tile = h('button', { class: 'palette-action', html: `${icon(item.icon, 26)}<span>${item.label}</span>`, title: item.label, style: `--tint:${tint};--i:${grid.children.length + i}` });
    tile.template = item;
    tile.addEventListener('click', () => {
      conceal($('#palette'));
      flowRunAction(item);
    });
    grid.append(tile);
  });
}

function flowSlashCheck() {
  if (!FLOW.editor) return;
  const { state } = FLOW.editor;
  const sel = state.selection;
  if (!sel.empty || !sel.$from.parent.isTextblock || sel.$from.parent.type.name === 'heading') return flowSlashClose();
  const before = sel.$from.parent.textBetween(0, sel.$from.parentOffset, '￼');
  const at = before.match(/(?:^|[\s()\ufffc])@([\w:.-]*)$/);
  if (at) return flowAtCheck(at[1], sel.from - at[1].length - 1, sel.from);
  const match = before.match(/(?:^|\s)\/([\w-]*)$/);
  if (!match) return flowSlashClose();
  const term = match[1];
  const from = sel.from - term.length - 1;
  if (FLOW.slash && FLOW.slash.mode === 'at') flowSlashClose();
  const low = term.toLowerCase();
  const rank = (template) => {
    const label = template.label.toLowerCase();
    if (!low) return 0;
    if (label.startsWith(low)) return 0;
    if (label.split(/[^a-z0-9]+/).some((word) => word.startsWith(low))) return 1;
    return 2;
  };
  const list = [...FLOW_ACTIONS, ...TEMPLATES].map((template, order) => ({ template, order }))
    .filter(({ template }) => !term || templateMatches(template, term) || (template.words && templateMatches({ label: template.words, group: '' }, term)))
    .sort((a, b) => rank(a.template) - rank(b.template) || a.order - b.order)
    .map(({ template }) => template)
    .slice(0, 12);
  if (!FLOW.slash) {
    FLOW.slash = { box: h('div', { class: 'fmenu fslash' }), index: 0 };
    document.body.append(FLOW.slash.box);
  }
  Object.assign(FLOW.slash, { from, to: sel.from, list, term });
  FLOW.slash.index = Math.min(FLOW.slash.index, Math.max(0, list.length - 1));
  flowSlashDraw();
}

function flowAtItems() {
  const out = [];
  const kinds = { fig: 'Figure', tbl: 'Table', eq: 'Equation', sec: 'Section', code: 'Listing', def: 'Definition', thm: 'Theorem' };
  Object.keys(S.sources || {}).forEach((key) => {
    const info = S.sources[key];
    const title = String((info && (info.label || info.title)) || info || key);
    out.push({ label: title, group: 'Source', icon: 'bibliography', chip: 'cite', src: `[@${key}]`, words: title, keys: key, hint: 'Cite' });
  });
  Object.keys(S.labels || {}).forEach((key) => {
    const kind = key.split(':')[0];
    const about = String((S.refTitles || {})[key] || '').replace(/[*_`$\\]/g, '').replace(/\s+/g, ' ').trim();
    const label = about ? `${S.labels[key]}: ${about.length > 48 ? `${about.slice(0, 46)}…` : about}` : S.labels[key];
    out.push({ label, group: kinds[kind] || 'Reference', icon: kind === 'tbl' ? 'table' : kind === 'sec' ? 'heading' : kind === 'eq' ? 'equation' : 'image', chip: 'ref', src: `@${key}`, words: `${S.labels[key]} ${about}`, keys: key, hint: kinds[kind] || 'Reference' });
  });
  (S.unnamed || []).filter((item) => item.caption).forEach((item) => {
    const about = item.caption.length > 48 ? `${item.caption.slice(0, 46)}…` : item.caption;
    out.push({ label: `${item.label}: ${about}`, group: kinds[item.kind], icon: item.kind === 'tbl' ? 'table' : 'image', chip: 'ref', name: item, src: '', words: `${item.label} ${item.caption}`, keys: '', hint: kinds[item.kind] });
  });
  return out;
}

function flowBare(text) {
  return String(text || '').replace(/[*_`$\\]/g, '').replace(/\s+/g, ' ').trim().toLowerCase();
}

function flowNameFloat(item) {
  const want = flowBare(item.caption);
  if (!want) return null;
  let found = null;
  FLOW.editor.state.doc.forEach((node, offset) => {
    if (found || node.type.name !== 'figureBlock') return;
    const rows = String(node.attrs.src || '').split('\n');
    const at = rows.findIndex((row) => {
      const match = row.match(/^\s*(?:caption\s*:|Table\s*:)\s*(.*)$/i);
      return match && flowBare(match[1].replace(/\s*\{[^}]*\}\s*$/, '')) === want;
    });
    if (at >= 0) found = { node, offset, rows, at };
  });
  if (!found) return null;
  const taken = new Set(Object.keys(S.labels || {}).map((key) => key.split(':')[1]));
  const words = want.replace(/[^a-z0-9 ]+/g, ' ').split(' ').filter((word) => word.length > 2 && !['the', 'and', 'for', 'with', 'from', 'this', 'that'].includes(word));
  const base = (words.slice(0, 2).join('-') || (item.kind === 'tbl' ? 'table' : 'figure')).replace(/^[^a-z]+/, '') || 'item';
  let ident = base;
  for (let n = 2; taken.has(ident); n += 1) ident = `${base}-${n}`;
  const { node, offset, rows, at } = found;
  const opening = /^\s*:::/.test(rows[0] || '');
  if (opening) rows.splice(1, 0, `id: ${ident}`);
  else {
    const row = rows[at];
    rows[at] = /\{[^}]*\}\s*$/.test(row) ? row.replace(/\{([^}]*)\}\s*$/, (all, inner) => `{#${ident} ${inner.trim()}}`.replace(/ \}$/, '}')) : `${row.replace(/\s+$/, '')} {#${ident}}`;
  }
  FLOW.editor.view.dispatch(FLOW.editor.state.tr.setNodeMarkup(offset, null, { ...node.attrs, src: rows.join('\n') }));
  S.labels = { ...(S.labels || {}), [`${item.kind}:${ident}`]: item.label };
  S.unnamed = (S.unnamed || []).filter((other) => other !== item);
  return `${item.kind}:${ident}`;
}

function flowAtCheck(term, from, to) {
  const low = term.toLowerCase();
  const rank = (item) => {
    const words = item.words.toLowerCase();
    if (!low) return 0;
    if (words.startsWith(low)) return 0;
    if (words.split(/[^a-z0-9]+/).some((word) => word.startsWith(low))) return 1;
    if (words.includes(low)) return 2;
    if (item.keys.toLowerCase().includes(low)) return 3;
    return 9;
  };
  const list = flowAtItems().map((item, order) => ({ item, order, score: rank(item) })).filter((entry) => entry.score < 9).sort((a, b) => a.score - b.score || a.order - b.order).map((entry) => entry.item).slice(0, 11);
  if (low.length >= 2) {
    const blocks = [...FLOW_ACTIONS, ...TEMPLATES].filter((template) => templateMatches(template, low) || (template.words && templateMatches({ label: template.words, group: '' }, low)));
    blocks.slice(0, Math.max(3, 9 - list.length)).forEach((template) => list.push({ label: template.label, group: 'Insert', icon: template.icon || 'box', hint: 'Insert', insert: template, words: '' }));
  }
  if (typeof openSourceLookup === 'function') list.push({ label: 'Add a new source', group: 'Source', icon: 'plus', hint: 'New', addSource: true, words: '' });
  if (FLOW.slash && FLOW.slash.mode !== 'at') flowSlashClose();
  if (!FLOW.slash) {
    FLOW.slash = { box: h('div', { class: 'fmenu fslash' }), index: 0, mode: 'at' };
    document.body.append(FLOW.slash.box);
  }
  Object.assign(FLOW.slash, { from, to, list, term });
  FLOW.slash.index = Math.min(FLOW.slash.index, Math.max(0, list.length - 1));
  flowSlashDraw();
}

function flowSlashDraw() {
  const slash = FLOW.slash;
  const { box, list } = slash;
  box.replaceChildren(...list.map((template, i) => {
    const row = h('button', { type: 'button', class: `frow${i === slash.index ? ' on' : ''}` }, h('span', { class: 'frow-icon', html: icon(template.icon || 'box', 17) }), h('span', { class: 'frow-main', text: template.label }), h('span', { class: 'frow-hint', text: template.hint || template.group }));
    row.addEventListener('mousedown', (event) => {
      event.preventDefault();
      flowSlashRun(i);
    });
    return row;
  }));
  if (!list.length) box.append(h('div', { class: 'fempty', text: slash.mode === 'at' ? 'No figures, tables or sources yet' : 'Nothing found' }));
  const at = FLOW.editor.view.coordsAtPos(slash.from);
  const zoom = parseFloat(getComputedStyle(box).zoom) || 1;
  const size = box.getBoundingClientRect();
  const below = at.bottom + 6;
  box.style.left = `${Math.max(8, Math.min(window.innerWidth - size.width - 8, at.left)) / zoom}px`;
  box.style.top = `${(below + size.height > window.innerHeight - 8 ? Math.max(8, at.top - 6 - size.height) : below) / zoom}px`;
  const on = box.querySelector('.frow.on');
  if (on) on.scrollIntoView({ block: 'nearest' });
}

function flowSlashRun(i) {
  const slash = FLOW.slash;
  const template = slash && slash.list[i];
  if (!template) return;
  if (slash.mode === 'at' && template.insert) {
    flowSlashClose();
    FLOW.editor.view.dispatch(FLOW.editor.state.tr.delete(slash.from, slash.to));
    if (template.insert.action) template.insert.action();
    else flowInsertTemplate(template.insert);
    return;
  }
  if (slash.mode === 'at' && template.addSource) {
    flowSlashClose();
    FLOW.editor.view.dispatch(FLOW.editor.state.tr.delete(slash.from, slash.to));
    FLOW.keep = { from: slash.from, to: slash.from };
    const typed = String(slash.term || '').replace(/[_-]+/g, ' ').trim();
    openSourceLookup({
      author: typed && !/\d/.test(typed) ? typed.replace(/^./, (first) => first.toUpperCase()) : '',
      onInsert: (key, info) => {
        flowPull();
        const spot = FLOW.keep || { from: slash.from, to: slash.from };
        FLOW.keep = null;
        flowPutCite(spot.from, spot.to, key, (info && info.label) || `(${key})`);
      },
    });
    return;
  }
  if (slash.mode === 'at' && template.name) {
    flowSlashClose();
    const key = flowNameFloat(template.name);
    if (!key) {
      toast(`Could not find ${template.name.label} to link to`, true);
      return;
    }
    const node = FLOW.editor.schema.nodes.chip.create({ kind: 'ref', src: `@${key}`, label: template.name.label });
    const tr = FLOW.editor.state.tr.replaceWith(slash.from, slash.to, node);
    FLOW.editor.view.dispatch(tr.setSelection(TT.TextSelection.create(tr.doc, slash.from + 1)));
    return;
  }
  if (slash.mode === 'at') {
    flowSlashClose();
    const node = FLOW.editor.schema.nodes.chip.create({ kind: template.chip, src: template.src, label: template.label });
    const tr = FLOW.editor.state.tr.replaceWith(slash.from, slash.to, node);
    FLOW.editor.view.dispatch(tr.setSelection(TT.TextSelection.create(tr.doc, slash.from + 1)));
    if (template.chip === 'cite') flowCiteMergeAt(slash.from);
    return;
  }
  let cut = slash.from;
  if (template.id === 'footnote') {
    const doc = FLOW.editor.state.doc;
    while (cut > 1 && doc.textBetween(cut - 1, cut, '', '￼') === ' ' && doc.textBetween(cut - 2, cut - 1, '', '￼').trim()) cut -= 1;
  }
  FLOW.editor.view.dispatch(FLOW.editor.state.tr.delete(cut, slash.to));
  flowSlashClose(true);
  if (template.action) return template.action();
  flowInsertTemplate(template);
}

function flowSlashClose() {
  if (!FLOW.slash) return;
  FLOW.slash.box.remove();
  FLOW.slash = null;
}

function flowSlashKey(event) {
  if (!FLOW.slash) return false;
  const slash = FLOW.slash;
  if (event.key === 'ArrowDown') {
    slash.index = Math.min(slash.list.length - 1, slash.index + 1);
    flowSlashDraw();
    return true;
  }
  if (event.key === 'ArrowUp') {
    slash.index = Math.max(0, slash.index - 1);
    flowSlashDraw();
    return true;
  }
  if (event.key === 'Enter' || event.key === 'Tab') {
    if (!slash.list.length) return false;
    flowSlashRun(slash.index);
    return true;
  }
  if (event.key === 'Escape') {
    flowSlashClose();
    return true;
  }
  return false;
}

function flowFindOpen(replace) {
  if (!FLOW.find) {
    const input = h('input', { type: 'text', class: 'ffind-in', placeholder: 'Find', spellcheck: 'false' });
    const swap = h('input', { type: 'text', class: 'ffind-in', placeholder: 'Replace with', spellcheck: 'false' });
    const count = h('span', { class: 'ffind-count' });
    const caseBtn = h('button', { type: 'button', class: 'fbtn small', text: 'Aa', title: 'Match case' });
    const up = h('button', { type: 'button', class: 'fbtn small', html: icon('up', 15), title: 'Previous (Shift+Enter)' });
    const down = h('button', { type: 'button', class: 'fbtn small', html: icon('down', 15), title: 'Next (Enter)' });
    const more = h('button', { type: 'button', class: 'fbtn small', html: icon('chevron', 15), title: 'Replace' });
    const close = h('button', { type: 'button', class: 'fbtn small', html: icon('close', 15), title: 'Close (Esc)' });
    const one = h('button', { type: 'button', class: 'pill ghost small', text: 'Replace' });
    const all = h('button', { type: 'button', class: 'pill ghost small', text: 'All' });
    const swapRow = h('div', { class: 'ffind-row swap' }, swap, one, all);
    const box = h('div', { id: 'ffind' }, h('div', { class: 'ffind-row' }, more, input, count, caseBtn, up, down, close), swapRow);
    document.body.append(box);
    FLOW.find = { box, input, swap, count, caseBtn, swapRow, cs: false };
    count.addEventListener('mousedown', (event) => {
      if (!count.dataset.tab) return;
      event.preventDefault();
      tabsOpen(Number(count.dataset.tab));
      FLOW.editor.view.dispatch(FLOW.editor.state.tr.setMeta(FLOW_FIND_KEY, { term: input.value, from: 0, cs: FLOW.find.cs, index: 0 }).setMeta('addToHistory', false));
      flowFindCount();
      flowFindReveal();
      input.focus();
    });
    const push = (meta) => {
      FLOW.editor.view.dispatch(FLOW.editor.state.tr.setMeta(FLOW_FIND_KEY, meta).setMeta('addToHistory', false));
      flowFindCount();
      flowFindReveal();
    };
    input.addEventListener('input', () => push({ term: input.value, from: FLOW.find.origin || 0 }));
    const step = (dir) => {
      const state = FLOW_FIND_KEY.getState(FLOW.editor.state);
      if (!state.matches.length) return;
      push({ index: (state.index + dir + state.matches.length) % state.matches.length });
    };
    input.addEventListener('keydown', (event) => {
      event.stopPropagation();
      if (event.key === 'Enter') {
        event.preventDefault();
        step(event.shiftKey ? -1 : 1);
      } else if (event.key === 'Escape') flowFindClose();
    });
    swap.addEventListener('keydown', (event) => {
      event.stopPropagation();
      if (event.key === 'Enter') {
        event.preventDefault();
        one.dispatchEvent(new MouseEvent('mousedown'));
      } else if (event.key === 'Escape') flowFindClose();
    });
    const press = (node, run) => node.addEventListener('mousedown', (event) => {
      event.preventDefault();
      run();
    });
    press(up, () => step(-1));
    press(down, () => step(1));
    press(close, flowFindClose);
    press(more, () => {
      box.classList.toggle('with-swap');
      if (box.classList.contains('with-swap')) setTimeout(() => swap.focus(), 10);
    });
    press(caseBtn, () => {
      FLOW.find.cs = !FLOW.find.cs;
      caseBtn.classList.toggle('on', FLOW.find.cs);
      push({ cs: FLOW.find.cs, index: 0 });
    });
    press(one, () => {
      const state = FLOW_FIND_KEY.getState(FLOW.editor.state);
      const match = state.matches[state.index];
      if (!match) return;
      FLOW.editor.view.dispatch(FLOW.editor.state.tr.insertText(flowCaseLike(FLOW.editor.state.doc.textBetween(match.from, match.to, ' '), swap.value), match.from, match.to));
      flowFindCount();
      flowFindReveal();
    });
    press(all, () => {
      const state = FLOW_FIND_KEY.getState(FLOW.editor.state);
      let tr = FLOW.editor.state.tr;
      [...state.matches].reverse().forEach((match) => {
        tr = tr.insertText(flowCaseLike(tr.doc.textBetween(match.from, match.to, ' '), swap.value), match.from, match.to);
      });
      const captions = flowReplaceInCaptions(tr, input.value, swap.value);
      const done = state.matches.length + captions.count;
      if (!done) return;
      FLOW.editor.view.dispatch(captions.tr);
      flowFindCount();
      const elsewhere = tabsFindElsewhere(input.value, FLOW.find.cs);
      if (elsewhere) toast(`Replaced ${done} in this tab. "${elsewhere.name}" has more`, false, [{ label: 'Open', run: () => count.dispatchEvent(new MouseEvent('mousedown')) }]);
      else toast(`Replaced ${done}`);
    });
  }
  const { box, input } = FLOW.find;
  box.classList.toggle('with-swap', replace || box.classList.contains('with-swap'));
  reveal(box);
  const { from, to } = FLOW.editor.state.selection;
  FLOW.find.origin = from;
  const picked = FLOW.editor.state.doc.textBetween(from, to, ' ');
  if (picked && picked.length < 80 && !picked.includes('\n')) input.value = picked;
  input.focus();
  input.select();
  FLOW.editor.view.dispatch(FLOW.editor.state.tr.setMeta(FLOW_FIND_KEY, { term: input.value, from }).setMeta('addToHistory', false));
  flowFindCount();
  flowFindReveal();
}

function flowCaseLike(found, word) {
  if (FLOW.find && FLOW.find.cs) return word;
  if (!word || !/[a-z]/i.test(found)) return word;
  const titled = found[0] !== found[0].toLowerCase() && found.slice(1) === found.slice(1).toLowerCase();
  if (titled && word[0] === word[0].toLowerCase()) return word[0].toUpperCase() + word.slice(1);
  return word;
}

function flowReplaceInCaptions(tr, term, word) {
  if (!term) return { tr, count: 0 };
  const cs = FLOW.find && FLOW.find.cs;
  const escaped = term.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  const pattern = new RegExp(escaped, cs ? 'g' : 'gi');
  const technical = /^\s*(id|src|file|image|images|width|height|align|wrap|size|scale|type|kind|style|x|y|columns?|data|colou?rs?|page|layout|font|bins|from|to|ref|format|shape|direction|mode|yerr|xerr|errors?|fit|range|min|max|step|ticks|grid|legend|stack|stacked|sort|unit|units|decimals|lang|language|theme|pages?|crop|zoom|border|background|bg|position)\s*:/i;
  let count = 0;
  let changed = false;
  const prose = (text) => text.split(/(\{[^{}]*\}|@[\w:-]+|\]\([^)]*\)|https?:\/\/\S+)/).map((part, index) => (index % 2 ? part : part.replace(pattern, (hit) => {
    count += 1;
    changed = true;
    return flowCaseLike(hit, word);
  }))).join('');
  let next = tr;
  next.doc.forEach((node, offset) => {
    if (node.type.name !== 'figureBlock') return;
    const lines = String(node.attrs.src).split('\n');
    changed = false;
    const fixed = lines.map((line) => {
      const bare = line.trim();
      if (!bare || bare.startsWith(':::') || bare === '---' || bare.startsWith('```') || technical.test(line) || FLOW_IMAGE.test(bare)) return line;
      const key = line.match(/^(\s*[^\s:|][^:|]*:\s)(.*)$/);
      return key ? key[1] + prose(key[2]) : prose(line);
    });
    if (changed) next = next.setNodeMarkup(offset, null, { ...node.attrs, src: fixed.join('\n') });
  });
  return { tr: next, count };
}

function flowFindCount() {
  if (!FLOW.find || FLOW.find.box.hidden) return;
  const state = FLOW_FIND_KEY.getState(FLOW.editor.state);
  const elsewhere = state.term && !state.matches.length ? tabsFindElsewhere(state.term, FLOW.find.cs) : null;
  FLOW.find.count.textContent = state.term ? (state.matches.length ? `${state.index + 1} of ${state.matches.length}` : elsewhere ? `In ${elsewhere.name}` : 'No results') : '';
  FLOW.find.count.classList.toggle('jump', Boolean(elsewhere));
  FLOW.find.count.dataset.tab = elsewhere ? String(elsewhere.index) : '';
  FLOW.find.count.title = elsewhere ? 'Open that tab' : '';
}

function flowFindReveal() {
  const state = FLOW_FIND_KEY.getState(FLOW.editor.state);
  const match = state.matches[state.index];
  if (!match) return;
  const at = FLOW.editor.view.coordsAtPos(match.from);
  const scroll = $('#scroll');
  const box = scroll.getBoundingClientRect();
  if (at.top < box.top + 120 || at.bottom > box.bottom - 120) scroll.scrollBy({ top: at.top - box.top - box.height / 3, behavior: 'smooth' });
}

function flowFindClose() {
  if (!FLOW.find) return;
  conceal(FLOW.find.box);
  FLOW.editor.view.dispatch(FLOW.editor.state.tr.setMeta(FLOW_FIND_KEY, { term: '' }).setMeta('addToHistory', false));
  FLOW.editor.commands.focus();
}
