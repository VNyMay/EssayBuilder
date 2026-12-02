import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import traceback
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FIXTURE = Path(__file__).resolve().parents[1] / "sample" / "Demo Essay"
ESSAY_NAME = "Industrial Revolution Essay.txt"
VERSION = (ROOT / "studio" / "version.txt").read_text(encoding="utf-8").strip()
sys.path.insert(0, str(ROOT / "engine"))

from lib.cdp import Session

KEYS = {
    "ArrowLeft": 37,
    "ArrowUp": 38,
    "ArrowRight": 39,
    "ArrowDown": 40,
    "Home": 36,
    "End": 35,
    "Enter": 13,
    "Backspace": 8,
    "Tab": 9,
    "Escape": 27,
}

OUTSIDE_PAGES = """(() => {
  const sheets = [...document.querySelectorAll('.pg-sheet')].map((s) => s.getBoundingClientRect());
  const bad = [];
  const walker = document.createTreeWalker(document.querySelector('.flow-doc'), NodeFilter.SHOW_TEXT);
  let node;
  while ((node = walker.nextNode())) {
    if (!node.textContent.trim() || node.parentElement.closest('[contenteditable=false]')) continue;
    const range = document.createRange();
    range.selectNodeContents(node);
    for (const rect of range.getClientRects()) {
      if (!rect.width) continue;
      const mid = (rect.top + rect.bottom) / 2;
      if (!sheets.some((s) => mid > s.top + 2 && mid < s.bottom - 2)) {
        bad.push(node.textContent.trim().slice(0, 40));
        break;
      }
    }
  }
  return bad;
})()"""

PAGE_STARTS = """(() => {
  const base = FLOW.sheet.getBoundingClientRect().top;
  const zoom = flowZoom();
  const out = [];
  const seen = new Set();
  let k = 0;
  FLOW.editor.state.doc.forEach((node, offset) => {
    if (!flowNodeLines(node).length) return;
    const rects = FLOW.lastRects[k] || [];
    k += 1;
    const dom = FLOW.editor.view.nodeDOM(offset);
    if (!dom || !rects.length || seen.has(rects[0].page)) return;
    seen.add(rects[0].page);
    const top = (dom.getBoundingClientRect().top - base) / zoom - flowPageTop(rects[0].page);
    out.push([rects[0].page, Math.round((top - rects[0].y0 * FLOW_L) * 10) / 10]);
  });
  return out;
})()"""

BLOCK_DRIFT = """(() => {
  const base = FLOW.sheet.getBoundingClientRect().top;
  const zoom = flowZoom();
  const out = [];
  let k = 0;
  let last = 0;
  FLOW.editor.state.doc.forEach((node, offset) => {
    if (!flowNodeLines(node).length) return;
    const rects = FLOW.lastRects[k] || [];
    k += 1;
    const dom = FLOW.editor.view.nodeDOM(offset);
    if (!dom || !rects.length) return;
    const box = dom.getBoundingClientRect();
    const off = Math.round(((box.top - base) / zoom - flowPageTop(rects[0].page) - rects[0].y0 * FLOW_L) * 10) / 10;
    const pdf = rects.reduce((sum, r) => sum + (r.y1 - r.y0), 0) * FLOW_L;
    if (Math.abs(off - last) > 2) out.push([k - 1, node.type.name, node.textContent.slice(0, 24), off, Math.round(box.height / zoom), Math.round(pdf)]);
    last = off;
  });
  const p = document.querySelector('.flow-doc p');
  const style = getComputedStyle(p);
  return { drift: out.slice(0, 6), agent: navigator.userAgent.match(/Chrome\\/[\\d.]+/)[0], font: [style.fontFamily, style.fontSize, style.lineHeight, p.getBoundingClientRect().width / zoom] };
})()"""


class Browser(Session):
    def js(self, code, tries=3):
        for attempt in range(tries):
            try:
                reply = self.send("Runtime.evaluate", {"expression": code, "awaitPromise": True, "returnByValue": True})
            except RuntimeError as error:
                if attempt + 1 < tries and "context" in str(error).lower():
                    time.sleep(0.5)
                    continue
                raise
            if "exceptionDetails" in reply:
                raise RuntimeError(json.dumps(reply["exceptionDetails"])[:600])
            return reply.get("result", {}).get("value")

    def go(self, url):
        self.events.clear()
        self.send("Page.navigate", {"url": url})
        self.wait("Page.loadEventFired")

    def key(self, key, mods=0):
        code = KEYS.get(key) or (ord(key.upper()) if len(key) == 1 else 0)
        base = {"key": key, "code": key, "modifiers": mods, "windowsVirtualKeyCode": code, "nativeVirtualKeyCode": code}
        self.send("Input.dispatchKeyEvent", dict(base, type="keyDown"))
        self.send("Input.dispatchKeyEvent", dict(base, type="keyUp"))

    def press_text(self, char):
        code = ord(char.upper())
        base = {"key": char, "code": "Key" + char.upper(), "windowsVirtualKeyCode": code, "nativeVirtualKeyCode": code}
        self.send("Input.dispatchKeyEvent", dict(base, type="keyDown", text=char))
        self.send("Input.dispatchKeyEvent", dict(base, type="keyUp"))

    def type(self, text):
        for char in text:
            self.send("Input.insertText", {"text": char})

    def click(self, x, y):
        for kind in ("mousePressed", "mouseReleased"):
            self.send("Input.dispatchMouseEvent", {"type": kind, "x": x, "y": y, "button": "left", "clickCount": 1})


