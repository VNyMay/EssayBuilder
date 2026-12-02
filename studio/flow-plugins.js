const FLOW_FIND_KEY = new TT.PluginKey('flowFind');
const FLOW_NUM_KEY = new TT.PluginKey('flowNum');

function flowFindMatches(doc, term, caseSensitive) {
  const out = [];
  if (!term) return out;
  const needle = caseSensitive ? term : term.toLowerCase();
  doc.descendants((node, pos) => {
    if (!node.isTextblock) return true;
    let text = '';
    const at = [];
    node.forEach((child, offset) => {
      if (child.isText) {
        for (let i = 0; i < child.text.length; i += 1) at.push(pos + 1 + offset + i);
        text += child.text;
      } else {
        at.push(pos + 1 + offset);
        text += '￼';
      }
    });
    const hay = caseSensitive ? text : text.toLowerCase();
    let index = hay.indexOf(needle);
    while (index >= 0) {
      out.push({ from: at[index], to: at[index + needle.length - 1] + 1 });
      index = hay.indexOf(needle, index + Math.max(1, needle.length));
    }
    return false;
  });
  return out;
}

const FlowFind = () => TT.Extension.create({
  name: 'flowFind',
  addProseMirrorPlugins() {
    return [new TT.Plugin({
      key: FLOW_FIND_KEY,
      state: {
        init: () => ({ term: '', cs: false, index: 0, matches: [], deco: TT.DecorationSet.empty }),
        apply(tr, old, _, state) {
          const meta = tr.getMeta(FLOW_FIND_KEY);
          if (!meta && !tr.docChanged) return old;
          const next = { ...old, ...(meta || {}) };
          next.matches = flowFindMatches(state.doc, next.term, next.cs);
          if (meta && typeof meta.from === 'number') {
            const ahead = next.matches.findIndex((match) => match.from >= meta.from);
            next.index = ahead >= 0 ? ahead : 0;
          }
          delete next.from;
          if (next.index >= next.matches.length) next.index = 0;
          next.deco = TT.DecorationSet.create(state.doc, next.matches.map((match, i) => TT.Decoration.inline(match.from, match.to, { class: i === next.index ? 'find-hit now' : 'find-hit' })));
          return next;
        },
      },
      props: {
        decorations(state) {
          return FLOW_FIND_KEY.getState(state).deco;
        },
      },
    })];
  },
});

const FLOW_UNITS_KEY = new TT.PluginKey('flowUnits');
const FLOW_UNIT_RX = new RegExp(String.raw`(?<![\p{L}\p{N}_.,])\d+(?:[.,]\d+)* (?:%|°C|°F|°|K|nm|µm|μm|mm|cm|m|km|mg|g|kg|µg|μg|ms|s|min|h|mL|ml|L|dm³|cm³|m³|m²|cm²|km²|mol|mmol|M|mM|J|kJ|MJ|W|kW|MW|N|kN|Pa|kPa|atm|Hz|kHz|MHz|GHz|V|mV|mA|Ω|kΩ|dB|ppm|KB|MB|GB|TB|kB|bit|bits|bytes|px|USD|EUR|GBP)(?![\p{L}\p{N}_²³])`, 'gu');

const FLOW_POWER_RX = /(?<=[A-Za-z0-9)°])\^(-?\d+(?:\.\d+)?)(?![\w^]|\.\d)/g;

function flowUnitDecos(node, pos) {
  const out = [];
  node.forEach((child, offset) => {
    if (!child.isText || !/\d |\^/.test(child.text)) return;
    FLOW_UNIT_RX.lastIndex = 0;
    let match = FLOW_UNIT_RX.exec(child.text);
    while (match) {
      const from = pos + 1 + offset + match.index;
      out.push(TT.Decoration.inline(from, from + match[0].length, { class: 'unit-keep' }));
      match = FLOW_UNIT_RX.exec(child.text);
    }
    FLOW_POWER_RX.lastIndex = 0;
    match = FLOW_POWER_RX.exec(child.text);
    while (match) {
      const from = pos + 1 + offset + match.index;
      out.push(TT.Decoration.inline(from, from + 1, { class: 'pow-hat' }));
      out.push(TT.Decoration.inline(from + 1, from + match[0].length, { nodeName: 'sup', class: 'pow' }));
      match = FLOW_POWER_RX.exec(child.text);
    }
  });
  return out;
}

