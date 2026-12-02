function flowFigureSelected() {
  const sel = FLOW.editor.state.selection;
  return sel instanceof TT.NodeSelection && sel.node.type.name === 'figureBlock';
}

function flowHandleMount() {
  if (FLOW.handle) return;
  const plus = h('button', { type: 'button', tabindex: '-1', class: 'fh-btn', html: icon('plus', 16), title: 'Add below' });
  const grip = h('button', { type: 'button', tabindex: '-1', class: 'fh-btn fh-grip', html: icon('grip', 16), title: 'Drag to move, click for options', draggable: 'true' });
  FLOW.handle = h('div', { class: 'flow-handle', contenteditable: 'false' }, plus, grip);
  FLOW.sheet.append(FLOW.handle);
  plus.addEventListener('mousedown', (event) => {
    event.preventDefault();
    const pos = FLOW.handlePos;
    const node = pos == null ? null : FLOW.editor.state.doc.nodeAt(pos);
    if (!node) return;
    const after = pos + node.nodeSize;
    const empty = node.type.name === 'paragraph' && !node.content.size;
    let tr = FLOW.editor.state.tr;
    let at = pos + 1;
    if (!empty) {
      tr = tr.insert(after, FLOW.editor.schema.nodes.paragraph.create());
      at = after + 1;
    }
    tr = tr.insertText('/', at);
    tr = tr.setSelection(TT.TextSelection.create(tr.doc, at + 1));
    FLOW.editor.view.dispatch(tr);
    FLOW.editor.commands.focus();
    flowSlashCheck();
  });
  grip.addEventListener('dragstart', (event) => {
    const pos = FLOW.handlePos;
    if (pos == null) return;
    const view = FLOW.editor.view;
    const sel = TT.NodeSelection.create(view.state.doc, pos);
    view.dispatch(view.state.tr.setSelection(sel));
    const slice = sel.content();
    view.dragging = { slice, move: true };
    const dom = view.nodeDOM(pos);
    event.dataTransfer.effectAllowed = 'copyMove';
    event.dataTransfer.setData('text/plain', view.state.doc.textBetween(pos, pos + sel.node.nodeSize, '\n'));
    if (dom) event.dataTransfer.setDragImage(dom, 0, 0);
  });
  grip.addEventListener('click', (event) => {
    event.preventDefault();
    const pos = FLOW.handlePos;
    if (pos == null) return;
    const node = FLOW.editor.state.doc.nodeAt(pos);
    if (!node) return;
    const textLike = ['paragraph', 'heading', 'blockquote', 'bulletList', 'orderedList'].includes(node.type.name);
    const into = (value) => () => {
      FLOW.editor.chain().setTextSelection(pos + 1).run();
      if (value === 'bullet') FLOW.editor.chain().focus().toggleBulletList().run();
      else if (value === 'ordered') FLOW.editor.chain().focus().toggleOrderedList().run();
      else flowSetBlock(value);
    };
    const items = [];
    if (textLike) {
      items.push(
        { label: 'Text', on: node.type.name === 'paragraph', run: into('p') },
        { label: 'Heading', cls: 'st-h1', on: node.type.name === 'heading' && node.attrs.level === 1, run: into('h1') },
        { label: 'Sub-heading', cls: 'st-h2', on: node.type.name === 'heading' && node.attrs.level === 2, run: into('h2') },
        { label: 'Sub-sub-heading', cls: 'st-h3', on: node.type.name === 'heading' && node.attrs.level === 3, run: into('h3') },
        { label: 'Bullet list', on: node.type.name === 'bulletList', run: into('bullet') },
        { label: 'Numbered list', on: node.type.name === 'orderedList', run: into('ordered') },
        { label: 'Quote', cls: 'st-quote', on: node.type.name === 'blockquote', run: into('quote') },
      );
    }
    if (node.type.name === 'heading') items.push(...flowHeadingItems(pos, node));
    items.push(
      { label: 'Move up', cls: 'sep-top', run: () => flowMoveNode(pos, -1) },
      { label: 'Move down', run: () => flowMoveNode(pos, 1) },
      { label: 'Duplicate', run: () => flowDuplicate(pos) },
      { label: 'Delete', cls: 'danger', run: () => flowDelete(pos) },
    );
    flowMenu(grip, items);
  });
  FLOW.sheet.addEventListener('mousemove', (event) => {
    if (event.target.closest('.flow-handle, .note-rail')) return;
    const doc = FLOW.editor.view.dom;
    const rect = doc.getBoundingClientRect();
    const spot = FLOW.editor.view.posAtCoords({ left: Math.max(rect.left + 4, Math.min(event.clientX, rect.right - 4)), top: event.clientY });
    if (!spot) return;
    const $pos = FLOW.editor.state.doc.resolve(spot.inside >= 0 ? spot.inside : spot.pos);
    const pos = $pos.depth ? $pos.before(1) : spot.inside >= 0 ? spot.inside : null;
    if (pos == null) return;
    const node = FLOW.editor.state.doc.nodeAt(pos);
    const dom = FLOW.editor.view.nodeDOM(pos);
    if (!node || !dom || !dom.getBoundingClientRect) return;
    FLOW.handlePos = pos;
    const box = dom.getBoundingClientRect();
    const sheet = FLOW.sheet.getBoundingClientRect();
    const zoom = flowZoom();
    const line = node.type.name === 'figureBlock' ? 18 : Math.min(box.height / zoom, parseFloat(getComputedStyle(dom).lineHeight) || 24);
    FLOW.handle.style.top = `${(box.top - sheet.top) / zoom + line / 2 - 13}px`;
    FLOW.handle.style.left = `${(box.left - sheet.left) / zoom - 58}px`;
    FLOW.handle.classList.add('on');
  });
  FLOW.sheet.addEventListener('mouseleave', () => FLOW.handle.classList.remove('on'));
}