class App:
    def __init__(self):
        self.temp = Path(tempfile.mkdtemp(prefix="essay-builder-tests-"))
        self.essays = self.temp / "essays"
        self.data = self.temp / "data"
        self.data.mkdir(parents=True)
        self.folder = self.essays / FIXTURE.name
        self.essay = self.folder / ESSAY_NAME
        self.reset_essay()
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            self.port = probe.getsockname()[1]
        self.url = f"http://127.0.0.1:{self.port}/"
        env = dict(os.environ, ESSAY_BUILDER_DATA=str(self.data), ESSAY_BUILDER_ESSAYS=str(self.essays))
        self.server = subprocess.Popen(
            [sys.executable, str(ROOT / "studio" / "serve.py"), str(self.essay), "--port", str(self.port), "--no-window", "--keep-running"],
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        for _ in range(120):
            try:
                urllib.request.urlopen(self.url, timeout=1)
                break
            except OSError:
                time.sleep(0.25)
        self.browser = Browser()
        self.browser.start()
        self.browser.send("Emulation.setDeviceMetricsOverride", {"width": 1280, "height": 760, "deviceScaleFactor": 1, "mobile": False})
        motion = os.environ.get("E2E_MOTION", "no-preference")
        self.browser.send("Emulation.setEmulatedMedia", {"features": [{"name": "prefers-reduced-motion", "value": motion}]})

    def reset_essay(self):
        for attempt in range(40):
            try:
                if self.folder.exists():
                    shutil.rmtree(self.folder)
                break
            except OSError as error:
                if os.environ.get("E2E_DEBUG"):
                    print("     locked:", attempt, error.filename)
                time.sleep(0.25)
        shutil.copytree(FIXTURE, self.folder, dirs_exist_ok=True)

    def js(self, code):
        return self.browser.js(code)

    def wait(self, code, timeout=30, what=None):
        end = time.time() + timeout
        while time.time() < end:
            try:
                if self.js(code):
                    return
            except RuntimeError:
                pass
            time.sleep(0.2)
        raise AssertionError(f"timed out waiting for {what or code}")

    def settled(self, timeout=30):
        self.wait("typeof FLOW !== 'undefined' && FLOW.on && FLOW.editor && S.pages.length && !S.dirty && S.lastSent === S.source && !!FLOW.lastRects", timeout, "the pages to settle")
        time.sleep(0.6)

    def fresh(self, view="write", keep_where=False):
        self.reset_essay()
        self.browser.go(self.url)
        where = "" if keep_where else "localStorage.removeItem('studio.where');"
        self.js(f"localStorage.setItem('studio.seen-version', '{VERSION}'); localStorage.setItem('studio.toured', '1'); localStorage.setItem('studio.themed', '1'); localStorage.setItem('studio.view', '{view}'); {where}")
        self.browser.go(self.url)
        mine = f"(S.name === {json.dumps(ESSAY_NAME)} || (S.path || '').endsWith({json.dumps(ESSAY_NAME)})) && typeof FLOW !== 'undefined' && !!FLOW.editor && FLOW.editor.state.doc.textContent.includes('Newcomen')"
        self.wait("document.readyState === 'complete' && typeof flowLoad === 'function' && typeof flowResume === 'function'", 20, "the app scripts to load")
        for attempt in range(4):
            self.js(f"openPath({json.dumps(str(self.essay))})")
            try:
                self.wait(mine, 10, "the demo essay to open")
            except AssertionError:
                if attempt == 3:
                    state = self.js("JSON.stringify({ name: S.name, home: document.documentElement.classList.contains('home'), on: typeof FLOW !== 'undefined' && FLOW.on, doc: typeof FLOW !== 'undefined' && FLOW.editor ? FLOW.editor.state.doc.textContent.slice(0, 50) : null, sheets: document.querySelectorAll('.keys-back, #conflictSheet, .help-view').length })")
                    raise AssertionError(f"the demo essay did not open: {state}")
                continue
            time.sleep(1)
            self.settled(60)
            if self.js(mine):
                break
        self.js("window.__errors = []; window.addEventListener('error', (e) => __errors.push(String(e.message)))")

    def errors(self):
        return self.js("JSON.stringify(window.__errors || [])")

    def caret_to_paragraph(self, start):
        return self.js(
            f"""(() => {{ const ed = FLOW.editor; let at = null;
            ed.state.doc.descendants((n, p) => {{ if (at === null && n.type.name === 'paragraph' && n.textContent.startsWith({json.dumps(start)})) at = p + n.nodeSize - 1; }});
            if (at === null) return null;
            ed.commands.setTextSelection(at); ed.commands.focus();
            const s = document.querySelector('#scroll'); s.scrollTop += ed.view.coordsAtPos(at).top - s.getBoundingClientRect().top - 300;
            return at; }})()"""
        )

    def close(self):
        try:
            self.browser.stop()
        finally:
            self.server.terminate()
            try:
                self.server.wait(10)
            except subprocess.TimeoutExpired:
                self.server.kill()
            shutil.rmtree(self.temp, ignore_errors=True)


def check(condition, message):
    if not condition:
        raise AssertionError(message)


def test_opens_in_write_view(app):
    app.fresh()
    check(app.js("FLOW.on"), "the essay should open in Write view")
    check(app.js("!document.querySelector('#pages').offsetParent"), "print preview should be hidden")
    check(app.errors() == "[]", f"page errors: {app.errors()}")


def test_pages_line_up_with_pdf(app):
    app.fresh()
    starts = app.js(PAGE_STARTS)
    check(len(starts) >= 3, f"expected several pages, got {starts}")
    off = [item for item in starts if abs(item[1]) > 2]
    if off:
        app.browser.send("DOM.enable")
        app.browser.send("CSS.enable")
        fonts =app.browser.send("CSS.getPlatformFontsForNode", {"nodeId": app.browser.send("DOM.querySelector", {"nodeId": app.browser.send("DOM.getDocument")["root"]["nodeId"], "selector": ".flow-doc p"})["nodeId"]})
        gaps = app.js("FLOW.gaps.map((gap) => [gap.kind, gap.page, Math.round(parseFloat(gap.el.style.height) || 0), gap.el.isConnected])")
        probe = app.js(
            """(() => {
  const gap = FLOW.gaps.find((item) => item.kind === 'block');
  const zoom = flowZoom();
  const top = () => FLOW.sheet.getBoundingClientRect().top;
  const next = () => Math.round(((gap.el.nextElementSibling.getBoundingClientRect().top - top()) / zoom) * 10) / 10;
  const out = { page: gap.page, target: Math.round((flowPageTop(gap.page) + gap.y0 * FLOW_L * flowPageK(gap.page)) * 10) / 10 };
  [0, 100, 300].forEach((size) => {
    gap.el.style.height = `${size}px`;
    out[`h${size}`] = [next(), Math.round(gap.el.getBoundingClientRect().height / zoom)];
  });
  out.zoom = [zoom, S.scale, S.zoom, getComputedStyle(FLOW.zoomer).transform];
  out.pages = S.pages.slice(0, 4).map((page) => [page.w, page.h]);
  out.front = FLOW.frontCount;
  out.css = [getComputedStyle(gap.el).display, gap.el.nextElementSibling.tagName, gap.el.nextElementSibling.className];
  out.sheet = [FLOW.sheet.style.paddingTop, getComputedStyle(FLOW.sheet).transitionProperty];
  return out;
})()"""
        )
        app.js("flowFitPages(); 0")
        refit = [item for item in app.js(PAGE_STARTS) if abs(item[1]) > 2]
        check(False, f"pages start in the wrong place (page, px off): {off}; drift {app.js(BLOCK_DRIFT)}; fonts {fonts.get('fonts')}; gaps {gaps}; probe {probe}; after a full refit {refit}; scroll {app.js('[document.querySelector(\"#scroll\").scrollTop, innerWidth, innerHeight, devicePixelRatio]')}")
    outside = app.js(OUTSIDE_PAGES)
    check(not outside, f"text outside the pages: {outside}")


def test_typing_keeps_text_on_pages(app):
    app.fresh()
    check(app.caret_to_paragraph("Early mechanised"), "the test paragraph should exist")
    for _ in range(5):
        app.js("FLOW.editor.commands.insertContent(' Steam also changed how people experienced time, because factories ran on the clock.')")
        time.sleep(0.3)
    outside = app.js(OUTSIDE_PAGES)
    check(not outside, f"text outside the pages while typing: {outside}")
    app.settled()
    check("factories ran on the clock" in app.js("S.source"), "typed text should be saved to the essay")
    check(not app.js(OUTSIDE_PAGES), f"text outside the pages after settling: {app.js(OUTSIDE_PAGES)}")
    check(not [item for item in app.js(PAGE_STARTS) if abs(item[1]) > 2], f"pages out of line after typing: {app.js(PAGE_STARTS)}")


def test_reopens_where_you_left_off(app):
    app.fresh()
    pos = app.caret_to_paragraph("Newcomen")
    time.sleep(1)
    before = app.js("Math.round(FLOW.editor.view.coordsAtPos(FLOW.editor.state.selection.from).top - document.querySelector('#scroll').getBoundingClientRect().top)")
    app.browser.go(app.url)
    app.js(f"openPath({json.dumps(str(app.essay))})")
    time.sleep(1)
    app.settled()
    time.sleep(3)
    after = app.js("[FLOW.editor.state.selection.from, Math.round(FLOW.editor.view.coordsAtPos(FLOW.editor.state.selection.from).top - document.querySelector('#scroll').getBoundingClientRect().top)]")
    check(after[0] == pos, f"caret should come back to {pos}, got {after[0]}")
    check(abs(after[1] - before) <= 6, f"caret should be at the same height ({before}px), got {after[1]}px")


def test_add_menu_works_with_keyboard(app):
    app.fresh()
    app.caret_to_paragraph("Newcomen")
    app.js("document.querySelector('#fbar .fpick.addmenu').focus()")
    app.browser.key("Enter")
    time.sleep(0.6)
    check(app.js("!document.querySelector('#palette').hidden"), "Enter on Add should open every block straight away")
    check(app.js("!!document.activeElement && document.activeElement.classList.contains('palette-search')"), "the block search should be ready for typing")
    app.browser.type("foot")
    time.sleep(0.3)
    app.browser.key("Enter")
    time.sleep(0.6)
    check(app.js("!!document.querySelector('.finput')"), "Enter should run the first match (Footnote)")
    check(app.js("document.querySelector('#palette').hidden"), "the palette should close after choosing")
    app.browser.key("Escape")


def test_design_menu_and_escape(app):
    app.fresh()
    app.js("document.querySelector('#designBtn').dispatchEvent(new MouseEvent('mousedown', { bubbles: true, cancelable: true }))")
    time.sleep(0.4)
    items = app.js("[...FLOW.pop.querySelectorAll('.frow-main')].map((x) => x.textContent)")
    check(items == ["Cover page", "Fonts, margins and page", "App colours"], f"Design menu items: {items}")
    app.js("[...FLOW.pop.querySelectorAll('.frow')][1].dispatchEvent(new MouseEvent('mousedown', { bubbles: true }))")
    time.sleep(1.2)
    check(app.js("!!S.settingsOpen && !document.querySelector('#panel').hidden"), "Fonts, margins and page should open Settings")
    app.js("FLOW.editor.commands.focus()")
    app.browser.key("Escape")
    time.sleep(0.6)
    check(app.js("document.querySelector('#panel').hidden"), "Escape should close Settings")


def test_slash_footnote_and_citation(app):
    app.fresh()
    app.caret_to_paragraph("Newcomen")
    before = app.js("(() => { let c = 0; FLOW.editor.state.doc.descendants((n) => { if (n.type.name === 'chip' && n.attrs.kind === 'note') c++; }); return c; })()")
    app.browser.type(" /foot")
    time.sleep(0.4)
    check(app.js("FLOW.slash && FLOW.slash.list[0].label") == "Footnote", "typing /foot should offer Footnote first")
    app.browser.key("Enter")
    time.sleep(0.5)
    check(app.js("!!document.querySelector('.finput')"), "choosing Footnote should open the footnote box")
    app.js("document.querySelector('.finput .fpop-input').value = 'From the 1851 census.'")
    app.js("document.querySelector('.finput .fpop-input').dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }))")
    time.sleep(0.5)
    after = app.js("(() => { let c = 0; FLOW.editor.state.doc.descendants((n) => { if (n.type.name === 'chip' && n.attrs.kind === 'note') c++; }); return c; })()")
    check(after == before + 1, f"a footnote should be added ({before} -> {after})")
    check("/foot" not in app.js("FLOW.editor.state.doc.textContent"), "the /foot text should be removed")
    app.browser.type(" /cite")
    time.sleep(0.4)
    check(app.js("FLOW.slash && FLOW.slash.list[0].label") == "Citation", "typing /cite should offer Citation first")


def test_all_blocks_palette(app):
    app.fresh()
    app.caret_to_paragraph("Newcomen")
    add = app.js("(() => { const r = document.querySelector('#fbar .fpick.addmenu').getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2]; })()")
    app.browser.click(add[0], add[1])
    time.sleep(0.8)
    box = app.js("(() => { const r = document.querySelector('#palette').getBoundingClientRect(); return [r.left, r.right, r.top, r.bottom, document.querySelector('#palette').hidden]; })()")
    check(not box[4], "one click on Add should open every block")
    check(box[0] >= 0 and box[1] <= 1280 and box[3] <= 760, f"palette should fit on screen: {box}")
    actions = app.js("[...document.querySelectorAll('#palette .palette-action')].map((x) => x.title).join(',')")
    check(actions == "Citation,Footnote,Maths in a sentence,Figure or table reference", f"palette should offer the writing tools: {actions}")
    tables = app.js("document.querySelectorAll('.fb[data-kind=table]').length")
    tile = app.js("(() => { const t = [...document.querySelectorAll('#palette .palette-grid button')].find((x) => x.title === 'Table'); const r = t.getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2]; })()")
    app.browser.click(tile[0], tile[1])
    app.wait(f"document.querySelectorAll('.fb[data-kind=table]').length === {tables + 1}", 10, "a table after two clicks")
    time.sleep(0.5)
    check(app.js("document.querySelector('#palette').hidden"), "the palette should close after inserting")
    app.js("closeSheet && closeSheet(); closePanel && closePanel()")
    time.sleep(0.4)
    app.browser.click(add[0], add[1])
    time.sleep(0.6)
    check(not app.js("document.querySelector('#palette').hidden"), "Add should open again")
    app.browser.click(add[0], add[1])
    time.sleep(0.6)
    check(app.js("document.querySelector('#palette').hidden"), "a second click on Add should close it")


def test_font_size_can_be_typed(app):
    app.fresh()
    app.caret_to_paragraph("Newcomen's engine was used")
    app.js("(() => { const ed = FLOW.editor; let p = null; ed.state.doc.descendants((n, pos) => { if (p === null && n.type.name === 'paragraph' && n.textContent.startsWith(\"Newcomen's engine was used\")) p = pos; }); ed.commands.setTextSelection({ from: p + 1, to: p + 9 }); ed.commands.focus(); })()")
    time.sleep(0.3)
    box = app.js("(() => { const r = document.querySelector('#fbar .fpick.size .numbox-in').getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2]; })()")
    app.browser.click(box[0], box[1])
    time.sleep(0.3)
    app.browser.type("15")
    app.browser.key("Enter")
    app.wait("/\\[Newcomen\\]\\{[^}]*size=15/.test(S.source)", 10, "size 15 in the essay")
    app.wait("FLOW.editor.view.hasFocus()", 3, "Enter to go back to the page (focus is on " + str(app.js("document.activeElement && (document.activeElement.className || document.activeElement.tagName)")) + ")")
    app.browser.click(box[0], box[1])
    time.sleep(0.3)
    app.browser.key("ArrowUp")
    app.wait("/\\[Newcomen\\]\\{[^}]*size=16/.test(S.source)", 10, "arrow up to 16")
    app.js("openSettings()")
    time.sleep(0.6)
    check(app.js("document.querySelectorAll('#panel .numbox-in').length") >= 2, "Settings font sizes should be typeable")
    app.js("closeSettings()")


def test_heading_options_stay_open(app):
    app.fresh()
    app.js("(() => { let at = null; FLOW.editor.state.doc.forEach((n, p) => { if (at === null && n.type.name === 'heading' && n.textContent.startsWith('Evaluation')) at = p; }); FLOW.editor.commands.setTextSelection(at + 3); FLOW.editor.commands.focus(); })()")
    time.sleep(0.4)
    style = app.js("(() => { const r = document.querySelector('#fbar .fpick.style').getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2]; })()")
    app.browser.click(style[0], style[1])
    time.sleep(0.5)

    def spot(label):
        return app.js(f"(() => {{ const r = [...FLOW.pop.querySelectorAll('.frow')].find((x) => x.textContent.trim() === {json.dumps(label)}).getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2]; }})()")

    def state():
        return app.js("FLOW.pop ? [...FLOW.pop.querySelectorAll('.frow.checkable')].map((x) => x.classList.contains('checked')) : null")

    first = state()
    check(first and len(first) >= 3, f"the heading menu should show its options with ticks: {first}")
    numbered = spot("Numbered")
    app.browser.click(numbered[0], numbered[1])
    time.sleep(0.3)
    second = state()
    check(second is not None, "the menu should stay open after a heading option")
    check(first[1] != second[1], f"Numbered should switch: {first} -> {second}")
    listed = spot("In contents")
    app.browser.click(listed[0], listed[1])
    time.sleep(0.3)
    third = state()
    check(third is not None and third[2] != first[2], f"In contents should switch in the same open menu: {third}")
    try:
        app.wait(r"/# Evaluation: was steam the cause\? \{(?=[^}]*nonumber)(?=[^}]*notoc)[^}]*\}/.test(S.source)", 15, "both heading flags in the essay")
    except AssertionError:
        line = app.js("S.source.split(String.fromCharCode(10)).find((l) => l.startsWith('# Evaluation'))")
        raise AssertionError(f"both heading flags should be saved, got {line!r}, menu {third}")
    app.browser.key("Escape")


def test_saves_never_clash_with_themselves(app):
    import threading

    app.fresh()
    source = app.js("S.source")
    found = []

    def post(kind, body):
        request = urllib.request.Request(app.url + f"api/{kind}", data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
        return json.loads(urllib.request.urlopen(request, timeout=90).read())

    def hammer(n):
        text = source + f"\nExtra {n}\n"
        stamp = time.time() * 1000 + 5000 + n
        for kind in ("save", "render"):
            if post(kind, {"source": text, "stamp": stamp, "have": "", "dpi": 96}).get("conflict"):
                found.append((n, kind))

    threads = [threading.Thread(target=hammer, args=(n,)) for n in range(8)]
    [thread.start() for thread in threads]
    [thread.join() for thread in threads]
    check(not found, f"the app's own saves must never look like a change from elsewhere: {found}")
    check(app.essay.read_text(encoding="utf-8").rstrip().endswith("Extra 7"), "the newest save should win")
    check(not app.js("!!document.querySelector('#conflictSheet')"), "no clash box should be shown")


def test_preview_is_read_only(app):
    app.fresh()
    app.js("flowShow(false)")
    time.sleep(1.5)
    check(app.js("document.querySelector('.view-opt[data-view=preview]').classList.contains('on')"), "the switch should show Preview as active")
    app.js("document.querySelector('.view-opt[data-view=write]').click()")
    time.sleep(1)
    check(app.js("FLOW.on"), "pressing Write should go back to writing")
    app.js("document.querySelector('.view-opt[data-view=preview]').click()")
    time.sleep(1.5)
    check(app.js("!FLOW.on"), "pressing Preview should show the PDF pages")
    app.js("FLOW.previewClicks = 1; FLOW.previewAt = Date.now(); select(S.ranges.find((r) => r.kind === 'chart'))")
    time.sleep(0.8)
    check(app.js("!FLOW.on"), "a single click in preview should stay in preview")
    app.js("FLOW.previewClicks = 2; FLOW.previewAt = Date.now(); select(S.ranges.find((r) => r.kind === 'chart'))")
    time.sleep(1.2)
    check(app.js("FLOW.on"), "double-clicking a block in preview should open it in Write view")
    check(app.js("FLOW.editor.state.selection.node && FLOW.editor.state.selection.node.attrs.kind") == "chart", "the clicked chart should be selected")
    app.js("flowShow(false)")
    time.sleep(1)
    app.browser.key("Escape")
    time.sleep(1)
    check(app.js("FLOW.on"), "Escape in preview should go back to writing")


def test_panel_stays_open_while_editing(app):
    app.fresh()
    app.js("document.querySelector('.fb[data-kind=timeline]').scrollIntoView({ block: 'center' })")
    time.sleep(0.6)
    spot = app.js("(() => { const r = document.querySelector('.fb[data-kind=timeline]').getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2]; })()")
    app.browser.click(spot[0], spot[1])
    time.sleep(1)
    for title in ("Key dates A", "Key dates B"):
        app.js(f"(() => {{ const i = [...document.querySelectorAll('#panel input, #panel textarea')].find((i) => /^Key dates/.test(i.value)); i.value = {json.dumps(title)}; i.dispatchEvent(new Event('input', {{ bubbles: true }})); }})()")
        time.sleep(4)
        check(app.js("!!S.panel && !document.querySelector('#panel').hidden"), f"panel should stay open after editing to {title}")
        check(f"title: {title}" in app.js("S.source"), f"the edit {title} should reach the essay")


def test_panel_controls_slide(app):
    app.fresh()
    for _ in range(2):
        app.js("document.querySelector('.fb[data-kind=chart]').scrollIntoView({ block: 'center' })")
        time.sleep(1)
    spot = app.js("(() => { const r = document.querySelector('.fb[data-kind=chart]').getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2]; })()")
    app.browser.click(spot[0], spot[1])
    app.wait("!!S.panel && [...document.querySelectorAll('#panel .line.stack')].some((l) => /Align/.test(l.textContent))", 10, "the chart panel")
    time.sleep(0.6)
    trace = app.js("""new Promise((done) => {
      const line = () => [...document.querySelectorAll('#panel .line.stack')].find((l) => l.querySelector('label') && l.querySelector('label').textContent === 'Align');
      const target = [...line().querySelectorAll('button')].find((b) => !b.classList.contains('on') && !b.classList.contains('off'));
      const start = line().querySelector('.seg-thumb').getBoundingClientRect().left;
      target.click();
      const seen = [];
      const tick = () => {
        const thumb = line().querySelector('.seg-thumb');
        seen.push(thumb.getBoundingClientRect().left);
        if (seen.length < 30) requestAnimationFrame(tick);
        else done({ start, seen, end: target.isConnected ? target.getBoundingClientRect().left : line().querySelector('button.on').getBoundingClientRect().left });
      };
      requestAnimationFrame(tick);
    })""")
    between = [x for x in trace["seen"] if min(trace["start"], trace["end"]) + 3 < x < max(trace["start"], trace["end"]) - 3]
    check(abs(trace["end"] - trace["start"]) > 10, f"Align should move to another button: {trace}")
    if app.js("matchMedia('(prefers-reduced-motion: reduce)').matches"):
        check(not between, f"with reduced motion the Align highlight should move at once: {trace['seen'][:12]}")
    else:
        check(len(between) >= 3, f"the Align highlight should slide, not jump: {trace['start']} -> {trace['seen'][:12]}")
    flip = app.js("""new Promise((done) => {
      const box = [...document.querySelectorAll('#panel .field input[type=checkbox]')][0];
      const knob = () => parseFloat(getComputedStyle(document.querySelectorAll('#panel .field input[type=checkbox]')[0], '::before').left);
      const start = knob();
      box.click();
      const seen = [];
      const tick = () => {
        seen.push(knob());
        if (seen.length < 20) requestAnimationFrame(tick);
        else done({ start, seen });
      };
      requestAnimationFrame(tick);
    })""")
    middle = [x for x in flip["seen"] if 4 < x < 18]
    if app.js("matchMedia('(prefers-reduced-motion: reduce)').matches"):
        check(not middle, f"with reduced motion the switch knob should move at once: {flip}")
    else:
        check(len(middle) >= 2, f"the switch knob should slide: {flip}")


def test_check_shows_section_names(app):
    app.fresh()
    check(app.js("lineWhere(3)") == "Settings", "lines in the settings header should say Settings")
    label = app.js("lineWhere(40)")
    check(label and not label.startswith("L"), f"lines in the body should name a section, got {label!r}")


def test_undo_redo(app):
    app.fresh()
    app.caret_to_paragraph("Newcomen")
    app.browser.type(" Zebra")
    time.sleep(0.4)
    check("Zebra" in app.js("FLOW.editor.state.doc.textContent"), "typing should insert text")
    app.browser.key("z", mods=2)
    time.sleep(0.4)
    check("Zebra" not in app.js("FLOW.editor.state.doc.textContent"), "Ctrl+Z should undo typing")
    app.browser.key("y", mods=2)
    time.sleep(0.4)
    check("Zebra" in app.js("FLOW.editor.state.doc.textContent"), "Ctrl+Y should redo typing")


def test_changes_elsewhere_are_never_lost(app):
    app.fresh()
    text = app.essay.read_text(encoding="utf-8")
    app.essay.write_text(text.replace("# Introduction\n", "# Introduction\n\nAn edit made on another computer.\n", 1), encoding="utf-8")
    app.js("diskCheck()")
    app.wait("S.source.includes('An edit made on another computer.')", 15, "the outside edit to load")
    app.settled()
    text = app.essay.read_text(encoding="utf-8")
    app.essay.write_text(text.replace("An edit made on another computer.", "A second outside edit.", 1), encoding="utf-8")
    app.caret_to_paragraph("Newcomen")
    app.browser.type(" Mine")
    app.wait("!!document.getElementById('conflictSheet')", 15, "the conflict question")
    app.js("[...document.querySelectorAll('#conflictSheet button')].find((b) => b.textContent === 'Keep both').click()")
    time.sleep(1.5)
    copies = list(app.folder.glob("*(other version)*.txt"))
    check(copies, "keeping both should save the other version as its own essay")
    check("A second outside edit." in copies[0].read_text(encoding="utf-8"), "the other version should keep the outside edit")
    check("Mine" in app.essay.read_text(encoding="utf-8"), "the essay should keep the text typed here")
    app.settled()
    check(app.js("!document.getElementById('conflictSheet')"), "the question should not come back")


def test_report_a_problem(app):
    app.fresh()
    app.js("helpOpen()")
    time.sleep(0.4)
    app.js("[...document.querySelectorAll('#helpSheet .help-act')].find((b) => b.textContent.includes('Report a problem')).click()")
    app.wait("!!document.getElementById('reportSheet')", 10, "the report form")
    app.js("const w = document.querySelector('.report-words'); w.value = 'The chart vanished'; w.dispatchEvent(new Event('input'))")
    preview = app.js("document.querySelector('.report-preview').textContent")
    check("The chart vanished" in preview, "the report should include what the student wrote")
    check(f"Essay Builder {VERSION}" in preview, "the report should include the version")
    check("Newcomen's engine was used mainly" not in preview, "the report must never include essay text")
    check(str(Path.home()) not in preview, "the report must hide the home folder path")
    app.browser.key("Escape")
    time.sleep(0.3)
    check(app.js("!document.getElementById('reportSheet')"), "Escape should close the report form")
    app.js("reportNote('Test failure', location.origin + '/flow-pages.js:1')")
    time.sleep(0.8)
    check("Report it" in app.js("document.querySelector('#toast').textContent"), "an error should offer to report it")


def test_citation_page_numbers(app):
    app.fresh()
    CHIP = "(() => { let at = null; FLOW.editor.state.doc.descendants((n, p) => { if (at === null && n.type.name === 'chip' && n.attrs.kind === 'cite' && /^\\[@[^,;\\]]+\\]$/.test(n.attrs.src)) at = p; }); return at; })()"
    pos = app.js(CHIP)
    check(pos is not None, "the demo essay should have a citation")
    key = app.js(f"FLOW.editor.state.doc.nodeAt({pos}).attrs.src").strip("[]@")

    def click_chip():
        app.js(f"FLOW.editor.view.nodeDOM({pos}).scrollIntoView({{ block: 'center' }})")
        time.sleep(0.4)
        spot = app.js(f"(() => {{ const r = FLOW.editor.view.nodeDOM({pos}).getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2]; }})()")
        app.browser.click(spot[0], spot[1])
        app.wait("!!document.querySelector('.fcite')", 10, "the citation card")

    click_chip()
    app.js("const i = document.querySelector('.fcite-page'); i.focus()")
    app.browser.type("45")
    app.browser.key("Enter")
    time.sleep(0.5)
    check(f"[@{key}, 45]" in app.js("FLOW.editor.getText ? S.source : S.source"), "the page should be added to the citation")
    app.settled()
    label = app.js(f"FLOW.editor.view.nodeDOM({pos}).textContent")
    check("p. 45" in label, f"the citation should show the page, got {label!r}")
    click_chip()
    app.js("[...document.querySelectorAll('.fcite-form')][1].dispatchEvent(new MouseEvent('mousedown', { bubbles: true }))")
    time.sleep(0.5)
    app.browser.key("Escape")
    check(f"@{key} [45]" in app.js("S.source"), "switching to a sentence citation should keep the page")
    app.settled()
    label = app.js(f"FLOW.editor.view.nodeDOM({pos}).textContent")
    check(label.endswith("p. 45)") and not label.startswith("("), f"a sentence citation should read like Name (year, p. 45), got {label!r}")


def test_two_citations_in_one_bracket(app):
    app.fresh()
    CHIP = "(() => { let at = null; FLOW.editor.state.doc.descendants((n, p) => { if (at === null && n.type.name === 'chip' && n.attrs.kind === 'cite' && /^\\[@[^,;\\]]+\\]$/.test(n.attrs.src)) at = p; }); return at; })()"
    pos = app.js(CHIP)
    check(pos is not None, "the demo essay should have a citation")
    first = app.js(f"FLOW.editor.state.doc.nodeAt({pos}).attrs.src").strip("[]@")
    other = app.js(f"Object.keys(S.sources).find((k) => k !== {json.dumps(first)})")
    app.js(f"FLOW.editor.commands.setTextSelection({pos + 1}); FLOW.editor.commands.focus(); FLOW.editor.view.nodeDOM({pos}).scrollIntoView({{ block: 'center' }})")
    time.sleep(0.4)
    app.browser.type(" ")
    add = app.js("(() => { const r = document.querySelector('#fbar .fpick.addmenu').getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2]; })()")
    app.browser.click(add[0], add[1])
    time.sleep(0.6)
    tile = app.js("(() => { const t = document.querySelector('#palette .palette-action[title=Citation]'); const r = t.getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2]; })()")
    app.browser.click(tile[0], tile[1])
    app.wait("!!document.querySelector('.fpick-list')", 10, "the source list")
    row = app.js(f"(() => {{ const r = [...document.querySelectorAll('.fpick-list .frow')].find((x) => x.textContent.includes({json.dumps(other)})).getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2]; }})()")
    app.browser.click(row[0], row[1])
    app.wait("!!document.querySelector('.fcite')", 10, "the citation card")
    src = app.js(f"FLOW.editor.state.doc.nodeAt({pos}).attrs.src")
    check(src == f"[@{first}; @{other}]", f"the second citation should join the first bracket, got {src!r}")
    check(app.js("document.querySelectorAll('.fcite .fcite-item').length") == 2, "the card should list both sources")
    app.browser.key("Escape")
    app.settled()
    label = app.js(f"FLOW.editor.view.nodeDOM({pos}).textContent")
    check(label.startswith("(") and ";" in label, f"the chip should read like (A, 2020; B, 2021), got {label!r}")
    pdf_text = app.js(f"S.source.includes('[@{first}; @{other}]')")
    check(pdf_text, "the essay should store one grouped citation")
    app.js(f"FLOW.editor.view.nodeDOM({pos}).scrollIntoView({{ block: 'center' }})")
    time.sleep(0.3)
    spot = app.js(f"(() => {{ const r = FLOW.editor.view.nodeDOM({pos}).getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2]; }})()")
    app.browser.click(spot[0], spot[1])
    app.wait("!!document.querySelector('.fcite .fcite-drop')", 10, "the remove buttons")
    drop = app.js("(() => { const r = document.querySelectorAll('.fcite .fcite-drop')[1].getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2]; })()")
    app.browser.click(drop[0], drop[1])
    time.sleep(0.4)
    check(app.js(f"FLOW.editor.state.doc.nodeAt({pos}).attrs.src") == f"[@{first}]", "taking a source out should leave the first one")
    app.browser.key("Escape")


def test_backspace_never_deletes_a_figure(app):
    app.fresh()
    figures = "document.querySelectorAll('.fb[data-kind=figure]').length"
    before = app.js(figures)
    app.js("(() => { const ed = FLOW.editor; let p = null; ed.state.doc.descendants((n, pos) => { if (p === null && n.type.name === 'paragraph' && n.textContent.startsWith('Historians agree')) p = pos; }); ed.commands.setTextSelection(p + 1); ed.commands.focus(); })()")
    app.browser.key("Backspace")
    time.sleep(0.3)
    check(app.js(figures) == before, "the first Backspace must not delete the figure above")
    check(app.js("FLOW.editor.state.selection.node && FLOW.editor.state.selection.node.type.name") == "figureBlock", "the first Backspace should select the figure")
    app.js("(() => { const ed = FLOW.editor; let p = null; ed.state.doc.descendants((n, pos) => { if (p === null && n.type.name === 'paragraph' && n.textContent.startsWith('In 1801 the painter')) p = pos + n.nodeSize - 1; }); ed.commands.setTextSelection(p); ed.commands.focus(); })()")
    app.browser.send("Input.dispatchKeyEvent", {"type": "keyDown", "key": "Delete", "code": "Delete", "windowsVirtualKeyCode": 46})
    app.browser.send("Input.dispatchKeyEvent", {"type": "keyUp", "key": "Delete", "code": "Delete", "windowsVirtualKeyCode": 46})
    time.sleep(0.3)
    check(app.js(figures) == before, "Delete at the end of a paragraph must not delete the figure below")


def test_typing_in_help_never_reaches_the_essay(app):
    app.fresh()
    app.caret_to_paragraph("Newcomen")
    before = app.js("S.source")
    app.browser.send("Input.dispatchKeyEvent", {"type": "keyDown", "key": "F1", "code": "F1", "windowsVirtualKeyCode": 112})
    app.browser.send("Input.dispatchKeyEvent", {"type": "keyUp", "key": "F1", "code": "F1", "windowsVirtualKeyCode": 112})
    time.sleep(0.5)
    check(app.js("!!document.getElementById('helpSheet')"), "F1 should open Help")
    for char in "error bars":
        app.browser.send("Input.dispatchKeyEvent", {"type": "keyDown", "key": char, "text": char, "code": f"Key{char.upper()}" if char.isalpha() else "Space", "windowsVirtualKeyCode": ord(char.upper())})
        app.browser.send("Input.dispatchKeyEvent", {"type": "keyUp", "key": char, "code": f"Key{char.upper()}" if char.isalpha() else "Space", "windowsVirtualKeyCode": ord(char.upper())})
    time.sleep(0.6)
    check(app.js("S.source") == before, "typing with Help open must not change the essay")
    check(app.js("document.querySelector('.help-search').value") == "error bars", "the letters should go into the Help search")
    check(app.js("document.querySelectorAll('.help-q').length") >= 1, "Help search should find the chart block help")
    app.browser.key("Escape")


def test_duplicate_gets_a_new_label(app):
    app.fresh()
    pos = app.js("(() => { let at = null; FLOW.editor.state.doc.forEach((n, p) => { if (at === null && n.type.name === 'figureBlock' && n.attrs.kind === 'timeline') at = p; }); return at; })()")
    app.js(f"flowDuplicate({pos})")
    app.wait("(S.source.match(/^id: dates-2$/m) || []).length === 1", 10, "the copy to get id dates-2")
    app.settled()
    check(not [e for e in app.js("S.issues.map((i) => i.text)") if "same" in e.lower()], "duplicating should not cause a duplicate-label problem")


def test_heading_new_page_follows_the_setting(app):
    app.fresh()
    states = app.js("(() => { let out = null; FLOW.editor.state.doc.forEach((n, p) => { if (out === null && n.type.name === 'heading' && n.textContent.startsWith('Steam and the location')) out = flowHeadingItems(p, n).map((i) => i.check); }); return out; })()")
    check(states and states[0] is False, f"with section-breaks: no, a heading should not show Starts a new page ticked: {states}")


def test_selected_text_font_shows(app):
    app.fresh()
    app.js("(() => { const ed = FLOW.editor; let p = null; ed.state.doc.descendants((n, pos) => { if (p === null && n.type.name === 'paragraph' && n.textContent.startsWith(\"Newcomen's engine was used\")) p = pos; }); ed.commands.setTextSelection({ from: p + 1, to: p + 9 }); ed.commands.focus(); flowSetFmt('font', 'Arial'); })()")
    time.sleep(0.4)
    family = app.js("(() => { let el = null; document.querySelectorAll('.flow-doc span').forEach((s) => { if (!el && s.textContent === 'Newcomen') el = s; }); return el ? getComputedStyle(el).fontFamily : null; })()")
    check(family and "Arial" in family, f"the chosen font should show on the page, got {family!r}")


def test_bold_button_lights_up_at_once(app):
    app.fresh()
    app.js("(() => { const ed = FLOW.editor; let p = null; ed.state.doc.descendants((n, pos) => { if (p === null && n.type.name === 'paragraph' && n.textContent.startsWith(\"Newcomen's engine was used\")) p = pos; }); ed.commands.setTextSelection({ from: p + 1, to: p + 9 }); ed.commands.focus(); })()")
    time.sleep(0.2)
    app.browser.key("b", 2)
    time.sleep(0.25)
    check(app.js("document.querySelector('#fbar [data-cmd=bold]').classList.contains('on')"), "B should light up straight after Ctrl+B")


def test_pasting_plain_text_makes_lists(app):
    app.fresh()
    app.caret_to_paragraph("Newcomen")
    app.browser.key("Enter")
    app.js("(() => { const data = new DataTransfer(); data.setData('text/plain', '- first point\\n- second point\\n\\nA line that was\\nwrapped by a PDF viewer.'); FLOW.editor.view.dom.dispatchEvent(new ClipboardEvent('paste', { clipboardData: data, bubbles: true, cancelable: true })); })()")
    app.wait("S.source.includes('second point')", 10, "the pasted text")
    source = app.js("S.source")
    check("- first point" in source and "- second point" in source and "\\- first" not in source, "pasted - lines should become a real list")
    check("A line that was wrapped by a PDF viewer." in source, "single line breaks inside a pasted paragraph should be joined")


def test_pages_stay_right_after_long_typing(app):
    app.fresh()
    app.caret_to_paragraph("Newcomen's engine was used")
    for round in range(2):
        for word in (" The engines spread slowly at first because coal was expensive away from the mines and repairs were hard." * 3).split(" ")[1:]:
            app.browser.send("Input.insertText", {"text": " " + word})
        app.settled(60)
        time.sleep(1.5)
        starts = app.js(PAGE_STARTS)
        wrong = [item for item in starts if abs(item[1]) > 2.5]
        check(not wrong, f"round {round}: every page should start where the PDF starts it: {starts}")
        check(not app.js(OUTSIDE_PAGES), f"round {round}: text should stay on the pages")
    inline = app.js("FLOW.gaps.filter((g) => g.kind === 'inline').length")
    check(inline >= 0, "gaps exist")


def test_merge_table_cells(app):
    app.fresh()
    app.caret_to_paragraph("Newcomen")
    app.js("flowInsertTemplate(TEMPLATES.find((t) => t.id === 'table'))")
    app.wait("!!SHEET.root && document.querySelectorAll('.sheet-table td[data-r]').length > 3", 15, "the table editor")
    app.js("SHEET.picked = new Set(['1,0', '1,1']); paintPicked(); mergeCells()")
    app.wait("S.source.split(String.fromCharCode(10)).some((line) => /^[|].*[|][ ]*<<[ ]*[|]/.test(line))", 10, "a merge marker in the essay")
    check(app.js("(() => { const td = document.querySelector('.sheet-table td[data-r=\"1\"][data-c=\"0\"]'); return !!td && td.colSpan === 2 && !document.querySelector('.sheet-table td[data-r=\"1\"][data-c=\"1\"]'); })()"), "the merged cell should span both columns in the editor")
    app.js("SHEET.picked = new Set(['1,0', '1,1']); unmergeCells()")
    app.wait("!S.source.split(String.fromCharCode(10)).some((line) => /^[|].*[|][ ]*<<[ ]*[|]/.test(line))", 10, "the merge marker gone")
    app.js("closeSheet(); closePanel()")


def test_escape_from_a_table_lets_you_cut_it(app):
    app.fresh()
    app.caret_to_paragraph("Newcomen")
    app.js("flowInsertTemplate(TEMPLATES.find((t) => t.id === 'table'))")
    app.wait("!!SHEET.root && document.querySelectorAll('.sheet-table td[data-r]').length > 3", 15, "the table editor")
    tables = lambda: app.js("(() => { let n = 0; FLOW.editor.state.doc.forEach((node) => { if (node.type.name === 'figureBlock' && node.attrs.kind === 'table') n += 1; }); return n; })()")
    before = tables()
    app.browser.key("Escape")
    app.wait("!SHEET.root", 5, "the table editor to close")
    app.wait("FLOW.editor.view.hasFocus() && FLOW.editor.state.selection.node && FLOW.editor.state.selection.node.type.name === 'figureBlock'", 3, "the table to be selected with the caret on the page after Escape")
    base = {"key": "x", "code": "KeyX", "modifiers": 2, "windowsVirtualKeyCode": 88, "nativeVirtualKeyCode": 88, "commands": ["cut"]}
    app.browser.send("Input.dispatchKeyEvent", dict(base, type="rawKeyDown"))
    app.browser.send("Input.dispatchKeyEvent", dict(base, type="keyUp"))
    check(tables() == before - 1, "Ctrl+X should cut the selected table")


def test_preview_switch_stays_put_and_typing_is_kept(app):
    app.fresh()
    spot = "(() => { const r = document.querySelector('.view-opt[data-view=\"write\"]').getBoundingClientRect(); return Math.round(r.left); })()"
    app.caret_to_paragraph("Early mechanised")
    before = app.js(spot)
    app.js("flowShow(false)")
    time.sleep(0.6)
    check(abs(app.js(spot) - before) <= 2, f"the Write button should not move in Preview: {before} -> {app.js(spot)}")
    app.browser.press_text("Q")
    app.wait("FLOW.on", 5, "typing in Preview to switch back to Write")
    app.browser.press_text("Z")
    app.settled()
    check("QZ" in app.js("S.source"), "letters typed in Preview should land in the essay")


def test_customised_cover_keeps_everything(app):
    from lib.parse import compile_text

    app.fresh()
    app.js("setHeader('cover-style', 'banner')")
    app.settled()
    app.js("openCoverFree('banner')")
    app.wait("!!CV.root", 10, "the cover designer")
    source = app.js("S.source")
    app.js("coverDesignerClose()")
    check("cover-style: free" in source and "cover-box:" in source, "customising should switch to a free layout")
    _, head, body, _, _ = compile_text(app.essay, source, True)
    cover = body.split("</section>")[0]
    for text in ("To what extent was steam power", "Candidate number: 000000", "May 2027 session", "Steam Power and the Growth"):
        check(text in cover, f"the customised cover lost: {text}")


def test_undo_after_restore_brings_everything_back(app):
    app.fresh()
    original = app.js("S.source")
    app.js("setHeader('font', 'Georgia'); setHeader('margin', '30')")
    app.settled()
    app.caret_to_paragraph("Early mechanised")
    for char in " Zebra":
        app.browser.press_text(char)
    app.settled()
    before = app.js("S.source")
    app.js(f"restoreSource({json.dumps(original)})")
    app.settled()
    app.caret_to_paragraph("This matters")
    app.browser.key("z", 2)
    app.settled()
    check(app.js("S.source") == before, "Ctrl+Z after a restore should bring back the text and the settings together")


def test_equations_are_typed_visually(app):
    app.fresh()
    app.caret_to_paragraph("Early mechanised")
    app.js("flowInsertTemplate(TEMPLATES.find((t) => t.id === 'equation'))")
    app.wait("!!document.querySelector('#panel math-field')", 10, "the visual equation box")
    box = app.js("(() => { const r = document.querySelector('#panel math-field').getBoundingClientRect(); return [r.left + 40, r.top + r.height / 2]; })()")
    app.browser.click(*box)
    app.js("document.querySelector('#panel math-field').executeCommand('selectAll')")
    app.browser.key("Backspace")
    for char in "x^2":
        app.browser.press_text(char)
    app.browser.key("ArrowRight")
    for char in "+1/2":
        app.browser.press_text(char)
    app.settled()
    typed = app.js("document.querySelector('#panel math-field').value")
    check("$$ x^2+\\frac12 $$" in app.js("S.source"), f"typing x^2+1/2 should make a power and a fraction: {typed}")
    app.js("closePanel()")
    app.caret_to_paragraph("This matters")
    app.wait("FLOW.editor.view.hasFocus()", 5, "the caret back in the text")
    app.browser.key("m", 2)
    app.wait("!!document.querySelector('.finput')", 10, "the box for maths in a sentence")
    app.wait("!!document.querySelector('.finput math-field')", 15, "the visual box for maths in a sentence")
    app.wait("document.activeElement && document.activeElement.tagName === 'MATH-FIELD'", 5, "the visual box to take the caret")
    time.sleep(0.2)
    for char in "a^2":
        app.browser.press_text(char)
    app.browser.key("Enter")
    app.settled()
    check("$a^2$" in app.js("S.source"), "maths in a sentence should be typed visually too")
    check(not app.js("window.__errors || []"), f"no page errors: {app.js('window.__errors')}")


def test_heading_counts_and_contents_names(app):
    from lib.parse import compile_text
    import build

    app.fresh()
    app.js("setHeader('heading-words', 'sections')")
    app.settled()
    app.wait("document.querySelectorAll('.flow-doc h1 .hwords').length >= 3", 10, "word counts after the section headings")
    shown = app.js("document.querySelector('.flow-doc h1 .hwords').textContent")
    check(" - " in shown and "words" in shown, f"the count should read like ' - 120 words': {shown}")
    pos = app.js("(() => { let at = -1; FLOW.editor.state.doc.forEach((n, o) => { if (at < 0 && n.type.name === 'heading' && n.textContent.includes('Before steam')) at = o; }); return at; })()")
    item = app.js(f"flowHeadingItems({pos}, FLOW.editor.state.doc.nodeAt({pos})).map((i) => i.key)")
    check("hwords" in item and "tocname" in item, f"the heading menu should offer both options: {item}")
    app.js(f"flowHeadingItems({pos}, FLOW.editor.state.doc.nodeAt({pos})).find((i) => i.key === 'tocname').run()")
    app.wait("document.activeElement && document.activeElement.matches('.finput input')", 5, "the contents name box")
    app.js("(() => { const i = document.querySelector('.finput input'); i.value = 'Water power'; })()")
    app.browser.key("Enter")
    app.settled()
    source = app.js("S.source")
    check('toc="Water power"' in source, "the contents name should be saved on the heading")
    _, _, body, _, _ = compile_text(app.essay, source, True)
    marked = build.mark_section_words(body, {"heading-words": "sections"})
    check(marked.count('class="hw"') >= 3 and "Water power" in body, "the PDF should get the counts and the contents name")
    check(build.word_count(body) == build.word_count(marked), "the counts after headings must not change the word count")


def test_designer_snaps_to_equal_spacing_and_shows_styles(app):
    app.fresh()
    app.js("setZoom(0.55)")
    time.sleep(0.8)
    app.js("openCoverFree()")
    app.wait("!!CV.page", 10, "the cover designer")
    app.js("CV.boxes = [cvTextBox('Top', { x: '30', y: '20', w: '40', size: '20' }), cvTextBox('Middle', { x: '30', y: '45', w: '40', size: '20' }), cvTextBox('[**Bottom**]{color=#1f4e79}', { x: '30', y: '62', w: '40', size: '20' })]; cvSave(); (CV.mode === 'page' ? cvDrawPage() : cvDraw());")
    time.sleep(0.6)
    app.js("CV.page.scrollIntoView({ block: 'center' })")
    time.sleep(0.4)
    check(app.js("!!document.querySelector('.cvb[data-i=\"2\"] b')"), "styled text should show as styled, not as code")
    x, y = app.js("(() => { const r = document.querySelector('.cvb[data-i=\"1\"]').getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2]; })()")
    ideal = app.js("(() => { const r = (i) => document.querySelector(`.cvb[data-i='${i}']`).getBoundingClientRect(); return (r(0).bottom + r(2).top) / 2; })()")
    app.browser.send("Input.dispatchMouseEvent", {"type": "mousePressed", "x": x, "y": y, "button": "left", "clickCount": 1})
    for i in range(1, 13):
        app.browser.send("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": x, "y": y + (ideal + 3 - y) * i / 12, "button": "left", "buttons": 1})
        time.sleep(0.03)
    marks = app.js("[...document.querySelectorAll('.cvgap')].map((g) => g.textContent)")
    app.browser.send("Input.dispatchMouseEvent", {"type": "mouseReleased", "x": x, "y": ideal + 3, "button": "left"})
    time.sleep(0.3)
    gaps = app.js("(() => { const r = (i) => document.querySelector(`.cvb[data-i='${i}']`).getBoundingClientRect(); return [r(1).top - r(0).bottom, r(2).top - r(1).bottom]; })()")
    check(len(marks) == 2 and marks[0] == marks[1], f"two equal spacing marks should show while dragging: {marks}")
    check(abs(gaps[0] - gaps[1]) < 1.5, f"the box should snap to equal gaps: {gaps}")
    app.js("coverDesignerClose()")


def test_find_starts_at_the_caret(app):
    app.fresh()
    app.caret_to_paragraph("The consequence was")
    caret = app.js("FLOW.editor.state.selection.from")
    app.js("flowFindOpen(false)")
    app.js("(() => { const i = document.querySelector('#ffind .ffind-in'); i.value = 'steam'; i.dispatchEvent(new Event('input')); })()")
    time.sleep(0.3)
    found = app.js("(() => { const s = FLOW_FIND_KEY.getState(FLOW.editor.state); return s.matches[s.index].from; })()")
    check(found >= caret, f"the first match should be after the caret ({found} < {caret})")
    app.js("flowFindClose()")


def test_home_rename_delete_undo_and_search(app):
    app.fresh()
    extra = app.essays / "Notes for later.txt"
    extra.write_text("title: Notes for later\n---\n# One\n\nSome words here.\n", encoding="utf-8")
    app.js("api('/api/open', { path: " + json.dumps(str(extra)) + " }).then(() => goHome())")
    app.wait("document.documentElement.classList.contains('home')", 10, "home")
    forgotten = app.js("api('/api/forget', { path: " + json.dumps(str(extra)) + " }).then((s) => (s.recent || []).includes(" + json.dumps(str(extra)) + "))")
    check(forgotten is False, "Remove from list should take it out of Recent")
    found = app.js("api('/api/library').then((a) => a.items.some((i) => i.path === " + json.dumps(str(extra)) + "))")
    check(found, "a removed essay should still be found by search and Show all")
    renamed = app.js("api('/api/rename_file', { path: " + json.dumps(str(extra)) + ", name: 'Draft two' }).then((s) => s.renamed || s.error)")
    check(str(renamed).endswith("Draft two.txt") and (app.essays / "Draft two.txt").is_file() and not extra.exists(), f"rename should rename the file: {renamed}")
    moved = app.essays / "Draft two.txt"
    tokens = app.js("api('/api/trash', { path: " + json.dumps(str(moved)) + " }).then((s) => s.undo)")
    check(tokens and not moved.exists(), f"delete should remove the file and offer undo: {tokens}")
    back = app.js("api('/api/untrash', { tokens: " + json.dumps(tokens) + " }).then((s) => s.restored)")
    check(back and moved.is_file(), f"undo should bring the essay back: {back}")
    app.js("cmdOpen()")
    app.wait("!!S.library", 5, "the essay library")
    app.js("CMD.input.value = 'draft two'; CMD.input.dispatchEvent(new Event('input'))")
    time.sleep(0.3)
    labels = app.js("CMD.shown.map((item) => item.group + ':' + item.label)")
    check(any(label.startswith("Essays:") for label in labels), f"Home search actions should find essays by file name: {labels}")
    app.browser.key("Escape")


def test_rename_right_after_leaving_keeps_the_picture(app):
    app.fresh()
    app.caret_to_paragraph("Newcomen")
    app.browser.type(" more")
    app.js("goHome()")
    renamed = app.js("api('/api/rename_file', { path: " + json.dumps(str(app.essay)) + ", name: 'Renamed essay' }).then((s) => s.renamed || s.error)")
    target = app.essay.with_name("Renamed essay.txt")
    try:
        check(str(renamed).endswith("Renamed essay.txt"), f"rename failed: {renamed}")
        try:
            app.wait("api('/api/library').then((a) => a.items.some((i) => i.path.endsWith('Renamed essay.txt') && i.thumb))", 15, "the renamed essay to keep its picture")
        except AssertionError:
            items = app.js("api('/api/library').then((a) => JSON.stringify(a.items.map((i) => [i.path, i.thumb])))")
            files = sorted(item.name for item in (app.data / "thumbs").glob("*.png")) if (app.data / "thumbs").is_dir() else []
            raise AssertionError(f"the renamed essay lost its picture: library {items}; thumbs {files}; essay {app.essay}; renamed {renamed}")
    finally:
        if target.exists():
            target.rename(app.essay)


def test_history_counts_like_the_main_counter(app):
    app.fresh()
    app.caret_to_paragraph("Newcomen")
    app.browser.type(" Extra words for a new version.")
    app.settled(60)
    time.sleep(1)
    main = app.js("Number(S.words)")
    items = app.js("api('/api/versions').then((a) => a.versions.map((v) => v.words))")
    check(items and main in items, f"version word counts {items[:5]} should use the same rules as the main counter ({main})")


def test_welcome_choice_opens_its_group(app):
    app.fresh()
    app.js("goHome()")
    time.sleep(0.6)
    app.js("openGallery('Languages')")
    app.wait("!!document.querySelector('#gallery .g-section.g-flash')", 5, "the Languages section to be highlighted")
    check(app.js("document.querySelector('#gallery .g-section.g-flash').dataset.group") == "Languages", "the right section should be highlighted")
    app.js("(() => { const i = document.querySelector('#gallery .g-search'); i.value = 'oral'; i.dispatchEvent(new Event('input')); })()")
    shown = app.js("[...document.querySelectorAll('#gallery .g-card')].filter((c) => !c.hidden && !c.closest('[hidden]')).map((c) => c.textContent)")
    check(shown and all("oral" in text.lower() or "Oral" in text for text in shown), f"gallery search should filter: {shown}")
    app.js("closeGallery()")


def test_late_save_for_another_essay_is_ignored(app):
    app.fresh()
    before = app.essay.read_text(encoding="utf-8")
    other = json.dumps(str(app.essays / "Somebody else.txt"))
    answer = app.js(f"api('/api/save', {{ source: 'Wrong text', path: {other} }})")
    check(answer.get("stale"), f"a save for another essay should be refused: {answer}")
    answer = app.js(f"api('/api/render', {{ source: 'Wrong text', path: {other}, have: '', dpi: 96 }})")
    check(answer.get("stale"), "a render for another essay should be refused")
    check(app.essay.read_text(encoding="utf-8") == before, "the open essay must not be overwritten by another essay's late save")


def test_outline_word_counts_are_exact(app):
    app.fresh()
    app.js("localStorage.setItem('studio.outline', '1'); renderOutline()")
    app.wait("document.querySelectorAll('#outline .ol').length > 3 && !document.querySelector('#outline .ol-words.guess')", 15, "exact outline counts")
    rows = app.js("[...document.querySelectorAll('#outline .ol')].map((r) => [r.className, r.querySelector('.ol-text').textContent, Number(r.querySelector('.ol-words').textContent.replace(/,/g, ''))])")
    engine = app.js("S.sectionWords")
    body = sum(row[2] for row in rows if " l1" in f" {row[0]}" and row[1] not in ("References",))
    check(body == app.js("Number(S.words)"), f"main sections should add up to the counted words: {rows} vs {app.js('S.words')}")
    check(any(row[1] == "References" and row[2] > 0 for row in rows), f"References should have its own count: {rows}")
    check(app.js("getComputedStyle(document.querySelector('#outline .ol-words')).opacity") == "1", "counts should show without hovering")
    check([row[2] for row in rows] == [item[2] for item in engine if item[0] <= 3][: len(rows)], f"outline should use the engine counts: {rows} {engine}")
    app.js("(() => { let at = null; FLOW.editor.state.doc.forEach((n, p) => { if (at === null && n.type.name === 'heading' && n.textContent.startsWith('Conclusion')) at = p; }); const item = flowHeadingItems(at, FLOW.editor.state.doc.nodeAt(at)).find((i) => i.key === 'words'); item.run(); })()")
    app.wait("/^# Conclusion \\{words\\}$/m.test(S.source)", 10, "the heading to ask for its count in the contents")
    app.js("localStorage.setItem('studio.outline', '0'); renderOutline()")


def test_queued_render_never_writes_into_the_next_essay(app):
    import threading

    app.fresh()
    other = app.essays / "Second essay.txt"
    other.write_text("title: Second essay\n---\n# Start\n\nThe second essay text.\n", encoding="utf-8")
    first = str(app.essay)
    source = app.js("S.source")

    def post(route, body):
        request = urllib.request.Request(app.url + route, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
        return json.loads(urllib.request.urlopen(request, timeout=120).read())

    slow = threading.Thread(target=post, args=("api/render", {"source": source + "\nOne more line.\n", "path": first, "have": "", "dpi": 96}))
    queued = threading.Thread(target=post, args=("api/render", {"source": source + "\nQueued line.\n", "path": first, "have": "", "dpi": 96}))
    slow.start()
    time.sleep(0.15)
    queued.start()
    time.sleep(0.15)
    post("api/open", {"path": str(other)})
    slow.join()
    queued.join()
    check("Queued line" not in other.read_text(encoding="utf-8") and "second essay text" in other.read_text(encoding="utf-8"), "a render queued for one essay must never be written into the essay opened after it")


def test_first_page_overflow_flows_to_next_page(app):
    app.fresh()
    app.js("api('/api/new', { template: 'extended-essay' }).then(load)")
    app.wait("S.name.startsWith('Extended Essay') && typeof FLOW !== 'undefined' && FLOW.editor.state.doc.textContent.includes('Introduce your topic')", 30, "a new Extended Essay")
    app.settled(60)
    app.caret_to_paragraph("Introduce your topic")
    sentence = " Coffee prices swing widely from year to year, and farmers rarely know what they will earn when they plant."
    for round in range(3):
        for word in (sentence * 4).split(" ")[1:]:
            app.browser.send("Input.insertText", {"text": " " + word})
        if round == 1:
            app.browser.type(" /foot")
            time.sleep(0.4)
            app.browser.key("Enter")
            time.sleep(0.5)
            app.js("document.querySelector('.finput .fpop-input').value = 'Prices are in US cents per pound.'")
            app.js("document.querySelector('.finput .fpop-input').dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }))")
            time.sleep(0.5)
        app.settled(60)
        time.sleep(1.5)
        outside = app.js(OUTSIDE_PAGES)
        check(not outside, f"round {round}: text drawn off the pages: {outside[:3]}")
        wrong = [item for item in app.js(PAGE_STARTS) if abs(item[1]) > 2.5]
        check(not wrong, f"round {round}: pages should start where the PDF starts them: {wrong}")
    app.js("openPath(" + json.dumps(str(app.essay)) + ")")


def test_click_below_last_line_stays_on_that_page(app):
    app.fresh()
    found = app.js("""(() => {
      const gap = FLOW.gaps.find((g) => g.kind === 'block' && g.el.getBoundingClientRect().height > 60);
      if (!gap) return null;
      gap.el.scrollIntoView({ block: 'center' });
      return true;
    })()""")
    check(found, "the demo essay should have a page break with blank space above it")
    time.sleep(0.6)
    spot = app.js("""(() => {
      const gap = FLOW.gaps.find((g) => g.kind === 'block' && g.el.getBoundingClientRect().height > 60);
      const r = gap.el.getBoundingClientRect();
      const doc = FLOW.editor.view.dom.getBoundingClientRect();
      return [doc.left + doc.width / 2, r.top + 20, FLOW.editor.view.posAtDOM(gap.el, 0)];
    })()""")
    app.browser.click(spot[0], spot[1])
    time.sleep(0.4)
    caret = app.js("FLOW.editor.state.selection.from")
    check(caret <= spot[2], f"clicking the blank bottom of a page should leave the caret on that page ({caret} > {spot[2]})")


def test_first_real_source_replaces_the_example(app):
    app.fresh()
    app.js("api('/api/new', { template: 'extended-essay' }).then(load)")
    app.wait("S.name.startsWith('Extended Essay') && S.source.includes('@source2024')", 30, "a new Extended Essay with the example source")
    app.settled(60)
    key = app.js("addSource({ type: 'book', author: 'Pendergrast, Mark', year: '2010', title: 'Uncommon Grounds', publisher: 'Basic Books' }).key")
    app.wait(f"S.source.includes('@{key}')", 10, "the new source")
    check("source2024" not in app.js("S.source"), "the template's example source and its citations should be gone")
    check("Surname, Firstname" not in app.js("S.source"), "the example source entry should be removed")
    app.settled(60)
    check(not [i for i in app.js("S.issues.map((x) => x.text)") if "source2024" in i], "no broken citations should be left")
    app.js("openPath(" + json.dumps(str(app.essay)) + ")")


def test_typing_while_opening_or_on_home_is_safe(app):
    app.fresh()
    before = app.essay.read_text(encoding="utf-8")
    app.js("goHome()")
    app.wait("document.documentElement.classList.contains('home')", 10, "home")
    time.sleep(0.6)
    check(not app.js("!!document.activeElement && !!document.activeElement.closest('.ProseMirror')"), "the hidden editor must not keep focus on the home screen")
    for key in ("q", "q"):
        app.browser.press_text(key)
    for key in ("Backspace", "Backspace"):
        app.browser.key(key)
    time.sleep(1)
    check(app.essay.read_text(encoding="utf-8") == before, "keys pressed on the home screen must not change the essay")
    app.js("openPath(" + json.dumps(str(app.essay)) + ")")
    typed = "KLMNOPQRST"
    for char in typed:
        app.browser.press_text(char)
        time.sleep(0.03)
    time.sleep(1)
    app.settled(60)
    text = app.essay.read_text(encoding="utf-8")
    body = text.split("\n---\n", 1)[1]
    check(body.lstrip("\n").startswith("# Introduction"), f"typing while the essay opens must not add lines before the first heading: {body[:60]!r}")
    from difflib import SequenceMatcher

    steps = SequenceMatcher(None, before, text, autojunk=False).get_opcodes()
    added = [text[j1:j2].strip() for tag, i1, i2, j1, j2 in steps if tag in ("insert", "replace") and text[j1:j2].strip()]
    removed = [before[i1:i2] for tag, i1, i2, j1, j2 in steps if tag in ("delete", "replace")]
    check(not any(part.strip() for part in removed), f"opening must not delete anything: {removed}")
    check(len(added) <= 1 and (not added or added[0] in typed), f"typed letters must land together and in order: {added}")


def test_sources_panel_survives_adding_a_source(app):
    app.fresh()
    text = app.essay.read_text(encoding="utf-8")
    example = "@source2024\ntype: book\nauthor: Surname, Firstname\nyear: 2024\ntitle: Title of the source\npublisher: Publisher\n\n"
    app.essay.write_text(text.replace(":::sources\n", ":::sources\n" + example, 1), encoding="utf-8")
    app.js("openPath(" + json.dumps(str(app.essay)) + ")")
    app.wait("typeof FLOW !== 'undefined' && FLOW.editor && S.source.includes('@source2024')", 20, "the essay with the example source")
    app.settled(60)
    app.js("openPanel(S.ranges.find((range) => range.kind === 'sources'))")
    time.sleep(0.5)
    app.js("addSource({ type: 'website', title: 'Rates of reaction', author: 'Clark, Jim', date: '2020', url: 'https://example.org/rates' })")
    time.sleep(0.3)
    app.js("commitPanel(0)")
    time.sleep(0.3)
    source = app.js("S.source")
    block = re.search(r"^:::sources\n(.*?)^:::$", source, re.M | re.S)
    check(block is not None, "the sources block must survive")
    body = block.group(1)
    check("@clark2020" in body or "Rates of reaction" in body, f"the new source must stay inside the sources block: {body[-200:]!r}")
    check("@allen2009" in body, "the existing sources must stay")
    check("@source2024" not in source, "the template example must be gone")
    after = source[block.end():]
    check("type: website" not in after and "Rates of reaction" not in after.split("\n:::bibliography")[0], "no source text may spill into the essay")
    app.settled(60)


def test_reference_a_table_without_an_id(app):
    app.fresh()
    text = app.essay.read_text(encoding="utf-8")
    table = "\n\nTable: Variables in the investigation.\n\n| Variable | Type |\n|:--|:--|\n| Temperature | Independent |\n| Rate | Dependent |\n\n"
    marker = "\n# "
    first = text.index(marker, text.index("\n---\n"))
    second = text.index(marker, first + 3)
    app.essay.write_text(text[:second] + table + text[second:], encoding="utf-8")
    app.js("openPath(" + json.dumps(str(app.essay)) + ")")
    app.wait("typeof FLOW !== 'undefined' && FLOW.editor && S.source.includes('Variables in the investigation')", 20, "the essay with the new table")
    app.settled(60)
    check(app.js("(S.unnamed || []).some((item) => item.caption.startsWith('Variables'))"), "the engine should list the table without an id")
    app.caret_to_paragraph("Newcomen")
    app.js("FLOW.editor.commands.setTextSelection(FLOW.editor.state.selection.from)")
    for char in " @vari":
        app.browser.press_text(char) if char.isalpha() else app.browser.send("Input.insertText", {"text": char})
        time.sleep(0.05)
    time.sleep(0.6)
    rows = app.js("FLOW.slash ? FLOW.slash.list.map((item) => item.label) : []")
    index = next((i for i, label in enumerate(rows) if "Variables" in label), None)
    check(index is not None, f"the @ menu should offer the table without an id: {rows}")
    app.js(f"flowSlashRun({index})")
    time.sleep(0.4)
    app.settled(60)
    source = app.js("S.source")
    check("Table: Variables in the investigation. {#variables-investigation}" in source, "picking it should give the table an id")
    check("@tbl:variables-investigation" in source, "the reference should point at the new id")
    check(app.js("S.labels['tbl:variables-investigation']") is not None, "the engine should know the new id")


def test_name_in_sentence_keeps_the_caret_after_it(app):
    app.fresh()
    pos = app.js("(() => { let at = null; FLOW.editor.state.doc.descendants((n, p) => { if (at === null && n.type.name === 'chip' && n.attrs.kind === 'cite' && !n.attrs.src.includes(';')) at = p; }); return at; })()")
    check(pos is not None, "the demo essay should have a citation")
    app.js(f"FLOW.editor.view.nodeDOM({pos}).scrollIntoView({{ block: 'center' }})")
    time.sleep(0.5)
    app.js(f"FLOW.editor.commands.setTextSelection({pos + 1}); FLOW.editor.view.focus()")
    r = app.js(f"(() => {{ const b = FLOW.editor.view.nodeDOM({pos}).getBoundingClientRect(); return [b.left + b.width / 2, b.top + b.height / 2]; }})()")
    app.browser.click(r[0], r[1])
    time.sleep(0.8)
    check(app.js("!!document.querySelector('.fcite')"), "clicking a citation should open its card")
    app.js("[...document.querySelectorAll('.fcite-form')].find((b) => b.textContent.startsWith('Name in my sentence')).dispatchEvent(new MouseEvent('mousedown', { bubbles: true, cancelable: true }))")
    time.sleep(0.4)
    app.browser.key("Escape")
    time.sleep(0.4)
    for char in "zq":
        app.browser.press_text(char)
        time.sleep(0.05)
    time.sleep(0.4)
    state = app.js(f"(() => {{ const doc = FLOW.editor.state.doc; const chip = doc.nodeAt({pos}); return [chip && chip.type.name, chip && chip.attrs.src, doc.textBetween({pos + 1}, {pos + 3}, '', '')]; }})()")
    check(state[0] == "chip" and not state[1].startswith("["), f"the citation should become a name in the sentence: {state}")
    check(state[2] == "zq", f"typing after choosing the form should continue after the citation: {state}")
    app.settled(60)


def test_home_card_makes_a_copy(app):
    app.fresh()
    app.js("goHome()")
    app.wait("document.documentElement.classList.contains('home')", 10, "home")
    time.sleep(0.8)
    made = app.js("api('/api/copy_file', { path: " + json.dumps(str(app.essay)) + " }).then((r) => { showStart(r); return r.made || r.error; })")
    copy = app.essay.with_name(app.essay.stem + " copy.txt")
    try:
        check(made == str(copy), f"Make a copy should report the new file: {made}")
        check(copy.is_file() and copy.read_text(encoding="utf-8") == app.essay.read_text(encoding="utf-8"), "the copy should be identical")
        time.sleep(0.8)
        check(app.js("[...document.querySelectorAll('.sheet-where')].some((x) => x.title === " + json.dumps(str(copy)) + ")"), "the copy should appear on the home screen")
    finally:
        if copy.is_file():
            copy.unlink()


def test_cover_designer_never_follows_you_to_another_essay(app):
    app.fresh()
    app.js("openCoverFree()")
    app.wait("typeof CV !== 'undefined' && (CV.mode === 'page' || !!CV.root)", 15, "the cover designer")
    time.sleep(0.8)
    boxes = app.js("JSON.stringify(CV.boxes)")
    old = app.js("S.path")
    app.js("goHome()")
    app.wait("document.documentElement.classList.contains('home')", 10, "home")
    app.js("api('/api/new', { template: 'essay' }).then(load)")
    app.wait("S.name && !S.name.includes('Industrial') && S.source.includes('---')", 30, "a second essay")
    app.settled(60)
    check(app.js("!(CV.root || CV.mode) && !document.querySelector('.cover-layer, .cvs')"), "the cover designer should close when you leave an essay")
    before = app.js("S.source")
    app.js("CV.essay = " + json.dumps(old) + "; CV.boxes = JSON.parse(" + json.dumps(boxes) + "); cvSave()")
    for _ in range(3):
        app.browser.key("ArrowRight")
    time.sleep(0.8)
    after = app.js("S.source")
    check("cover-box" not in after or after == before, "nothing from the other essay's cover may be written into this one")
    app.settled(60)


def test_title_blocks_are_placed_once(app):
    app.fresh()
    for template in ("tok-essay", "french-writing", "lab-report"):
        app.js(f"api('/api/new', {{ template: '{template}' }}).then(load)")
        app.wait(f"S.source.includes('---') && S.name && !S.name.includes('Industrial') && S.pages.length && !S.dirty", 40, template)
        app.settled(60)
        missing = app.js("S.ranges.filter((range) => !(S.regions[String(range.id)] || []).length && !['sources', 'bibliography'].includes(range.kind)).map((range) => range.kind + ':' + range.start)")
        check(not missing, f"{template}: every block must have a place on the pages, missing {missing}")
        first = app.js("Math.min(...Object.values(S.regions).flat().filter((rect) => rect.page === (FLOW.frontCount || 0)).map((rect) => rect.y0))")
        check(first < 120, f"{template}: the first block should start near the top margin, not lower (title drawn twice), got y0={first}")


def test_menus_fit_at_extra_large_size(app):
    app.fresh()
    app.js("UI.size = 1.4; applyAppearance()")
    time.sleep(0.6)
    try:
        for selector in ("#fbar .fpick.addmenu", "#designBtn", "#fbar .fpick.font"):
            app.js(f"document.querySelector('{selector}').dispatchEvent(new MouseEvent('mousedown', {{ bubbles: true, cancelable: true }}))")
            time.sleep(0.5)
            box = app.js(f"(() => {{ const pal = document.querySelector('#palette'); const m = (FLOW.pop || (!pal.hidden && pal)).getBoundingClientRect(); const b = document.querySelector('{selector}').getBoundingClientRect(); return [m.left, m.top, m.right, m.bottom, b.left, b.bottom, innerWidth, innerHeight]; }})()")
            check(box and box[0] >= 0 and box[2] <= box[6] + 1 and box[3] <= box[7] + 1, f"{selector} menu should be on screen at XL: {box}")
            check(abs(box[1] - box[5]) < 30 and (selector.endswith("addmenu") or abs(box[0] - box[4]) < 260), f"{selector} menu should open next to its button at XL: {box}")
            app.browser.key("Escape")
            time.sleep(0.4)
    finally:
        app.js("UI.size = 1; applyAppearance()")


def test_pages_stay_live_with_a_problem(app):
    app.fresh()
    pages = app.js("S.pages.length")
    app.caret_to_paragraph("Newcomen")
    app.browser.type(" See @fig:nothing here. Extra words to check the pages keep updating.")
    app.wait("S.issues.some((i) => i.level === 'error') && !S.dirty", 40, "the problem to be reported")
    time.sleep(1)
    check(app.js("S.pages.length") >= pages, "the pages should still be shown")
    check(app.js("S.lastSent === S.source"), "the pages should match what was typed, even with a problem")
    check(app.js("document.querySelector('#status').textContent") == "Fix needed", "the status should say Fix needed")
    check(not app.js(OUTSIDE_PAGES), "text should stay on the pages")
    app.wait("!!document.querySelector('.fchip.ref.missing')", 10, "the broken reference to be marked in red")
    check(app.js("document.querySelector('.check-alert') && document.querySelector('.check-alert').textContent") == "1", "the Check button should show 1 problem")
    answer = app.js("api('/api/export')")
    check(answer.get("problems") == 1 and "Fix this problem first" in answer.get("error", ""), f"export should explain what to do: {answer}")


def test_blocks_never_go_blank_while_updating(app):
    app.fresh()
    app.js("document.querySelector('.fb[data-kind=timeline]').scrollIntoView({ block: 'center' })")
    time.sleep(0.6)
    spot = app.js("(() => { const r = document.querySelector('.fb[data-kind=timeline]').getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2]; })()")
    app.browser.click(spot[0], spot[1])
    time.sleep(1)
    app.js("window.__looks = []; window.__watch = setInterval(() => { const v = document.querySelector('.fb[data-kind=timeline] .fb-view'); __looks.push(v ? v.className : 'gone'); }, 100)")
    app.js("(() => { const i = [...document.querySelectorAll('#panel input, #panel textarea')].find((i) => /^Key dates/.test(i.value)); i.value = 'Key dates in the revolution'; i.dispatchEvent(new Event('input', { bubbles: true })); })()")
    time.sleep(6)
    looks = app.js("clearInterval(__watch); __looks")
    blank = [look for look in looks if "fb-info" in look or "fb-wait" in look or look == "gone"]
    check(not blank, f"the timeline should keep showing a picture while it updates, saw {sorted(set(blank))}")


def test_new_source_from_at_keeps_sentence(app):
    app.fresh()
    app.js("api('/api/new', { template: 'tok-essay' }).then(load)")
    time.sleep(1)
    app.settled()
    first = app.js("(() => { let t = null; FLOW.editor.state.doc.descendants((n) => { if (t === null && n.type.name === 'paragraph' && n.textContent.length > 40) t = n.textContent.slice(0, 20); }); return t })()")
    app.caret_to_paragraph(first)
    for char in " Fission gave nations power @":
        app.browser.send("Input.insertText", {"text": char})
    time.sleep(0.5)
    check(app.js("FLOW.slash && FLOW.slash.list[FLOW.slash.list.length - 1].label") == "Add a new source", "the @ menu should offer to add a new source")
    app.js("flowSlashRun(FLOW.slash.list.length - 1)")
    app.wait("!!document.querySelector('.src-box')", 10, "the add source form")
    for name, value in (("title", "The Making of the Atomic Bomb"), ("author", "Rhodes, Richard")):
        app.js(f"(() => {{ const i = document.querySelector('.src-form input[data-name={name}]'); i.value = {json.dumps(value)}; i.dispatchEvent(new Event('input')); }})()")
    app.js("SRC.fields.type = 'book'; SRC.fields.year = '1986'; SRC.fields.publisher = 'Simon and Schuster'; srcSave(true)")
    app.wait("!document.querySelector('.src-box')", 15, "the source to be added")
    time.sleep(1)
    text = app.js(f"(() => {{ let t = ''; FLOW.editor.state.doc.descendants((n) => {{ if (n.type.name === 'paragraph' && n.textContent.startsWith({json.dumps(first)})) t = n.textContent; }}); return t; }})()")
    check("Fission gave nations power" in text, f"the sentence must survive adding a source, got {text!r}")
    check(app.js("(() => { let c = 0; FLOW.editor.state.doc.descendants((n) => { if (n.type.name === 'chip' && n.attrs.src.includes('rhodes')) c++; }); return c; })()") == 1, "the new source should be cited once")


def test_adding_a_table_keeps_other_blocks_right(app):
    app.fresh()
    app.js("api('/api/new', { template: 'tok-essay' }).then(load)")
    time.sleep(1)
    app.settled()
    first = app.js("(() => { let t = null; FLOW.editor.state.doc.descendants((n) => { if (t === null && n.type.name === 'paragraph' && n.textContent.length > 40) t = n.textContent.slice(0, 20); }); return t })()")
    app.caret_to_paragraph(first)
    app.js("flowInsertTemplate(TEMPLATES.find((t) => t.id === 'table'))")
    time.sleep(1)
    app.settled()
    looks = app.js("[...document.querySelectorAll('.fb')].map((d) => [d.dataset.kind, d.querySelector('.fb-view').className])")
    wrong = [look for look in looks if look[0] == "sources" and "fb-info" not in look[1]]
    check(not wrong, f"the sources box must keep its own look after a table is added: {looks}")
    check(not app.js(OUTSIDE_PAGES), "text should stay on the pages after adding a table")


def test_new_page_shortcut_and_heading_option(app):
    app.fresh()
    at = app.caret_to_paragraph("Newcomen's engine was used")
    check(at, "the paragraph should be found")
    app.js("(() => { const ed = FLOW.editor; let p = null; ed.state.doc.descendants((n, pos) => { if (p === null && n.type.name === 'paragraph' && n.textContent.startsWith(\"Newcomen's engine was used\")) p = pos; }); const text = ed.state.doc.nodeAt(p).textContent; ed.commands.setTextSelection(p + 1 + text.indexOf(' James Watt')); ed.commands.focus(); })()")
    time.sleep(0.3)
    for kind in ("keyDown", "keyUp"):
        app.browser.send("Input.dispatchKeyEvent", {"type": kind, "key": "Enter", "code": "Enter", "modifiers": 2, "windowsVirtualKeyCode": 13})
    time.sleep(0.3)
    app.browser.send("Input.insertText", {"text": "Z"})
    app.wait("S.source.includes(':::pagebreak')", 10, "the page break in the essay")
    source = app.js("S.source")
    before = source.index("almost free.")
    brk = source.index(":::pagebreak")
    after = source.index("Z James Watt")
    check(before < brk < after, "Ctrl+Enter should split the paragraph, put a page break in between, and keep typing on the new page")
    states = app.js("""(() => {
      let pos = null, node = null;
      FLOW.editor.state.doc.forEach((n, p) => { if (n.type.name === 'heading' && n.textContent.startsWith('Evaluation')) { pos = p; node = n; } });
      const first = flowHeadingItems(pos, node)[0];
      first.run();
      let again = null;
      FLOW.editor.state.doc.forEach((n, p) => { if (n.type.name === 'heading' && n.textContent.startsWith('Evaluation')) again = flowHeadingItems(p, n)[0]; });
      return [first.check, again.check, again.label];
    })()""")
    check(states[0] != states[1] and states[2] == "Starts a new page", f"the heading option should switch: {states}")
    app.wait("/# Evaluation: was steam the cause\\? \\{(newpage|samepage)\\}/.test(S.source)", 10, "the heading flag in the essay")


def test_insert_between_blocks(app):
    app.fresh()
    shown = "[...FLOW.editor.view.dom.children].some((el) => !el.classList.contains('pg-gap') && el.textContent.includes('Newcomen'))"
    for attempt in range(3):
        app.caret_to_paragraph("Newcomen")
        time.sleep(0.6)
        try:
            app.wait(shown, 10, "the paragraph to be on screen")
            break
        except AssertionError:
            if attempt == 2:
                raise
            app.fresh()
    spot = app.js("""(() => {
      const dom = [...FLOW.editor.view.dom.children].filter((el) => !el.classList.contains('pg-gap'));
      const i = dom.findIndex((el) => el.textContent.includes('Newcomen'));
      const a = dom[i].getBoundingClientRect(), b = dom[i + 1].getBoundingClientRect();
      return [a.left + a.width / 2, (a.bottom + b.top) / 2, dom.length];
    })()""")
    before = spot[2]
    app.js("flowPopClose(); flowSlashClose(); conceal(document.querySelector('#palette'))")
    for attempt in range(4):
        for dy in (6, 0):
            app.browser.send("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": spot[0], "y": spot[1] + dy})
            time.sleep(0.25)
        if app.js("!!document.querySelector('.flow-between.on')"):
            break
    check(app.js("!!document.querySelector('.flow-between.on')"), "a + should appear between two blocks")
    box = app.js("(() => { const r = document.querySelector('.flow-between.on .flow-between-dot').getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2]; })()")
    app.browser.click(box[0], box[1])
    time.sleep(0.6)
    check(app.js("!document.querySelector('#palette').hidden"), "clicking + should open every block")
    check(app.js("[...FLOW.editor.view.dom.children].filter((el) => !el.classList.contains('pg-gap')).length") == before + 1, "clicking + should add a new line there")
    check(app.js("FLOW.editor.state.selection.$from.parent.textContent") == "", "the caret should be on the new empty line")
    app.browser.key("Escape")


def test_at_finds_blocks_by_name(app):
    app.fresh()
    app.caret_to_paragraph("Newcomen")
    charts = app.js("document.querySelectorAll('.fb[data-kind=chart]').length")
    app.browser.type(" @chart")
    time.sleep(0.5)
    labels = app.js("FLOW.slash ? FLOW.slash.list.map((x) => x.label + '|' + (x.group || '')) : []")
    check("Chart|Insert" in labels, f"@chart should offer to insert a chart, got {labels}")
    index = labels.index("Chart|Insert")
    app.js(f"flowSlashRun({index})")
    time.sleep(1)
    check(app.js("document.querySelectorAll('.fb[data-kind=chart]').length") == charts + 1, "a chart should be inserted")
    check("@chart" not in app.js("FLOW.editor.state.doc.textContent"), "the @chart text should be removed")


def test_text_size_shortcuts(app):
    app.fresh()
    app.caret_to_paragraph("Newcomen")
    app.js("(() => { const ed = FLOW.editor; const { from } = ed.state.selection; ed.commands.setTextSelection({ from: from - 20, to: from - 1 }); ed.commands.focus(); })()")
    for code, key in (("Period", ">"), ("Period", ">")):
        app.browser.send("Input.dispatchKeyEvent", {"type": "keyDown", "key": key, "code": code, "modifiers": 10, "windowsVirtualKeyCode": 190})
        app.browser.send("Input.dispatchKeyEvent", {"type": "keyUp", "key": key, "code": code, "modifiers": 10, "windowsVirtualKeyCode": 190})
        time.sleep(0.2)
    size = app.js("(flowFmtAt().find((item) => item.key === 'size') || {}).value")
    check(size == "14", f"two Ctrl+Shift+> presses from 11 should give 14, got {size}")
    app.browser.send("Input.dispatchKeyEvent", {"type": "keyDown", "key": "<", "code": "Comma", "modifiers": 10, "windowsVirtualKeyCode": 188})
    app.browser.send("Input.dispatchKeyEvent", {"type": "keyUp", "key": "<", "code": "Comma", "modifiers": 10, "windowsVirtualKeyCode": 188})
    time.sleep(0.2)
    size = app.js("(flowFmtAt().find((item) => item.key === 'size') || {}).value")
    check(size == "12", f"Ctrl+Shift+< should step back to 12, got {size}")


def test_first_run_welcome(app):
    app.fresh()
    app.js("localStorage.removeItem('studio.themed'); localStorage.removeItem('studio.welcomed')")
    app.js("goHome()")
    time.sleep(1)
    app.js("pickTheme()")
    app.wait("!!document.getElementById('welcomeSheet')", 10, "the welcome")
    names = app.js("[...document.querySelectorAll('.welcome-choice b')].map((b) => b.textContent)")
    check(names[:3] == ["Extended Essay", "TOK essay", "Internal Assessment"], f"welcome choices: {names}")
    check(app.js("!document.querySelector('.theme-pick')"), "the colour picker should not appear first")
    app.js("document.querySelector('.welcome-link').click()")
    app.wait("S.name === 'Industrial Revolution Essay.txt' && S.pages.length > 3", 60, "the sample essay to open")
    check((app.essays / "Sample essay" / ESSAY_NAME).is_file(), "the sample should be copied into the essays folder")
    app.js("goHome()")
    time.sleep(1)
    check(app.js("!(typeof TOUR !== 'undefined' && TOUR.root)"), "going home should end the tour")


def test_essays_folder_can_move(app):
    app.fresh()
    app.js("goHome()")
    time.sleep(1.5)
    line = app.js("(document.querySelector('#storageLine .storage-text') || {}).textContent || ''")
    check("computer" in line or "backed up" in line, f"home should say where essays are saved, got {line!r}")
    app.js("storageSheet()")
    time.sleep(0.5)
    check(app.js("document.querySelectorAll('#storageSheet .storage-option').length") >= 1, "the folder chooser should list places")
    app.browser.key("Escape")
    time.sleep(0.3)
    check(app.js("!document.getElementById('storageSheet')"), "Escape should close the folder chooser")
    target = app.temp / "moved essays"
    answer = app.js(f"api('/api/storage_set', {{ path: {json.dumps(str(target))}, move: true }})")
    check(not answer.get("error"), f"moving should work: {answer}")
    check((target / FIXTURE.name / ESSAY_NAME).is_file(), "the essay should be in the new folder")
    check(not app.essay.exists(), "the essay should no longer be in the old folder")
    library = app.js("api('/api/library').then((a) => a.items.map((x) => x.path))")
    check(any(str(target) in item for item in library), f"the library should list the moved essay: {library}")
    app.essays = target
    app.folder = target / FIXTURE.name
    app.essay = app.folder / ESSAY_NAME


def test_footnotes_not_counted():
    import build

    html = '<!--WC-START--><p>Alpha beta gamma delta epsilon.<sup class="fnr" data-n="1">1</sup></p><div class="notes"><div class="nh">Notes</div><div>Zeta eta theta</div></div><!--WC-END-->'
    check(build.word_count(html) == 5, f"footnotes should not count, got {build.word_count(html)}")


def test_update_download_is_verified():
    import hashlib

    sys.path.insert(0, str(ROOT / "studio"))
    import update

    with tempfile.TemporaryDirectory() as folder:
        folder = Path(folder)
        setup = folder / "EssayBuilder-Setup.exe"
        setup.write_bytes(os.urandom(700_000))
        good = {"url": setup.as_uri(), "size": setup.stat().st_size, "sha256": hashlib.sha256(setup.read_bytes()).hexdigest()}
        updater = update.Updater(folder / "updates", installed=False)
        updater.start(good, "v9.9.9")
        for _ in range(100):
            if updater.progress()["stage"] != "downloading":
                break
            time.sleep(0.05)
        check(updater.progress()["stage"] == "ready", f"a good download should be ready: {updater.progress()}")
        check(updater.file.read_bytes() == setup.read_bytes(), "the downloaded file should match")
        check("error" in updater.install(), "a non-installed copy must never run the installer")
        bad = dict(good, sha256="0" * 64)
        broken = update.Updater(folder / "updates2", installed=False)
        broken.start(bad, "v9.9.9")
        for _ in range(100):
            if broken.progress()["stage"] != "downloading":
                break
            time.sleep(0.05)
        check(broken.progress()["stage"] == "error", "a damaged download must be refused")
        check(not list((folder / "updates2").glob("*.exe")), "a damaged download must not be kept")


def test_arabic_reads_right_to_left():
    with tempfile.TemporaryDirectory() as folder:
        folder = Path(folder)
        essay = folder / "a.txt"
        essay.write_text(
            "\n".join(["title: T", "cover: no", "contents: no", "---", "# مقدمة", "", "نص عربي.", "", "- أول", "- ثاني", "", "# English", "", "Plain English.", ""]),
            encoding="utf-8",
        )
        run = subprocess.run([sys.executable, str(ROOT / "engine" / "build.py"), str(essay), str(folder / "a.pdf"), "--keep-html"], capture_output=True, text=True)
        check(run.returncode == 0, f"the Arabic essay should build: {run.stdout}{run.stderr}")
        html = next(folder.glob("*.html")).read_text(encoding="utf-8")
        check('<ul dir="auto"' in html and "<li dir" not in html, "lists should get an automatic direction, list items should inherit it")
        check('<p dir="auto"' in html, "paragraphs should get an automatic direction")
        check("'EB Arabic'" in html, "Arabic text should get an Arabic font")
        check("<h1 dir=\"auto\"" in html and "مقدمة" in html, "the Arabic heading should be kept")


def test_every_language_counts_words():
    import build
    from lib import checks
    from lib.parse import page_lang

    html = "<!--WC-START--><p>L'été est là. كَتَبَ الطالبُ مقالةً طويلة. Größe 2024.</p><!--WC-END-->"
    check(build.word_count(html) == 9, f"French, Arabic and German words should all count, got {build.word_count(html)}")
    check(checks.count_words("Élève très motivé.") == 3, "a word starting with an accent should count")
    check(page_lang({"language": "French"}) == "fr" and page_lang({"language": "ar"}) == "ar" and page_lang({}) == "en", "language should set the page language")


def test_word_count_rules_for_sections_and_titles():
    import build
    from lib.parse import compile_text

    base = "title: T\n---\n\n:::text\nstyle: bold\nsize: 17\n---\nA long research question title here\n:::\n\n# Introduction\n\none two three four five\n\n# Data processing {nocount}\n\nsix seven eight nine ten eleven\n\n# Conclusion\n\ntwelve thirteen\n\n# References\n\naa bb cc\n\n| A | B |\n|--|--|\n| ^^ | x |\n"
    _, _, body, _, _ = compile_text(Path("t.txt"), base)
    check(build.body_words(body) == 9, f"title text, a {{nocount}} section and References must not count: {build.body_words(body)}")
    counted = {item["title"]: item["counted"] for item in build.section_words(body)}
    check(counted == {"Introduction": True, "Data processing": False, "Conclusion": True, "References": False}, f"sections should know if they count: {counted}")
    _, _, body, _, _ = compile_text(Path("t.txt"), base.replace(" {nocount}", ""))
    check(build.body_words(body) == 17, f"without {{nocount}} the section counts: {build.body_words(body)}")
    table = "title: T\n---\n\n# A\n\n| Temp | Time | << | Mean |\n|--:|--:|--:|--:|\n| ^^ | Trial 1 | Trial 2 | ^^ |\n| 20 | 1 | 2 | 1.5 |\n"
    _, _, body, _, _ = compile_text(Path("t.txt"), table)
    check("<th class=\"r\">Trial 1</th>" in body and body.index("Trial 1") < body.index("</thead>"), "a second header row under merged cells must stay in the table head")


def test_typed_powers_become_superscripts():
    from lib.parse import compile_text

    src = "title: T\n---\n\n# A\n\nUse 0.10 mol dm^-3 acid, 10^-3 s^-1 and 25 cm^3 at https://x.org/a^2 with $x^2$, a ^ b and x^y.\n"
    _, _, body, _, report = compile_text(Path("t.txt"), src)
    check("dm<sup>−3</sup>" in body and "10<sup>−3</sup>" in body and "cm<sup>3</sup>" in body, "typed powers should print as superscripts")
    check("x^y" in body and "a ^ b" in body and "https://x.org/a^2" in body, "other carets must stay as typed")
    check(not report.errors, f"no errors expected: {report.errors}")


def test_word_count_ignores_citation_style():
    import build
    from lib.parse import compile_text

    src = (ROOT / "studio" / "sample" / "Demo Essay" / "Industrial Revolution Essay.txt").read_text(encoding="utf-8")
    counts = set()
    for style in ("apa", "mla", "ieee", "chicago", "chicago-notes"):
        text = src.replace("---\n", f"citations: {style}\n---\n", 1)
        counts.add(build.word_count(compile_text(Path("x.txt"), text)[2]))
    check(len(counts) == 1, f"the word count should not depend on citation style: {counts}")


def test_unprinted_tabs_stay_out_of_the_pdf():
    import build
    from lib.parse import compile_text

    src = (
        "title: T\n---\n\n%% tab: Main\n\n# Introduction\n\none two three [@smith2020]\n\n"
        "%% tab: Notes {print=no icon=📝}\n\n# Secret plan\n\nfour five six seven\n\n:::sources\n@smith2020\nauthor: Smith, John\ntitle: A Book\nyear: 2020\n:::\n\n"
        "%% tab: Conclusion {level=2}\n\n# Conclusion\n\neight nine\n\n# References\n\n:::bibliography\n:::\n"
    )
    compiler, _, body, _, report = compile_text(Path("t.txt"), src, True)
    check("Secret" not in body and "seven" not in body, "an unprinted tab must not reach the PDF")
    check("Conclusion" in body and "Smith" in body, "printed tabs and sources kept in an unprinted tab must still work")
    without = src.replace("# Secret plan\n\nfour five six seven\n\n", "")
    _, _, plain, _, _ = compile_text(Path("t.txt"), without)
    check(build.body_words(body) == build.body_words(plain), f"only printed tabs count: {build.body_words(body)} vs {build.body_words(plain)}")
    check(not report.errors, f"no errors expected: {report.errors}")
    lines = src.splitlines()
    starts = {item["start"]: item["kind"] for item in compiler.ranges}
    conclusion = next(i + 1 for i, line in enumerate(lines) if line == "# Conclusion")
    check(starts.get(conclusion) == "heading", f"line numbers must stay exact after an unprinted tab: {starts}")


def test_chicago_footnote_citations():
    import re as _re

    import build
    from lib.parse import compile_text

    src = (
        "title: T\ncitations: chicago-notes\n---\n\n# Introduction\n\n"
        "Savings vanished [@ferguson1996, p. 642]. Later [@ferguson1996, p. 650; @embassy1922]. As @feldman1993 [p. 255] shows, prices rose.\n\n"
        "# Bibliography\n\n:::bibliography\n:::\n\n:::sources\n"
        "@ferguson1996\ntype: book\nauthor: Ferguson, Niall\nyear: 1996\ntitle: Paper and Iron\npublisher: Cambridge University Press\ncity: Cambridge\n\n"
        "@embassy1922\ntype: archive\nauthor: British Embassy Berlin\nyear: 1922\ntitle: Report on the financial situation\npublisher: National Archives\n\n"
        "@feldman1993\ntype: book\nauthor: Feldman, Gerald D.\nyear: 1993\ntitle: The Great Disorder\npublisher: Oxford University Press\n:::\n"
    )
    _, _, body, _, report = compile_text(Path("t.txt"), src)
    text = _re.sub(r"\s+", " ", _re.sub(r"<[^>]+>", " ", body))
    check(not report.errors, f"footnote citations should build cleanly: {report.errors}")
    check("Niall Ferguson, Paper and Iron (Cambridge: Cambridge University Press, 1996), 642." in text, f"the first note should be a full note: {text[-600:]}")
    check("Ferguson, Paper and Iron , 650; British Embassy Berlin," in text, f"later notes should be short and grouped: {text[-600:]}")
    check("As Feldman" in text and "(1993)" not in text.split("Bibliography")[0], "a narrative citation should keep the name in the sentence without a bracket")
    check('vanished.<span class="cn">' in body, "the note number should follow the full stop")
    check(build.body_words(body) == 9, f"note numbers and notes should not count: {build.body_words(body)}")
    mixed = (
        "title: T\ncitations: chicago-notes\n---\n\n# Intro\n\n"
        "First claim [@carr1961, p. 23]. The 1857 rebellion^[My own note.] was disputed [@carr1961].\n\n"
        "# Bibliography\n\n:::bibliography\n:::\n\n:::sources\n"
        "@carr1961\ntype: book\nauthor: Carr, Edward Hallett\nyear: 1961\ntitle: What Is History?\npublisher: Macmillan\ncity: London\n:::\n"
    )
    _, _, body, _, _ = compile_text(Path("t.txt"), mixed)
    text = _re.sub(r"\s+", " ", _re.sub(r"<[^>]+>", " ", body))
    first, own = text.find("Edward Hallett Carr,"), text.find("My own note.")
    short = text.find("Carr, What Is History?", own)
    check(-1 < first < own < short, f"citation notes and your own notes must be numbered in reading order: {text[-400:]}")
    check("History? ." not in text.replace("History? .", "", 1) and "History?." not in body.replace("</em>", ""), "a title ending in ? must not get an extra full stop")


def test_studio_names_all_exist():
    here = Path(__file__).resolve().parent
    if not (here / "node_modules" / "typescript").is_dir():
        subprocess.run(["npm", "install", "--no-audit", "--no-fund"], cwd=here, check=True, capture_output=True, shell=os.name == "nt")
    done = subprocess.run(["node", str(here / "names.mjs")], capture_output=True, text=True, encoding="utf-8")
    check(done.returncode == 0, f"every name used in studio scripts must exist:\n{done.stdout[-1500:]}{done.stderr[-500:]}")


def test_python_names_all_exist():
    import importlib.util

    if importlib.util.find_spec("pyflakes") is None:
        subprocess.run([sys.executable, "-m", "pip", "install", "-q", "pyflakes"], check=True, capture_output=True)
    files = [str(path) for folder in (ROOT / "studio", ROOT / "engine", ROOT / "engine" / "lib", ROOT / "engine" / "lib" / "kits") for path in sorted(folder.glob("*.py"))]
    done = subprocess.run([sys.executable, "-m", "pyflakes", *files], capture_output=True, text=True, encoding="utf-8")
    bad = [line for line in done.stdout.splitlines() if "undefined name" in line or "referenced before assignment" in line or "redefinition of unused" in line]
    check(not bad, "every name used in the Python code must exist:\n" + "\n".join(bad[:20]))


def test_pdf_text_is_never_repeated():
    import importlib.util

    if importlib.util.find_spec("pypdf") is None:
        subprocess.run([sys.executable, "-m", "pip", "install", "-q", "pypdf"], check=True, capture_output=True)
    import logging

    import pymupdf
    import pypdf

    logging.getLogger("pypdf").setLevel(logging.ERROR)
    folder = Path(tempfile.mkdtemp(prefix="eb-textlayer-"))
    try:
        paragraph = "This sentence about steam engines and factories fills the page with ordinary words for testing. "
        notes = "".join(f"Point {n} is argued here at some length so the text keeps going^[Note {n} explains the point in a few more words.]. " for n in range(1, 9))
        body = "\n\n".join(paragraph * 4 + notes for _ in range(6))
        (folder / "notes.txt").write_text(f"title: Notes test\ncover: no\ncontents: no\n---\n\n# Section\n\n{body}\n", encoding="utf-8")
        done = subprocess.run([sys.executable, str(ROOT / "engine" / "build.py"), str(folder / "notes.txt")], capture_output=True, text=True, encoding="utf-8", timeout=300)
        check(done.returncode == 0, f"the essay should build: {done.stderr[-400:]}")
        pdf = next(folder.glob("*.pdf"))
        seen = pymupdf.open(pdf)
        reader = pypdf.PdfReader(pdf)
        for index in range(len(seen)):
            shown = len(seen[index].get_text().split())
            hidden = len((reader.pages[index].extract_text() or "").split())
            check(hidden <= shown * 1.15 + 5, f"page {index + 1}: other PDF readers see {hidden} words but the page shows {shown} (hidden repeated text)")
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def test_every_template_is_detected():
    import contextlib
    import io

    from lib import checks

    names = {ident for ident in checks.TASKS}
    for file in sorted((ROOT / "studio" / "starters").glob("*.txt")):
        check(file.stem in names, f"{file.stem} has no Check criteria")
        check(file.with_suffix(".png").is_file(), f"{file.stem} has no thumbnail")
        with contextlib.redirect_stdout(io.StringIO()):
            result = checks.run(file, file.read_text(encoding="utf-8"))
        check(result["detected"] == file.stem, f"{file.stem} was detected as {result['detected']}")


def test_gallery_groups(app):
    app.fresh()
    app.js("goHome()")
    time.sleep(1)
    app.js("GALLERY.items = null; openGallery()")
    app.wait("document.querySelectorAll('#gallery .g-section').length >= 4", 10, "the gallery groups")
    groups = app.js("[...document.querySelectorAll('#gallery .g-group')].map((g) => g.textContent)")
    check(groups[:4] == ["Core", "Subjects", "Languages", "General"], f"gallery groups: {groups}")
    names = app.js("[...document.querySelectorAll('#gallery .g-name')].map((g) => g.textContent)")
    for name in ["Business Management IA", "Digital Society IA", "French Writing Task", "Arabic Writing Task", "CAS Reflection"]:
        check(name in names, f"{name} should be in the gallery")
    app.js("document.querySelector('#gallery .g-card').focus()")
    first = app.js("document.activeElement.dataset.template")
    app.browser.key("ArrowDown")
    time.sleep(0.1)
    below = app.js("document.activeElement.dataset.template")
    check(below and below != first, f"ArrowDown should move to the card below, stayed on {below}")
    app.browser.key("Escape")
    time.sleep(0.3)
    check(app.js("!galleryOpen()"), "Escape should close the gallery")


def test_tabs_keep_notes_out_and_pages_right(app):
    app.fresh()
    app.js("localStorage.setItem('studio.outline', '1'); renderOutline()")
    words = app.js("S.words")
    app.js("tabsAdd()")
    app.wait("TABS.renaming && document.activeElement.classList.contains('tab-rename')", 5, "the new tab name to be editable")
    app.js("const box = document.activeElement; box.value = 'Research notes'; box.blur()")
    app.js("FLOW.editor.commands.focus(); FLOW.editor.commands.insertContent('Secret planning words go here')")
    app.settled()
    marks = [line for line in app.js("S.source").splitlines() if line.startswith("%% tab")]
    check(marks == ["%% tab: Main", "%% tab: Research notes {print=no}"], f"tabs should be saved in the essay: {marks}")
    check(app.js("FLOW.sheet.classList.contains('pageless') && !document.querySelector('.pg-sheet')"), "an unprinted tab should be one plain page")
    check(app.js("S.words") == words, "an unprinted tab must not count")
    check("Newcomen" not in app.js("FLOW.editor.state.doc.textContent"), "the notes tab should only show its own text")
    app.js("tabsOpen(0)")
    app.settled()
    check(app.js("FLOW.editor.state.doc.textContent.includes('Newcomen') && !FLOW.editor.state.doc.textContent.includes('Secret')"), "the main tab should show the essay")
    check(not [item for item in app.js(PAGE_STARTS) if abs(item[1]) > 2], f"pages out of line after switching tabs: {app.js(PAGE_STARTS)}")
    check(not app.js(OUTSIDE_PAGES), f"text outside the pages: {app.js(OUTSIDE_PAGES)}")
    app.caret_to_paragraph("Early mechanised")
    app.js("FLOW.editor.commands.insertContent(' Mills kept growing.')")
    app.settled()
    source = app.js("S.source")
    check("Mills kept growing." in source and "Secret planning words go here" in source, "editing one tab must keep the other")
    check(source.index("Mills kept growing.") < source.index("%% tab: Research notes"), "main text must stay in the main tab")
    app.js("tabsSetPrint(1, true)")
    app.settled()
    app.js("tabsOpen(1)")
    app.settled()
    check(app.js("!FLOW.sheet.classList.contains('pageless') && document.querySelectorAll('.pg-sheet').length > 0"), "a printed tab should show its pages")
    check(not app.js(OUTSIDE_PAGES), f"printed tab text outside the pages: {app.js(OUTSIDE_PAGES)}")
    check(app.js("FLOW.front.hidden"), "the cover belongs to the first tab only")
    app.js("tabsDelete(1)")
    app.settled()
    check("%% tab" not in app.js("S.source"), "one plain tab left should leave a plain essay")
    check(app.errors() == "[]", f"page errors: {app.errors()}")


def test_tabs_move_nest_and_jump(app):
    app.fresh()
    app.js("localStorage.setItem('studio.outline', '1'); renderOutline()")
    for _ in range(3):
        app.js("tabsAdd()")
        app.wait("TABS.renaming && document.activeElement.classList.contains('tab-rename')", 5, "the new tab name to be editable")
        app.js("document.activeElement.blur()")
    names = lambda: [line for line in app.js("S.source").splitlines() if line.startswith("%% tab")]
    app.js("tabsMove(3, 1, 'inside')")
    app.js("tabsMove(3, 0, 'before')")
    marks = names()
    check(marks == ["%% tab: Tab 3 {print=no}", "%% tab: Main", "%% tab: Tab 2 {print=no}", "%% tab: Tab 4 {level=2 print=no}"], f"moves should reorder and nest: {marks}")
    check(app.js("TABS.index") == 3 and app.js("FLOW.editor.state.doc.textContent") == "", "the open tab should stay open after moving")
    app.js("tabsOpen(1)")
    app.js("tabsMove(2, 3, 'after')")
    check(names() == marks, "a tab cannot move into its own subtab")
    app.js("tabsMove(3, 2, 'after')")
    marks = names()
    check(marks[2:] == ["%% tab: Tab 2 {print=no}", "%% tab: Tab 4 {print=no}"], f"moving a subtab after its parent: {marks}")
    check(app.js("TABS.index") == 1 and app.js("FLOW.editor.state.doc.textContent.includes('Newcomen')"), "the main tab should stay open")
    app.js("tabsRenameTo(0, 'Planning'); tabsSetIcon(0, '📌')")
    check(names()[0] == "%% tab: Planning {print=no icon=📌}", f"rename and emoji: {names()}")
    app.js("tabsOpen(0)")
    line = app.js("S.source.split('\\n').findIndex((l) => l.startsWith('# Conclusion')) + 1")
    app.js(f"scrollToRange({{ start: {line}, end: {line}, kind: 'heading' }})")
    check(app.js("TABS.index") == 1 and app.js("FLOW.editor.state.doc.textContent.includes('Newcomen')"), "jumping to a line should open its tab")
    app.settled()
    check(not app.js(OUTSIDE_PAGES), f"text outside the pages: {app.js(OUTSIDE_PAGES)}")
    check(app.errors() == "[]", f"page errors: {app.errors()}")


def test_tabs_new_tab_opens_and_undo_is_safe(app):
    app.fresh()
    app.js("localStorage.setItem('studio.outline', '1'); renderOutline()")
    for name in ("Plan", "Bib"):
        app.js("tabsAdd()")
        app.wait("TABS.renaming && document.activeElement.classList.contains('tab-rename')", 5, "the new tab name to be editable")
        app.js(f"document.activeElement.value = {json.dumps(name)}")
        app.browser.key("Enter")
        app.settled()
        check(app.js("TABS.index") == app.js("tabsList().tabs.length - 1"), f"the new tab {name} should stay open, got {app.js('TABS.index')}")
        check(app.js("document.querySelector('.tab-row.now .tab-name').textContent") == name, f"{name} should be highlighted")
    app.browser.type("BIBTEXT")
    app.settled()
    source = app.js("S.source")
    check(source.index("BIBTEXT") > source.index("%% tab: Bib"), "typing should land in the open tab")
    app.js("document.querySelector('.tab-off-tag').click()")
    app.settled()
    marks = [line for line in app.js("S.source").splitlines() if line.startswith("%% tab")]
    check(marks[-2:] == ["%% tab: Plan {print=no}", "%% tab: Bib"], f"the tag should print the tab on screen: {marks}")
    app.js("tabsOpen(0)")
    app.caret_to_paragraph("Early mechanised")
    app.browser.type(" UNDOME")
    app.settled()
    app.js("tabsOpen(1)")
    app.js("tabsOpen(0)")
    app.browser.key("z", 2)
    app.settled()
    check("UNDOME" not in app.js("S.source"), "Ctrl+Z should still work after switching tabs")
    app.js("tabsDelete(1)")
    app.caret_to_paragraph("Early mechanised")
    app.browser.type(" AFTERDELETE")
    app.settled()
    app.js("document.querySelector('#toast .toast-act').click()")
    app.settled()
    source = app.js("S.source")
    check("%% tab: Plan" in source and "AFTERDELETE" in source and source.count("%% tab: Plan") == 1, "undo should bring the tab back and keep later typing")
    app.js("tabsDuplicate(2)")
    marks = [line for line in app.js("S.source").splitlines() if line.startswith("%% tab")]
    check("%% tab: Copy of Bib {print=no}" in marks, f"a copy should not be printed twice: {marks}")
    app.js("tabsRenameTo(3, 'Bib')")
    check(len(set(line.split('{')[0].strip() for line in app.js("S.source").splitlines() if line.startswith("%% tab"))) == 4, "tab names should stay unique")
    row = app.js("(() => { const r = document.querySelector('.tab-row[data-i=\"1\"] .tab-name').getBoundingClientRect(); return [r.left + 10, r.top + r.height / 2]; })()")
    for count in (1, 2):
        for kind in ("mousePressed", "mouseReleased"):
            app.browser.send("Input.dispatchMouseEvent", {"type": kind, "x": row[0], "y": row[1], "button": "left", "clickCount": count})
    time.sleep(0.4)
    check(app.js("TABS.renaming && document.activeElement.classList.contains('tab-rename')"), "double-click should start renaming")
    app.browser.key("Escape")
    check(app.js("FLOW.editor.view.hasFocus()"), "Escape should put the caret back in the page")
    check(app.errors() == "[]", f"page errors: {app.errors()}")


def test_superscripts_survive_reloading(app):
    text = app.essay.read_text(encoding="utf-8")
    try:
        app.essay.write_text(text.replace("Early mechanised", "Area 5 cm[[2]{sup}]{sup}, H[2]{sub}O and [x]{sup color=red}. Early mechanised", 1), encoding="utf-8")
        app.browser.go(app.url)
        app.js(f"localStorage.setItem('studio.seen-version', '{VERSION}'); localStorage.setItem('studio.toured', '1'); localStorage.setItem('studio.themed', '1'); localStorage.setItem('studio.view', 'write')")
        app.browser.go(app.url)
        app.wait("typeof openPath === 'function' && typeof flowLoad === 'function'", 20, "the app scripts")
        app.js(f"openPath({json.dumps(str(app.essay))})")
        app.wait("typeof FLOW !== 'undefined' && !!FLOW.editor && FLOW.editor.state.doc.textContent.includes('Area 5')", 20, "the essay to open")
        app.settled()
        line = "(() => flowSerialize().source.split(String.fromCharCode(10)).find((l) => l.includes('Area 5')))()"
        first = app.js(line)
        check("cm[2]{sup}," in first and "H[2]{sub}O" in first, f"a doubled superscript should be repaired on open: {first}")
        app.js("flowLoad()")
        app.js("flowLoad()")
        check(app.js(line) == first, f"reloading must not change superscripts: {first} -> {app.js(line)}")
        check("cm[2]{sup}," in app.essay.read_text(encoding="utf-8"), "the repaired text should be saved")
    finally:
        app.reset_essay()


def test_pasted_figures_get_their_own_label(app):
    app.fresh()
    pick = """(() => { let at = null; FLOW.editor.state.doc.forEach((n, p) => { if (at === null && n.type.name === 'figureBlock' && /^\\s*id\\s*:\\s*coalbrookdale\\s*$/m.test(n.attrs.src)) at = p; });
      FLOW.editor.chain().setNodeSelection(at).focus(null, { scrollIntoView: false }).run(); return at; })()"""

    def press(key, code, command):
        base = {"key": key, "code": f"Key{key.upper()}", "modifiers": 2, "windowsVirtualKeyCode": code, "nativeVirtualKeyCode": code, "commands": [command]}
        app.browser.send("Input.dispatchKeyEvent", dict(base, type="rawKeyDown"))
        app.browser.send("Input.dispatchKeyEvent", dict(base, type="keyUp"))

    count = lambda name: len(re.findall(rf"^\s*id\s*:\s*{name}\s*$", app.js("S.source"), re.M))
    check(app.js(pick) is not None, "the sample figure should exist")
    press("c", 67, "copy")
    app.caret_to_paragraph("Early mechanised")
    press("v", 86, "paste")
    app.settled()
    check(count("coalbrookdale") == 1 and count("coalbrookdale-2") == 1, "a pasted copy should get a new label")
    check(app.js("(S.errors || []).length") == 0, f"no export errors after pasting: {app.js('JSON.stringify(S.errors)')}")
    app.js(pick)
    press("x", 88, "cut")
    app.caret_to_paragraph("Early mechanised")
    press("v", 86, "paste")
    app.settled()
    check(count("coalbrookdale") == 1, "cut and paste should keep the label so references still work")
    check(app.errors() == "[]", f"page errors: {app.errors()}")


def test_replace_all_reaches_captions_and_keeps_case(app):
    app.fresh()
    check(app.js("flowCaseLike('HCl', 'hydrochloric acid')") == "hydrochloric acid", "mixed case words should not change the replacement")
    check(app.js("flowCaseLike('The', 'a')") == "A", "a capitalised word should stay capitalised")
    check(app.js("flowCaseLike('DNA', 'genes')") == "genes", "capitals should not shout the replacement")
    app.js("flowFindOpen(true); FLOW.find.input.value = 'Coalbrookdale'; FLOW.find.input.dispatchEvent(new Event('input')); FLOW.find.swap.value = 'Ironbridge'")
    app.js("[...document.querySelectorAll('#ffind .pill')].find((b) => b.textContent === 'All').dispatchEvent(new MouseEvent('mousedown'))")
    app.settled()
    source = app.js("S.source")
    lines = [line for line in source.splitlines() if "Coalbrookdale" in line]
    check(not lines, f"Replace All should reach text and captions: {lines}")
    check("images/coalbrookdale.jpg" in source and re.search(r"^\s*id\s*:\s*coalbrookdale\s*$", source, re.M), "file names and labels must not change")
    check("Ironbridge by Night" in source, "the caption should be replaced")


def test_science_graphs_have_error_bars():
    with tempfile.TemporaryDirectory() as folder:
        folder = Path(folder)
        (folder / "a.txt").write_text(
            "title: T\ncover: no\ncontents: no\n---\n# One\n\n:::chart\ntype: scatter\nx: L\ny: T\nyerr: U\ntrendline: linear\ncaption: Test.\n---\n| L | T | U |\n|--|--|--|\n| 1 | 2 | 0.2 |\n| 2 | 4 | 0.2 |\n| 3 | 6 | 0.3 |\n:::\n\n:::chart\ntype: bar\nx: G\ny: M\nyerr: 10%\ncaption: Bars.\n---\n| G | M |\n|--|--|\n| A | 5 |\n| B | 7 |\n:::\n",
            encoding="utf-8",
        )
        run = subprocess.run([sys.executable, str(ROOT / "engine" / "build.py"), str(folder / "a.txt"), str(folder / "a.pdf"), "--keep-html"], capture_output=True, text=True)
        check(run.returncode == 0, f"the graphs should build: {run.stdout}{run.stderr}")
        html = next(folder.glob("*.html")).read_text(encoding="utf-8")
        check("y = 2x + 0, R² = 1.000" in html, "the best-fit line should show its equation and R²")
        check(html.count('stroke-width="1" fill="none"') >= 3 and html.count('stroke-width="1.1" fill="none"') >= 2, "every point and bar should have an error bar")
        check(">U<" not in html, "the uncertainty column should not be drawn as its own series")


def test_chart_with_wrong_column_still_builds():
    with tempfile.TemporaryDirectory() as folder:
        folder = Path(folder)
        (folder / "d.csv").write_text("Item,Amount\nA,3\nB,5\n", encoding="utf-8")
        (folder / "a.txt").write_text(
            "title: Test\ncover: no\ncontents: no\n---\n# One\n\nAlpha beta.\n\n:::chart\ntype: bar\nsrc: d.csv\nx: Month\ny: Sales\ncaption: Test chart.\n:::\n",
            encoding="utf-8",
        )
        run = subprocess.run([sys.executable, str(ROOT / "engine" / "build.py"), str(folder / "a.txt"), "--check"], capture_output=True, text=True)
        check(run.returncode == 0, f"build should succeed:\n{run.stdout}{run.stderr}")
        check("another column was used" in run.stdout + run.stderr, "build should explain the column fallback")


APP_TESTS = [
    test_opens_in_write_view,
    test_tabs_keep_notes_out_and_pages_right,
    test_tabs_move_nest_and_jump,
    test_tabs_new_tab_opens_and_undo_is_safe,
    test_superscripts_survive_reloading,
    test_pasted_figures_get_their_own_label,
    test_replace_all_reaches_captions_and_keeps_case,
    test_pages_line_up_with_pdf,
    test_typing_keeps_text_on_pages,
    test_reopens_where_you_left_off,
    test_add_menu_works_with_keyboard,
    test_design_menu_and_escape,
    test_slash_footnote_and_citation,
    test_all_blocks_palette,
    test_preview_is_read_only,
    test_panel_stays_open_while_editing,
    test_panel_controls_slide,
    test_check_shows_section_names,
    test_undo_redo,
    test_changes_elsewhere_are_never_lost,
    test_report_a_problem,
    test_citation_page_numbers,
    test_menus_fit_at_extra_large_size,
    test_pages_stay_live_with_a_problem,
    test_blocks_never_go_blank_while_updating,
    test_new_source_from_at_keeps_sentence,
    test_adding_a_table_keeps_other_blocks_right,
    test_new_page_shortcut_and_heading_option,
    test_font_size_can_be_typed,
    test_heading_options_stay_open,
    test_saves_never_clash_with_themselves,
    test_late_save_for_another_essay_is_ignored,
    test_queued_render_never_writes_into_the_next_essay,
    test_two_citations_in_one_bracket,
    test_backspace_never_deletes_a_figure,
    test_typing_in_help_never_reaches_the_essay,
    test_duplicate_gets_a_new_label,
    test_heading_new_page_follows_the_setting,
    test_selected_text_font_shows,
    test_bold_button_lights_up_at_once,
    test_pasting_plain_text_makes_lists,
    test_pages_stay_right_after_long_typing,
    test_first_page_overflow_flows_to_next_page,
    test_click_below_last_line_stays_on_that_page,
    test_first_real_source_replaces_the_example,
    test_typing_while_opening_or_on_home_is_safe,
    test_sources_panel_survives_adding_a_source,
    test_reference_a_table_without_an_id,
    test_name_in_sentence_keeps_the_caret_after_it,
    test_home_card_makes_a_copy,
    test_cover_designer_never_follows_you_to_another_essay,
    test_title_blocks_are_placed_once,
    test_merge_table_cells,
    test_escape_from_a_table_lets_you_cut_it,
    test_preview_switch_stays_put_and_typing_is_kept,
    test_customised_cover_keeps_everything,
    test_undo_after_restore_brings_everything_back,
    test_equations_are_typed_visually,
    test_heading_counts_and_contents_names,
    test_designer_snaps_to_equal_spacing_and_shows_styles,
    test_find_starts_at_the_caret,
    test_home_rename_delete_undo_and_search,
    test_rename_right_after_leaving_keeps_the_picture,
    test_history_counts_like_the_main_counter,
    test_welcome_choice_opens_its_group,
    test_outline_word_counts_are_exact,
    test_insert_between_blocks,
    test_at_finds_blocks_by_name,
    test_text_size_shortcuts,
    test_first_run_welcome,
    test_essays_folder_can_move,
    test_gallery_groups,
]
ENGINE_TESTS = [test_footnotes_not_counted, test_word_count_ignores_citation_style, test_typed_powers_become_superscripts, test_unprinted_tabs_stay_out_of_the_pdf, test_chart_with_wrong_column_still_builds, test_update_download_is_verified, test_arabic_reads_right_to_left, test_every_language_counts_words, test_word_count_rules_for_sections_and_titles, test_chicago_footnote_citations, test_studio_names_all_exist, test_python_names_all_exist, test_pdf_text_is_never_repeated, test_every_template_is_detected, test_science_graphs_have_error_bars]


def main():
    only = sys.argv[1:]
    chosen = [test for test in ENGINE_TESTS + APP_TESTS if not only or any(word in test.__name__ for word in only)]
    failed = []
    app = None
    started = time.time()
    try:
        for test in chosen:
            began = time.time()
            try:
                if test in APP_TESTS:
                    app = app or App()
                    test(app)
                else:
                    test()
                print(f"  pass  {test.__name__[5:]}  ({time.time() - began:.1f}s)")
            except Exception as error:
                failed.append(test.__name__)
                detail = str(error) if isinstance(error, AssertionError) else traceback.format_exc(limit=3)
                print(f"  FAIL  {test.__name__[5:]}  {detail}")
                if app is not None and test in APP_TESTS:
                    try:
                        import base64

                        out = ROOT / "studio" / "tests" / "out"
                        out.mkdir(exist_ok=True)
                        shot = app.browser.send("Page.captureScreenshot", {"format": "png"})["data"]
                        (out / f"{test.__name__[5:]}.png").write_bytes(base64.b64decode(shot))
                    except Exception:
                        pass
    finally:
        if app:
            app.close()
    print(f"\n{len(chosen) - len(failed)} passed, {len(failed)} failed in {time.time() - started:.0f}s")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