function flowUnitsAll(doc) {
  const out = [];
  doc.descendants((node, pos) => {
    if (!node.isTextblock) return true;
    out.push(...flowUnitDecos(node, pos));
    return false;
  });
  return TT.DecorationSet.create(doc, out);
}

const FlowUnits = () => TT.Extension.create({
  name: 'flowUnits',
  addProseMirrorPlugins() {
    return [new TT.Plugin({
      key: FLOW_UNITS_KEY,
      state: {
        init: (_, state) => flowUnitsAll(state.doc),
        apply(tr, old, _, state) {
          if (!tr.docChanged) return old;
          if (tr.steps.length > 6) return flowUnitsAll(state.doc);
          let set = old.map(tr.mapping, tr.doc);
          const ranges = [];
          tr.mapping.maps.forEach((map, index) => {
            map.forEach((oldStart, oldEnd, newStart, newEnd) => {
              let from = newStart;
              let to = newEnd;
              tr.mapping.maps.slice(index + 1).forEach((later) => {
                from = later.map(from, -1);
                to = later.map(to, 1);
              });
              ranges.push([from, to]);
            });
          });
          ranges.forEach(([from, to]) => {
            state.doc.nodesBetween(Math.max(0, from), Math.min(state.doc.content.size, to), (node, pos) => {
              if (!node.isTextblock) return true;
              const end = pos + node.nodeSize;
              set = set.remove(set.find(pos, end)).add(state.doc, flowUnitDecos(node, pos));
              return false;
            });
          });
          return set;
        },
      },
      props: {
        decorations(state) {
          return FLOW_UNITS_KEY.getState(state);
        },
      },
    })];
  },
});

const FLOW_PAGES_KEY = new TT.PluginKey('flowPages');

const FlowPages = () => TT.Extension.create({
  name: 'flowPages',
  addProseMirrorPlugins() {
    return [new TT.Plugin({
      key: FLOW_PAGES_KEY,
      state: {
        init: () => TT.DecorationSet.empty,
        apply: (tr, old) => tr.getMeta(FLOW_PAGES_KEY) || old.map(tr.mapping, tr.doc),
      },
      props: {
        decorations(state) {
          return FLOW_PAGES_KEY.getState(state);
        },
      },
    })];
  },
});

const FLOW_RTL = /[֐-ࣿיִ-﷿ﹰ-﻿]/;
const FLOW_STRONG = /[A-Za-zÀ-ɏͰ-ϿЀ-ӿ]|[֐-ࣿיִ-﷿ﹰ-﻿]/;

function flowDirDeco(doc) {
  if (!FLOW_RTL.test(doc.textContent)) return TT.DecorationSet.empty;
  const deco = [];
  doc.forEach((node, offset) => {
    if (!node.isBlock || node.type.name === 'figureBlock') return;
    const first = (node.textContent.match(FLOW_STRONG) || [''])[0];
    if (first && FLOW_RTL.test(first)) deco.push(TT.Decoration.node(offset, offset + node.nodeSize, { dir: 'rtl' }));
  });
  return TT.DecorationSet.create(doc, deco);
}

const FlowDir = () => TT.Extension.create({
  name: 'flowDir',
  addProseMirrorPlugins() {
    const key = new TT.PluginKey('flowDir');
    return [new TT.Plugin({
      key,
      state: {
        init: (_, state) => flowDirDeco(state.doc),
        apply: (tr, old) => (tr.docChanged ? flowDirDeco(tr.doc) : old),
      },
      props: {
        decorations: (state) => key.getState(state),
      },
    })];
  },
});

const FlowFocus = () => TT.Extension.create({
  name: 'flowFocus',
  addProseMirrorPlugins() {
    return [new TT.Plugin({
      props: {
        decorations(state) {
          if (!document.documentElement.classList.contains('focus-mode')) return null;
          const { $from } = state.selection;
          if (!$from.depth) return null;
          const start = $from.before(1);
          return TT.DecorationSet.create(state.doc, [TT.Decoration.node(start, start + $from.node(1).nodeSize, { class: 'focus-now' })]);
        },
      },
    })];
  },
});