function flowSelectionChanged(force = false) {
  const sel = FLOW.editor.state.selection;
  flowPaintBar();
  const picked = flowSelectedWords();
  if (picked || FLOW.pickedWords) {
    FLOW.pickedWords = picked;
    updatePill();
  }
  if (sel instanceof TT.NodeSelection && sel.node.type.name === 'figureBlock') {
    let entry = FLOW.map.find((item) => item && item.uid === sel.node.attrs.uid);
    if (!entry) {
      flowCommit();
      entry = FLOW.map.find((item) => item && item.uid === sel.node.attrs.uid);
    }
    const wanted = force === true || FLOW.openNext;
    FLOW.openNext = false;
    if (!wanted && !(S.panel && S.panel.range && S.panel.range.uid)) return;
    if (entry && (!S.panel || S.panel.range.uid !== entry.uid)) {
      S.sel = null;
      openPanel(flowRangeFor(entry));
    }
    return;
  }
  if (S.panel && S.panel.range && S.panel.range.uid) closePanel();
}

function flowDomFor(uid) {
  if (!uid || !FLOW.editor) return null;
  let found = null;
  FLOW.editor.state.doc.forEach((node, offset) => {
    if (!found && node.attrs && node.attrs.uid === uid) found = FLOW.editor.view.nodeDOM(offset);
  });
  return found;
}

function flowMoveNode(pos, direction) {
  const { state } = FLOW.editor;
  const node = state.doc.nodeAt(pos);
  if (!node) return false;
  const $pos = state.doc.resolve(pos);
  const index = $pos.index(0);
  const target = index + direction;
  if (target < 0 || target >= state.doc.childCount) return false;
  const other = state.doc.child(target);
  let tr = state.tr.delete(pos, pos + node.nodeSize);
  const insertAt = direction < 0 ? pos - other.nodeSize : pos + other.nodeSize;
  tr = tr.insert(insertAt, node);
  if (node.type.name === 'figureBlock') tr = tr.setSelection(TT.NodeSelection.create(tr.doc, insertAt));
  else tr = tr.setSelection(TT.TextSelection.near(tr.doc.resolve(insertAt + 1)));
  FLOW.editor.view.dispatch(tr.scrollIntoView());
  return true;
}

function flowMoveCurrent(direction) {
  const { state } = FLOW.editor;
  const $from = state.selection.$from;
  const pos = state.selection instanceof TT.NodeSelection && $from.depth === 0 ? state.selection.from : $from.before(1);
  return flowMoveNode(pos, direction);
}

function flowDuplicate(pos) {
  const node = FLOW.editor.state.doc.nodeAt(pos);
  if (!node) return;
  const attrs = { ...node.attrs, uid: flowNextUid() };
  if (node.type.name === 'figureBlock') {
    const lines = String(node.attrs.src).split('\n');
    const end = lines.findIndex((line, index) => index > 0 && (line.trim() === '---' || line.trim() === ':::'));
    const at = lines.findIndex((line, index) => index > 0 && (end < 0 || index < end) && /^\s*id\s*:/i.test(line));
    if (at > 0) {
      const old = lines[at].replace(/^\s*id\s*:\s*/i, '').trim();
      const base = old.replace(/-\d+$/, '');
      const used = new Set(Object.keys(S.labels || {}).map((key) => key.split(':')[1]));
      FLOW.editor.state.doc.descendants((other) => {
        if (other.type.name !== 'figureBlock') return;
        const found = String(other.attrs.src).match(/^\s*id\s*:\s*(\S+)/im);
        if (found) used.add(found[1]);
      });
      let n = 2;
      while (used.has(`${base}-${n}`)) n += 1;
      lines[at] = `id: ${base}-${n}`;
      attrs.src = lines.join('\n');
    }
  }
  const copy = node.type.create(attrs, node.content, node.marks);
  const at = pos + node.nodeSize;
  const tr = FLOW.editor.state.tr.insert(at, copy);
  FLOW.editor.view.dispatch(tr.setSelection(TT.NodeSelection.create(tr.doc, at)).scrollIntoView());
}