function flowHeadingNumbers(doc) {
  const set = S.settings || {};
  const on = !/^(no|off|false)$/i.test(String(set['heading-numbers'] || 'yes'));
  const out = [];
  const start = tabsCounters();
  let h1 = start.h1;
  let h2 = start.h2;
  let numbered = start.numbered;
  if (FLOW.editor) FLOW.editor.view.dom.style.counterReset = `fdef fthm flem fprop fcor fex frem fnote ${start.notes}`;
  doc.forEach((node, offset) => {
    if (node.type.name !== 'heading' || node.attrs.level === 3) return;
    const title = node.textContent.trim().toLowerCase();
    const flags = node.attrs.tail || '';
    const skip = /nonumber|unnumbered/.test(flags);
    if (node.attrs.level === 1) {
      const end = FLOW_END.some((word) => title.startsWith(word));
      numbered = on && !end && !FLOW_FRONT.has(title) && !skip;
      if (numbered) {
        h1 += 1;
        h2 = 0;
        out.push({ pos: offset + 1, text: String(h1) });
      }
    } else if (numbered && !skip) {
      h2 += 1;
      out.push({ pos: offset + 1, text: `${h1}.${h2}` });
    }
  });
  return out;
}

const FlowNumbers = () => TT.Extension.create({
  name: 'flowNumbers',
  addProseMirrorPlugins() {
    return [new TT.Plugin({
      key: FLOW_NUM_KEY,
      state: {
        init: (_, state) => flowNumberDeco(state.doc),
        apply: (tr, old, _, state) => (tr.docChanged || tr.getMeta(FLOW_NUM_KEY) ? flowNumberDeco(state.doc) : old),
      },
      props: {
        decorations(state) {
          return FLOW_NUM_KEY.getState(state);
        },
      },
    })];
  },
});

function flowNumberDeco(doc) {
  return TT.DecorationSet.create(doc, flowHeadingNumbers(doc).map((item) => {
    const parent = doc.resolve(item.pos).parent;
    const first = parent && parent.firstChild;
    const mark = first && first.marks.find((entry) => entry.type.name === 'fmt');
    const style = mark ? fmtStyle(attrList(mark.attrs.attrs)) : '';
    const size = (style.match(/font-size:[^;]+/) || [''])[0];
    return TT.Decoration.widget(item.pos, () => {
      const span = document.createElement('span');
      span.className = 'hnum';
      span.contentEditable = 'false';
      span.textContent = item.text;
      if (size) span.style.cssText = size;
      return span;
    }, { side: -1, key: `n${item.text}${size}` });
  }).concat(flowHeadingWordDecos(doc)));
}

function flowHeadingWordDecos(doc) {
  if (typeof flowSections !== 'function' || !FLOW.editor) return [];
  const mode = String((S.settings || {})['heading-words'] || '').toLowerCase();
  const all = mode === 'all';
  const sections = ['sections', 'yes', 'on', 'true'].includes(mode);
  const out = [];
  flowSections(doc).forEach((item) => {
    const node = doc.nodeAt(item.offset);
    if (!node || node.type.name !== 'heading' || item.level > 2) return;
    const tail = node.attrs.tail || '';
    const has = (flag) => new RegExp(`(^|[\\s{])${flag}(?=[\\s}])`).test(tail);
    const show = has('showwords') || (!item.out && !has('hidewords') && (all || (sections && item.level === 1)));
    if (!show) return;
    const text = ` - ${Number(item.words).toLocaleString('en')} ${item.words === 1 ? 'word' : 'words'}`;
    out.push(TT.Decoration.widget(item.offset + node.nodeSize - 1, () => {
      const span = document.createElement('span');
      span.className = 'hwords';
      span.contentEditable = 'false';
      span.textContent = text;
      return span;
    }, { side: 1, key: `w${item.offset}${text}` }));
  });
  return out;
}

function flowRenumber() {
  if (!FLOW.editor) return;
  FLOW.editor.view.dispatch(FLOW.editor.state.tr.setMeta(FLOW_NUM_KEY, true).setMeta('addToHistory', false));
}