function flowUsedIds() {
  const used = new Set();
  const source = String(S.source || '');
  for (const found of source.matchAll(/^\s*id\s*:\s*(\S+)/gim)) used.add(found[1]);
  for (const found of source.matchAll(/\{#([\w:-]+)/g)) used.add(found[1]);
  return used;
}

function flowFreshIds(src, used) {
  const fresh = (old) => {
    if (!used.has(old)) return old;
    const base = old.replace(/-\d+$/, '');
    let n = 2;
    while (used.has(`${base}-${n}`)) n += 1;
    used.add(`${base}-${n}`);
    return `${base}-${n}`;
  };
  return String(src)
    .replace(/^(\s*id\s*:\s*)(\S+)/gim, (whole, lead, old) => `${lead}${fresh(old)}`)
    .replace(/\{#([\w:-]+)/g, (whole, old) => `{#${fresh(old)}`);
}

function flowPastedIds(slice) {
  const used = flowUsedIds();
  let changed = false;
  const fix = (fragment) => {
    const nodes = [];
    fragment.forEach((node) => {
      if (node.type.name === 'figureBlock') {
        const src = String(node.attrs.src);
        const next = flowFreshIds(src, used);
        if (next !== src) {
          changed = true;
          nodes.push(node.type.create({ ...node.attrs, src: next, uid: flowNextUid() }, node.content, node.marks));
          return;
        }
      }
      nodes.push(node.content.size ? node.copy(fix(node.content)) : node);
    });
    return fragment.constructor.from(nodes);
  };
  const content = fix(slice.content);
  return changed ? new slice.constructor(content, slice.openStart, slice.openEnd) : slice;
}

function flowDelete(pos) {
  const node = FLOW.editor.state.doc.nodeAt(pos);
  if (!node) return;
  closePanel();
  FLOW.editor.view.dispatch(FLOW.editor.state.tr.delete(pos, pos + node.nodeSize));
  FLOW.editor.commands.focus();
  toast('Deleted. Ctrl+Z to undo');
}

function flowWithId(lines) {
  const head = (lines[0] || '').trim().match(FLOW_DIRECTIVE);
  if (!head) return lines;
  const name = head[1].toLowerCase();
  const schema = typeof schemaOf === 'function' ? schemaOf(name) : null;
  if (!schema || !schema.keys || !('id' in schema.keys)) return lines;
  const end = lines.findIndex((line, index) => index > 0 && (line.trim() === '---' || line.trim() === ':::'));
  const options = lines.slice(1, end > 0 ? end : lines.length);
  if (options.some((line) => /^\s*id\s*:/i.test(line))) return lines;
  const used = new Set(Object.keys(S.labels || {}).map((key) => key.split(':')[1]));
  const words = (options.find((line) => /^\s*caption\s*:/i.test(line)) || '').replace(/^\s*caption\s*:\s*/i, '').toLowerCase().match(/[a-z0-9]+/g) || [];
  const stop = new Set(['figure', 'caption', 'table', 'chart', 'the', 'a', 'of', 'and', 'in', 'to']);
  let base = words.filter((word) => !stop.has(word)).slice(0, 2).join('-') || name;
  if (!/^[a-z]/.test(base)) base = `${name}-${base}`;
  let ident = base;
  let n = 2;
  while (used.has(ident) || new RegExp(`^\\s*id\\s*:\\s*${ident}\\s*$`, 'm').test(S.source)) {
    ident = `${base}-${n}`;
    n += 1;
  }
  return [lines[0], `id: ${ident}`, ...lines.slice(1)];
}

function flowHeadingItems(pos, node) {
  const tail = node.attrs.tail || '';
  const has = (flag) => new RegExp(`(^|[\\s{])${flag}(?=[\\s}])`).test(tail);
  const toggle = (flags, on) => () => {
    const drop = [flags].flat();
    const inner = tail.replace(/^\{|\}$/g, '').split(/\s+/).filter((part) => part && !drop.includes(part) && !(drop.includes('nonumber') && part === 'unnumbered'));
    if (on) inner.push(drop[0]);
    const next = inner.length ? `{${inner.join(' ')}}` : '';
    FLOW.editor.view.dispatch(FLOW.editor.state.tr.setNodeMarkup(pos, null, { ...node.attrs, tail: next }));
  };
  const numbered = !has('nonumber') && !has('unnumbered');
  const mode = String((S.settings || {})['contents-words'] || '').toLowerCase();
  const byDefault = mode === 'all' || (['sections', 'yes', 'on', 'true'].includes(mode) && node.attrs.level === 1);
  const counted = has('words') || (byDefault && !has('nowords'));
  const listed = !has('notoc');
  const after = String((S.settings || {})['heading-words'] || '').toLowerCase();
  const afterByDefault = after === 'all' || (['sections', 'yes', 'on', 'true'].includes(after) && node.attrs.level === 1);
  const shownAfter = has('showwords') || (afterByDefault && !has('hidewords'));
  const shortName = ((tail.match(/\btoc="([^"]*)"/) || [])[1] || '').trim();
  const breaks = node.attrs.level === 1 && !/^(no|off|false)$/i.test(String((S.settings || {})['section-breaks'] || 'yes'));
  const ownPage = breaks ? !has('samepage') && !has('nobreak') : has('newpage') || has('pagebreak');
  const refresh = () => {
    const now = FLOW.editor.state.doc.nodeAt(pos);
    return now && now.type.name === 'heading' ? flowHeadingItems(pos, now) : [];
  };
  return [
    { key: 'newpage', label: 'Starts a new page', check: ownPage, keep: true, refresh, cls: 'sep-top', run: breaks ? toggle(['samepage', 'nobreak'], ownPage) : toggle(['newpage', 'pagebreak'], !ownPage) },
    { key: 'number', label: 'Numbered', check: numbered, keep: true, refresh, run: toggle('nonumber', numbered) },
    { key: 'toc', label: 'In contents', check: listed, keep: true, refresh, run: toggle('notoc', listed) },
    ...(node.attrs.level === 1 ? [{ key: 'count', label: 'Counts toward the word limit', check: !has('nocount'), keep: true, refresh, run: toggle('nocount', !has('nocount')) }] : []),
    ...(node.attrs.level <= 2 && listed ? [{
      key: 'words',
      label: 'Word count in contents',
      check: counted,
      keep: true,
      refresh,
      run: () => {
        const inner = tail.replace(/^\{|\}$/g, '').split(/\s+/).filter((part) => part && part !== 'words' && part !== 'nowords');
        if (counted && byDefault) inner.push('nowords');
        if (!counted && !byDefault) inner.push('words');
        FLOW.editor.view.dispatch(FLOW.editor.state.tr.setNodeMarkup(pos, null, { ...node.attrs, tail: inner.length ? `{${inner.join(' ')}}` : '' }));
      },
    }] : []),
    ...(node.attrs.level <= 2 ? [{
      key: 'hwords',
      label: 'Word count after the heading',
      check: shownAfter,
      keep: true,
      refresh,
      run: () => {
        const inner = tail.replace(/^\{|\}$/g, '').split(/\s+/).filter((part) => part && part !== 'showwords' && part !== 'hidewords');
        if (shownAfter && afterByDefault) inner.push('hidewords');
        if (!shownAfter && !afterByDefault) inner.push('showwords');
        FLOW.editor.view.dispatch(FLOW.editor.state.tr.setNodeMarkup(pos, null, { ...node.attrs, tail: inner.length ? `{${inner.join(' ')}}` : '' }));
      },
    }] : []),
    ...(node.attrs.level <= 2 && listed ? [{
      key: 'tocname',
      label: shortName ? `Name in contents: ${shortName.length > 24 ? `${shortName.slice(0, 24)}…` : shortName}` : 'Name in contents…',
      run: () => {
        const dom = FLOW.editor.view.nodeDOM(pos);
        flowInputPop(dom || flowCaretAnchor(), {
          value: shortName || node.textContent.trim(),
          placeholder: 'Text shown in the contents',
          onDone: (text) => {
            const now = FLOW.editor.state.doc.nodeAt(pos);
            if (!now || now.type.name !== 'heading') return;
            const clean = text.trim().replace(/"/g, '”');
            const rest = (now.attrs.tail || '').replace(/^\{|\}$/g, '').replace(/\s*\btoc="[^"]*"/g, '').trim();
            const keepIt = clean && clean !== now.textContent.trim();
            const inner = [rest, keepIt ? `toc="${clean}"` : ''].filter(Boolean).join(' ');
            FLOW.editor.view.dispatch(FLOW.editor.state.tr.setNodeMarkup(pos, null, { ...now.attrs, tail: inner ? `{${inner}}` : '' }));
            FLOW.editor.commands.focus();
          },
        });
      },
    }] : []),
  ];
}

function flowInsertBlocks(lines, kind) {
  const blocks = flowBlocks(flowWithId(lines), 0);
  if (!blocks.length) return;
  const doc = flowDocFrom(blocks);
  const nodes = [];
  doc.forEach((node) => nodes.push(node.type.name === 'figureBlock' ? node.type.create({ ...node.attrs, uid: flowNextUid() }) : node));
  const { state } = FLOW.editor;
  const $from = state.selection.$from;
  let at;
  let replace = null;
  if (state.selection instanceof TT.NodeSelection && $from.depth === 0) at = state.selection.to;
  else {
    const top = $from.node(1);
    const start = $from.before(1);
    if (top && top.type.name === 'paragraph' && !top.textContent.trim() && !top.childCount) replace = { from: start, to: start + top.nodeSize };
    at = start + (top ? top.nodeSize : 0);
  }
  let tr = state.tr;
  if (replace) {
    tr = tr.replaceWith(replace.from, replace.to, nodes);
    at = replace.from;
  } else tr = tr.insert(at, nodes);
  const first = nodes[0];
  const last = nodes[nodes.length - 1];
  const after = at + nodes.reduce((sum, node) => sum + node.nodeSize, 0);
  if (last.type.name === 'figureBlock' && after >= tr.doc.content.size) tr = tr.insert(after, state.schema.nodes.paragraph.create());
  if (first.type.name === 'figureBlock') {
    tr = tr.setSelection(TT.NodeSelection.create(tr.doc, at));
    FLOW.reveal = { uid: first.attrs.uid, until: Date.now() + 8000 };
    FLOW.openNext = !['pagebreak', 'blank', 'spacer', 'contents', 'list-of-figures', 'list-of-tables', 'wc-start', 'wc-end'].includes(first.attrs.kind);
  } else {
    const textEnd = at + first.nodeSize - 1;
    tr = tr.setSelection(TT.TextSelection.create(tr.doc, at + 1, Math.max(at + 1, textEnd)));
  }
  FLOW.editor.view.dispatch(tr.scrollIntoView());
  FLOW.editor.commands.focus();
  flowGlow(at);
}

function flowGlow(pos) {
  requestAnimationFrame(() => {
    const dom = FLOW.editor.view.nodeDOM(pos);
    if (!dom || !dom.classList) return;
    dom.classList.add('flow-new');
    setTimeout(() => dom.classList.remove('flow-new'), 1200);
  });
}

function flowChartTable(rows) {
  const cells = (row) => row.trim().replace(/^\|/, '').replace(/\|$/, '').split('|').map((cell) => cell.trim());
  const grid = rows.filter((row, index) => index !== 1).map(cells);
  const width = Math.max(...grid.map((row) => row.length));
  grid.forEach((row) => { while (row.length < width) row.push(''); });
  const marks = new Set(['<<', '>>', '^^']);
  const twoRows = grid.length > 2 && grid[1].some((cell) => cell === '^^') && grid[0].some((cell) => cell === '<<');
  const top = grid[0].map((cell, c) => {
    let k = c;
    while (k > 0 && grid[0][k] === '<<') k -= 1;
    return grid[0][k];
  });
  let header = top.map((name, c) => {
    if (!twoRows) return marks.has(name) ? '' : name;
    const sub = grid[1][c];
    if (!sub || marks.has(sub)) return name;
    return grid[0][c] === '<<' || (grid[0][c + 1] === '<<') ? `${name} ${sub}` : sub;
  });
  let body = grid.slice(twoRows ? 2 : 1).map((row) => row.map((cell) => (marks.has(cell) ? '' : cell)));
  const keep = header.map((_, c) => c === 0 || body.some((row) => row[c]));
  header = header.filter((_, c) => keep[c]);
  body = body.map((row) => row.filter((_, c) => keep[c]));
  const line = (row) => `| ${row.join(' | ')} |`;
  const clean = [line(header), `|${header.map(() => '--:').join('|')}|`, ...body.map(line)];
  return { clean, header, first: body.map((row) => row[0] || '') };
}

async function flowInsertTemplate(template) {
  conceal($('#palette'));
  flowSlashClose(true);
  if (template.upload) {
    const file = await pickFile('image/*');
    if (!file) return;
    const path = await upload(file);
    if (path) flowInsertBlocks([':::figure', `src: ${path}`, 'caption: Figure caption.', 'width: 70%', ':::'], 'figure');
    return;
  }
  if (template.kind === 'bibliography') {
    const title = citationTitle(headerValue('citations') || S.settings.citations);
    flowInsertBlocks([`# ${title} {nonumber}`, '', ...template.lines], 'heading');
    return;
  }
  let lines = template.lines.slice();
  if (template.kind === 'chart') {
    const rows = flowTableAbove();
    if (rows) {
      const { clean, header, first } = flowChartTable(rows);
      const numeric = first.length && first.every((cell) => /^-?[\d.,]+$/.test(cell));
      const mean = header.slice(1).find((name) => /\b(mean|average)\b/i.test(name));
      const spread = header.slice(1).find((name) => /uncertaint|±|\bsd\b|standard deviation|error/i.test(name));
      const named = header.length === 2 && header[1] ? [`ylabel: ${header[1]}`] : mean ? [`y: ${mean}`, `ylabel: ${mean}`, ...(spread ? [`yerr: ${spread}`] : [])] : [];
      lines = [':::chart', `type: ${numeric ? 'line' : 'bar'}`, `x: ${header[0] || 'x'}`, `xlabel: ${header[0] || 'x'}`, ...named, 'caption: Chart caption.', '---', ...clean, ':::'];
      toast('Made the chart from your table above. Click it to change it.');
    }
  }
  if (template.kind === 'heading' || template.kind === 'para' || template.kind === 'list' || template.kind === 'quote') {
    flowInsertText(template.kind, lines);
    return;
  }
  flowInsertBlocks(lines, template.kind);
}

function flowTableAbove() {
  const { state } = FLOW.editor;
  const limit = state.selection.from;
  let found = null;
  let since = 0;
  state.doc.forEach((node, offset) => {
    if (offset >= limit) return;
    since += 1;
    if (node.type.name === 'heading') found = null;
    if (found && since > 3) found = null;
    if (node.type.name !== 'figureBlock' || !['table', 'pipetable'].includes(node.attrs.kind)) return;
    since = 0;
    const body = flowLines(node.attrs.src);
    const cut = body.indexOf('---');
    const rows = (cut >= 0 ? body.slice(cut + 1) : body).filter((line) => /^\s*\|.*\|\s*$/.test(line));
    if (rows.length >= 3 && /^\s*\|[\s:|-]+\|\s*$/.test(rows[1])) found = rows;
  });
  return found;
}

function flowInsertText(kind, lines) {
  const chain = FLOW.editor.chain().focus();
  const level = (lines[0] || '').match(/^(#{1,3})\s/);
  const { state } = FLOW.editor;
  const $from = state.selection.$from;
  const top = $from.depth ? $from.node(1) : null;
  const empty = top && top.type.name === 'paragraph' && !top.textContent.trim();
  if (!empty) {
    const end = $from.depth ? $from.after(1) : state.selection.to;
    chain.insertContentAt(end, { type: 'paragraph' }).setTextSelection(end + 1);
  }
  if (kind === 'heading' && level) chain.setNode('heading', { level: level[1].length });
  else if (kind === 'list') chain.toggleBulletList();
  else if (kind === 'quote') chain.toggleBlockquote();
  chain.run();
}

function flowWordLists(html) {
  if (!/mso-list|MsoListParagraph/i.test(html)) return html;
  const doc = new DOMParser().parseFromString(html.replace(/<!\[if !supportLists\]>|<!\[endif\]>/gi, ''), 'text/html');
  let stack = [];
  [...doc.body.querySelectorAll('p')].forEach((p) => {
    const style = p.getAttribute('style') || '';
    const item = /MsoListParagraph/i.test(p.className || '') || /mso-list:\s*l\d+\s+level\d+/i.test(style);
    if (!item) {
      stack = [];
      return;
    }
    const level = Math.max(1, Number((style.match(/level(\d+)/i) || [0, 1])[1]));
    const marker = [...p.querySelectorAll('span')].find((span) => /mso-list:\s*ignore/i.test(span.getAttribute('style') || ''));
    const mark = marker ? marker.textContent.replace(/\s+/g, ' ').trim() : '';
    if (marker) marker.remove();
    const ordered = /^[(\[]?([0-9]+|[ivxlcdm]+|[a-z])[.)\]]$/i.test(mark);
    const li = doc.createElement('li');
    const inner = doc.createElement('p');
    inner.append(...p.childNodes);
    li.append(inner);
    while (stack.length > level) stack.pop();
    let top = stack[stack.length - 1];
    if (stack.length === level && top && top.tagName !== (ordered ? 'OL' : 'UL')) {
      stack.pop();
      top = stack[stack.length - 1];
    }
    if (stack.length < level) {
      const list = doc.createElement(ordered ? 'ol' : 'ul');
      if (top && top.lastElementChild) top.lastElementChild.append(list);
      else p.before(list);
      stack.push(list);
      while (stack.length < level) {
        const deeper = doc.createElement(ordered ? 'ol' : 'ul');
        list.append(deeper);
        stack.push(deeper);
      }
      top = stack[stack.length - 1];
    }
    top.append(li);
    p.remove();
  });
  return doc.body.innerHTML;
}

function flowPlainHtml(text) {
  const esc = (value) => value.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
  const bullet = /^\s*(?:[-*\u2022\u25aa\u2013])\s+/;
  const number = /^\s*\d+[.)]\s+/;
  return text.replace(/\r\n?/g, '\n').split(/\n\s*\n/).map((chunk) => {
    const lines = chunk.split('\n').filter((line) => line.trim());
    if (!lines.length) return '';
    if (lines.every((line) => bullet.test(line))) return `<ul>${lines.map((line) => `<li><p>${esc(line.replace(bullet, ''))}</p></li>`).join('')}</ul>`;
    if (lines.every((line) => number.test(line))) return `<ol>${lines.map((line) => `<li><p>${esc(line.replace(number, ''))}</p></li>`).join('')}</ol>`;
    const short = lines.length > 2 && lines.every((line) => line.trim().length < 40);
    if (short) return lines.map((line) => `<p>${esc(line.trim())}</p>`).join('');
    const paras = [];
    let current = '';
    lines.forEach((line) => {
      current = current ? `${current} ${line.trim()}` : line.trim();
      if (/[.!?:;"”)]$/.test(line.trim())) {
        paras.push(current);
        current = '';
      }
    });
    if (current) paras.push(current);
    return paras.map((text) => `<p>${esc(text)}</p>`).join('');
  }).join('');
}

function flowPastePlain(view, event) {
  const data = event.clipboardData;
  if (!data || data.types.includes('text/html') || data.types.includes('application/x-essay-block') || data.types.includes('application/x-essay-inline')) return false;
  const text = data.getData('text/plain');
  if (!text || !/\n/.test(text.trim())) return false;
  const { $from } = view.state.selection;
  if ($from.parent.type.spec.code || $from.parent.type.name === 'codeBlock') return false;
  event.preventDefault();
  view.pasteHTML(flowPlainHtml(text));
  return true;
}

function flowPasteFiles(event) {
  const files = [...((event.clipboardData && event.clipboardData.files) || [])].filter((file) => file.type.startsWith('image/'));
  if (!files.length) return false;
  event.preventDefault();
  files.forEach(async (file) => {
    const path = await upload(file);
    if (path) flowInsertBlocks([':::figure', `src: ${path}`, 'caption: Figure caption.', 'width: 70%', ':::'], 'figure');
  });
  return true;
}

function flowDropFiles(view, event) {
  const files = [...((event.dataTransfer && event.dataTransfer.files) || [])].filter((file) => file.type.startsWith('image/'));
  if (!files.length) return false;
  event.preventDefault();
  const spot = view.posAtCoords({ left: event.clientX, top: event.clientY });
  if (spot) FLOW.editor.commands.setTextSelection(spot.pos);
  files.forEach(async (file) => {
    const path = await upload(file);
    if (path) flowInsertBlocks([':::figure', `src: ${path}`, 'caption: Figure caption.', 'width: 70%', ':::'], 'figure');
  });
  return true;
}

function flowAlign(value) {
  const editor = FLOW.editor;
  const { state } = editor;
  const justified = !/^(no|off|false)$/i.test(String((S.settings || {}).justify || 'yes'));
  const base = justified ? 'justify' : 'left';
  let tr = state.tr;
  state.doc.nodesBetween(state.selection.from, state.selection.to, (node, pos) => {
    if (node.type.name !== 'paragraph') return true;
    const $pos = state.doc.resolve(pos);
    if ($pos.depth !== 0) return false;
    const opts = (node.attrs.opts || []).filter((line) => !line.toLowerCase().startsWith('align:'));
    if (value !== base) opts.unshift(`align: ${value}`);
    tr = tr.setNodeMarkup(pos, null, { ...node.attrs, opts: opts.length ? opts : null });
    return false;
  });
  if (tr.docChanged) editor.view.dispatch(tr);
  flowPaintBar();
  return true;
}

function flowCurrentAlign() {
  const { $from } = FLOW.editor.state.selection;
  const top = $from.depth ? $from.node(1) : null;
  const justified = !/^(no|off|false)$/i.test(String((S.settings || {}).justify || 'yes'));
  if (!top || top.type.name !== 'paragraph') return justified ? 'justify' : 'left';
  return flowOptValue(top.attrs.opts, 'align') || (justified ? 'justify' : 'left');
}

function flowFmtAt() {
  const { state } = FLOW.editor;
  const marks = state.selection.empty ? state.storedMarks || state.selection.$from.marks() : [];
  if (!state.selection.empty) {
    state.doc.nodesBetween(state.selection.from, state.selection.to, (node) => {
      if (node.isText) node.marks.forEach((mark) => marks.push(mark));
    });
  }
  const fmt = marks.find((mark) => mark.type.name === 'fmt');
  return fmt ? attrList(fmt.attrs.attrs) : [];
}

function flowSetFmt(key, value) {
  const editor = FLOW.editor;
  const { state } = editor;
  const type = state.schema.marks.fmt;
  const merge = (list) => {
    const kept = list.filter((item) => item.key !== key && item.flag !== key);
    if (value) kept.push(value === true ? { flag: key } : { key, value });
    return attrString(kept);
  };
  if (state.selection.empty) {
    const marks = state.storedMarks || state.selection.$from.marks();
    const old = marks.find((mark) => mark.type === type);
    const attrs = merge(old ? attrList(old.attrs.attrs) : []);
    let tr = state.tr;
    if (old) tr = tr.removeStoredMark(old);
    if (attrs) tr = tr.addStoredMark(type.create({ attrs }));
    editor.view.dispatch(tr);
    editor.commands.focus();
    return;
  }
  let tr = state.tr;
  const { from, to } = state.selection;
  state.doc.nodesBetween(from, to, (node, pos) => {
    if (!node.isText) return true;
    const a = Math.max(from, pos);
    const b = Math.min(to, pos + node.nodeSize);
    const old = node.marks.filter((mark) => mark.type === type);
    const attrs = merge(old.length ? attrList(old.map((mark) => mark.attrs.attrs).join(' ')) : []);
    old.forEach((mark) => {
      tr = tr.removeMark(a, b, mark);
    });
    if (attrs) tr = tr.addMark(a, b, type.create({ attrs }));
    return false;
  });
  editor.view.dispatch(tr);
  editor.commands.focus();
}

function flowClearFormat() {
  FLOW.editor.chain().focus().unsetAllMarks().run();
}

function flowBlockType() {
  const { $from } = FLOW.editor.state.selection;
  for (let depth = $from.depth; depth > 0; depth -= 1) {
    const node = $from.node(depth);
    if (node.type.name === 'heading') return `h${node.attrs.level}`;
    if (node.type.name === 'blockquote') return 'quote';
    if (node.type.name === 'bulletList') return 'bullet';
    if (node.type.name === 'orderedList') return 'ordered';
  }
  return 'p';
}

function flowSetBlock(value) {
  const chain = FLOW.editor.chain().focus();
  const now = flowBlockType();
  if (now === 'quote' && value !== 'quote') chain.toggleBlockquote();
  if (value === 'p') chain.setParagraph();
  else if (value === 'quote') {
    if (now !== 'quote') chain.setParagraph().toggleBlockquote();
  } else chain.setNode('heading', { level: Number(value.slice(1)) });
  chain.run();
}