function flowExtensions() {
  return [
    TT.StarterKit.configure({
      heading: false,
      paragraph: false,
      blockquote: false,
      codeBlock: false,
      horizontalRule: false,
      link: false,
      trailingNode: false,
      dropcursor: { color: 'var(--flow-accent, #1f7a3d)', width: 3 },
    }),
    FlowParagraph(),
    FlowHeading(),
    FlowQuote(),
    TT.Superscript,
    TT.Subscript,
    FlowFmt(),
    FlowLink(),
    FlowChip(),
    FlowChipText(),
    FlowFigure(),
    FlowCallout(),
    FlowKeys(),
    FlowFind(),
    FlowUnits(),
    FlowNumbers(),
    FlowFocus(),
    FlowDir(),
    FlowNotes(),
    FlowPages(),
    TT.Placeholder.configure({
      placeholder: ({ node, editor }) => {
        if (node.type.name === 'heading') return 'Heading';
        if (editor.state.doc.childCount === 1) return 'Start writing, or type / to insert';
        return 'Type / to insert';
      },
      showOnlyCurrent: true,
    }),
  ];
}

function flowMount() {
  if (FLOW.root && FLOW.editor) return;
  if (FLOW.root) FLOW.root.remove();
  FLOW.root = h('div', { id: 'flow', hidden: true });
  FLOW.front = h('div', { class: 'flow-front' });
  FLOW.sheet = h('div', { class: 'flow-sheet' });
  FLOW.marks = h('div', { class: 'flow-marks' });
  const host = h('div', { class: 'flow-host' });
  FLOW.sheet.append(FLOW.marks, host);
  FLOW.zoomer = h('div', { class: 'flow-zoomer' }, FLOW.front, FLOW.sheet);
  FLOW.zoomBox = h('div', { class: 'flow-zoom' }, FLOW.zoomer);
  FLOW.root.append(FLOW.zoomBox);
  new ResizeObserver(() => flowZoomBox()).observe(FLOW.zoomer);
  $('#scroll').append(FLOW.root);
  FLOW.editor = new TT.Editor({
    element: host,
    extensions: flowExtensions(),
    content: '<p></p>',
    editorProps: {
      attributes: { spellcheck: 'true', lang: 'en', class: 'flow-doc' },
      handleKeyDown: (view, event) => flowSlashKey(event),
      handleDOMEvents: {
        mousedown: (view, event) => {
          if (event.button !== 0 || event.shiftKey || event.detail > 1 || !FLOW.gaps) return false;
          const gap = FLOW.gaps.find((item) => {
            if (item.kind === 'end' || item.kind === 'piece' || !item.el.isConnected) return false;
            const rect = item.el.getBoundingClientRect();
            return rect.height > 6 && event.clientY >= rect.top && event.clientY <= rect.bottom;
          });
          if (!gap) return false;
          let at = null;
          try {
            at = view.posAtDOM(gap.el, 0);
          } catch (error) {
            return false;
          }
          const sel = TT.Selection.near(view.state.doc.resolve(Math.max(0, at)), -1);
          event.preventDefault();
          view.dispatch(view.state.tr.setSelection(sel));
          view.focus();
          return true;
        },
      },
      handleClick: (view, pos, event) => {
        const link = event.target.closest && event.target.closest('.rlink');
        if (!link || event.shiftKey) return false;
        if (event.ctrlKey || event.metaKey) {
          const url = link.dataset.url || '';
          api('/api/link', { url }).catch(() => window.open(url, '_blank', 'noopener'));
          return true;
        }
        setTimeout(() => flowLinkMenu(link), 0);
        return false;
      },
      handlePaste: (view, event) => flowPasteFiles(event) || flowPastePlain(view, event),
      transformPasted: (slice, view) => (view && view.dragging ? slice : flowPastedIds(slice)),
      transformPastedHTML: (html) => flowWordLists(html)
        .replace(/<a\b([^>]*)>([\s\S]*?)<\/a>/gi, (whole, attrs, inner) => `<a${attrs}>${inner.replace(/text-decoration(-line)?\s*:\s*underline\s*;?/gi, '').replace(/<\/?u>/gi, '')}</a>`)
        .replace(/color\s*:\s*(#1155cc|rgb\(17,\s*85,\s*204\)|#0563c1)\s*;?/gi, ''),
      handleDrop: (view, event) => flowDropFiles(view, event),
    },
    onUpdate: () => {
      flowCommit();
      flowSlashCheck();
      flowFindCount();
      if (FLOW.outlineSoon) FLOW.outlineSoon();
      if (FLOW.notes && FLOW.notes.length) requestAnimationFrame(flowNotesPlace);
      if (!FLOW.fitQueued) {
        FLOW.fitQueued = true;
        requestAnimationFrame(() => {
          FLOW.fitQueued = false;
          flowFitPages(true);
        });
      }
    },
    onTransaction: () => {
      if (FLOW.barQueued) return;
      FLOW.barQueued = true;
      requestAnimationFrame(() => {
        FLOW.barQueued = false;
        if (FLOW.editor && FLOW.bar) flowPaintBar();
      });
    },
    onSelectionUpdate: () => {
      if (FLOW.on) requestAnimationFrame(flowOutlineActive);
      if (FLOW.on) flowDuckSoon();
      flowSelectionChanged();
      flowSlashCheck();
      flowFocusPaint();
    },
  });
  FLOW.bar = flowToolbar();
  (document.getElementById('bar') || document.body.lastChild).after(FLOW.bar);
  flowHandleMount();
  ['keydown', 'copy', 'cut', 'paste'].forEach((name) => FLOW.root.addEventListener(name, (event) => {
    if (name === 'keydown' && (event.ctrlKey || event.metaKey) && !event.shiftKey && !event.altKey && event.key.toLowerCase() === 'z' && S.restored && S.restored.after === S.source && !FLOW.editor.can().undo()) {
      event.preventDefault();
      const back = S.restored.before;
      restoreSource(back);
      S.restored = null;
      toast('Restore undone');
    }
    if (name === 'keydown' && event.key === 'Escape') {
      if (FLOW.slash) flowSlashClose();
      else if (FLOW.pop) flowPopClose();
      else if (S.settingsOpen) closeSettings();
      else if (S.panel) closePanel();
    }
    event.stopPropagation();
  }));
  FLOW.root.addEventListener('mousedown', (event) => {
    if (event.target === FLOW.root || event.target === FLOW.sheet) {
      event.preventDefault();
      const rect = FLOW.sheet.getBoundingClientRect();
      if (event.clientY > rect.bottom - 40 || event.target === FLOW.root) FLOW.editor.chain().focus('end').run();
    }
  });
}

function flowSelectedWords() {
  if (!FLOW.on || !FLOW.editor) return 0;
  const { from, to, empty } = FLOW.editor.state.selection;
  if (empty) return 0;
  const doc = FLOW.editor.state.doc;
  const count = (text) => (text.match(/\d{1,3}(?:,\d{3})+(?:\.\d+)?(?![\d,])|[\p{L}\p{N}][\p{L}\p{N}'’-]*/gu) || []).length;
  let words = 0;
  let ending = false;
  doc.forEach((node, offset) => {
    if (node.type.name === 'heading' && node.attrs.level === 1) ending = FLOW_END.some((word) => node.textContent.trim().toLowerCase().startsWith(word));
    if (ending || node.type.name === 'figureBlock' || offset + node.nodeSize <= from || offset >= to) return;
    let text = '';
    node.descendants((child, pos) => {
      if (child.isBlock && text) text += ' ';
      if (!child.isText) return true;
      const at = offset + 1 + pos;
      const a = Math.max(from, at);
      const b = Math.min(to, at + child.text.length);
      if (b > a) text += child.text.slice(a - at, b - at);
      return false;
    });
    words += count(text);
  });
  return words;
}

const FlowChipText = () => TT.Extension.create({
  name: 'flowChipText',
  extendNodeSchema(extension) {
    if (extension.name !== 'chip') return {};
    return {
      leafText: (node) => {
        if (node.attrs.kind === 'note') return '';
        if (node.attrs.kind === 'math') return node.attrs.src.replace(/^\$+|\$+$/g, '');
        return flowChipLabel(node.attrs.kind, node.attrs.src, node.attrs.label) || node.attrs.src;
      },
    };
  },
});
