// A small driver for a headless Chromium over the DevTools protocol.
//
// It needs nothing but Node 22 or newer (for the built-in WebSocket) and a Chromium or
// Chrome binary: no playwright, no puppeteer. Clicks and keys go through the browser's
// input pipeline (Input.dispatch*), so an element that is covered or off-screen is not
// hit, as for a real user.
import { spawn, spawnSync } from 'node:child_process'
import { mkdtempSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'

const NAMES = ['chromium', 'chromium-browser', 'google-chrome', 'google-chrome-stable', 'chrome']

/** The browser binary: $OMR_UI_BROWSER, else the first known name on PATH, else null. */
export function findBrowser() {
  if (process.env.OMR_UI_BROWSER) return process.env.OMR_UI_BROWSER
  for (const name of NAMES) {
    const r = spawnSync('sh', ['-c', 'command -v "$1"', 'sh', name], { encoding: 'utf8' })
    if (r.status === 0 && r.stdout.trim()) return r.stdout.trim()
  }
  return null
}

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms))

export class Browser {
  /** Start the browser with a profile of its own and open one page. */
  static async launch(binary, { width = 1100, height = 900 } = {}) {
    const b = new Browser()
    b.profile = mkdtempSync(join(tmpdir(), 'omr-ui-'))
    b.proc = spawn(binary, [
      '--headless=new', '--remote-debugging-port=0', `--user-data-dir=${b.profile}`,
      '--no-first-run', '--no-default-browser-check', '--disable-gpu', '--disable-extensions',
      '--disable-background-networking', '--disable-sync', '--disable-component-update',
      '--hide-scrollbars', `--window-size=${width},${height}`, 'about:blank',
    ], { stdio: ['ignore', 'ignore', 'pipe'] })
    const url = await new Promise((resolve, reject) => {
      let err = ''
      const timer = setTimeout(() => reject(new Error('the browser did not start: ' + err.slice(-400))), 30000)
      b.proc.stderr.on('data', (chunk) => {
        err += chunk
        const m = err.match(/DevTools listening on (ws:\/\/\S+)/)
        if (m) { clearTimeout(timer); resolve(m[1]) }
      })
      b.proc.on('exit', (code) => { clearTimeout(timer); reject(new Error(`the browser exited (${code}): ${err.slice(-400)}`)) })
    })
    b.ws = new WebSocket(url)
    await new Promise((resolve, reject) => { b.ws.onopen = resolve; b.ws.onerror = () => reject(new Error('no DevTools connection')) })
    b.next = 1
    b.waiting = new Map()
    b.listeners = []
    b.errors = []           // uncaught exceptions and console.error of the page
    b.requests = []         // {url, status} of every finished request
    b.dialogs = []          // the text of every confirm() or alert() (all are accepted)
    b.ws.onmessage = (ev) => b._message(JSON.parse(ev.data))
    b.version = (await b.send('Browser.getVersion', {}, null)).product
    const { targetId } = await b.send('Target.createTarget', { url: 'about:blank' }, null)
    b.session = (await b.send('Target.attachToTarget', { targetId, flatten: true }, null)).sessionId
    for (const domain of ['Page', 'Runtime', 'Network', 'Log', 'DOM']) await b.send(domain + '.enable')
    await b.viewport(width, height)
    return b
  }

  send(method, params = {}, session = this.session) {
    const id = this.next++
    const msg = { id, method, params }
    if (session) msg.sessionId = session
    return new Promise((resolve, reject) => {
      this.waiting.set(id, { resolve, reject, method })
      this.ws.send(JSON.stringify(msg))
    })
  }

  _message(msg) {
    if (msg.id) {
      const w = this.waiting.get(msg.id)
      this.waiting.delete(msg.id)
      if (!w) return
      return msg.error ? w.reject(new Error(`${w.method}: ${msg.error.message}`)) : w.resolve(msg.result)
    }
    const p = msg.params
    if (msg.method === 'Runtime.exceptionThrown') {
      const d = p.exceptionDetails
      this.errors.push(`${d.exception?.description || d.text} (line ${d.lineNumber + 1})`)
    } else if (msg.method === 'Runtime.consoleAPICalled' && p.type === 'error') {
      this.errors.push('console.error: ' + p.args.map((a) => a.value ?? a.description).join(' '))
    } else if (msg.method === 'Log.entryAdded' && p.entry.level === 'error') {
      this.errors.push(`log: ${p.entry.text} ${p.entry.url || ''}`)
    } else if (msg.method === 'Network.responseReceived') {
      this.requests.push({ url: p.response.url, status: p.response.status, type: p.type })
    } else if (msg.method === 'Page.javascriptDialogOpening') {
      this.dialogs.push(p.message)
      this.send('Page.handleJavaScriptDialog', { accept: true }).catch(() => {})
    }
    for (const l of this.listeners) l(msg)
  }

  async viewport(width, height, { mobile = false, scale = 1 } = {}) {
    await this.send('Emulation.setDeviceMetricsOverride', { width, height, deviceScaleFactor: scale, mobile })
    await this.send('Emulation.setTouchEmulationEnabled', { enabled: mobile })
  }

  /** 'light' or 'dark' for prefers-color-scheme. */
  scheme(value) {
    return this.send('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-color-scheme', value }] })
  }

  /** Load a URL. A change of the #fragment alone loads nothing and returns at once. */
  async goto(url) {
    let l
    const loaded = new Promise((resolve) => {
      l = (msg) => { if (msg.method === 'Page.loadEventFired') resolve() }
      this.listeners.push(l)
    })
    try {
      const r = await this.send('Page.navigate', { url })
      if (r.errorText) throw new Error(`${url}: ${r.errorText}`)
      if (r.loaderId) await Promise.race([loaded, sleep(30000)])
    } finally {
      this.listeners.splice(this.listeners.indexOf(l), 1)
    }
  }

  async reload() {
    let l
    const loaded = new Promise((resolve) => {
      l = (msg) => { if (msg.method === 'Page.loadEventFired') resolve() }
      this.listeners.push(l)
    })
    await this.send('Page.reload')
    await Promise.race([loaded, sleep(30000)])
    this.listeners.splice(this.listeners.indexOf(l), 1)
  }

  /** Run an expression (it may be async) in the page and return its value. */
  async eval(expression) {
    const r = await this.send('Runtime.evaluate', { expression: `(async () => (${expression}))()`, awaitPromise: true, returnByValue: true, userGesture: true })
    if (r.exceptionDetails) throw new Error('in the page: ' + (r.exceptionDetails.exception?.description || r.exceptionDetails.text))
    return r.result.value
  }

  /** Wait until the expression is truthy in the page; returns its value. */
  async until(expression, what = expression, seconds = 15) {
    const end = Date.now() + seconds * 1000
    for (;;) {
      const v = await this.eval(expression).catch(() => null)
      if (v) return v
      if (Date.now() > end) throw new Error(`timed out after ${seconds}s waiting for: ${what}`)
      await sleep(100)
    }
  }

  /** The centre of the element in the viewport, after scrolling it into view. Fails if
   *  the element is missing, has no size, or something else lies on top of that point. */
  async point(selector) {
    const r = await this.eval(`(() => {
      const el = document.querySelector(${JSON.stringify(selector)})
      if (!el) return { error: 'no element' }
      el.scrollIntoView({ block: 'center', inline: 'center' })
      const b = el.getBoundingClientRect()
      if (!b.width || !b.height) return { error: 'the element has no size' }
      const x = b.left + b.width / 2, y = b.top + b.height / 2
      const top = document.elementFromPoint(x, y)
      if (!top || !(el === top || el.contains(top) || top.contains(el))) return { error: 'covered by ' + (top ? top.tagName + '.' + top.className : 'nothing') }
      return { x, y }
    })()`)
    if (r.error) throw new Error(`${selector}: ${r.error}`)
    return r
  }

  async click(selector) {
    const { x, y } = await this.point(selector)
    const ev = { x, y, button: 'left', clickCount: 1 }
    await this.send('Input.dispatchMouseEvent', { type: 'mouseMoved', x, y })
    await this.send('Input.dispatchMouseEvent', { type: 'mousePressed', ...ev })
    await this.send('Input.dispatchMouseEvent', { type: 'mouseReleased', ...ev })
  }

  /** Type text into the focused element. */
  type(text) {
    return this.send('Input.insertText', { text })
  }

  /** Press a key such as 'Tab', 'Enter', ' ', 'Escape', 'ArrowDown'; shift for Shift+Tab. */
  async key(key, { shift = false } = {}) {
    const codes = { Tab: 9, Enter: 13, ' ': 32, Escape: 27, ArrowDown: 40, ArrowUp: 38 }
    const base = { key, code: key === ' ' ? 'Space' : key, windowsVirtualKeyCode: codes[key], modifiers: shift ? 8 : 0 }
    const text = key === 'Enter' ? '\r' : key === ' ' ? ' ' : undefined
    await this.send('Input.dispatchKeyEvent', { type: text ? 'keyDown' : 'rawKeyDown', ...base, text })
    await this.send('Input.dispatchKeyEvent', { type: 'keyUp', ...base })
  }

  /** Put files into an <input type=file>, as the file chooser would. */
  async files(selector, paths) {
    const { root } = await this.send('DOM.getDocument', { depth: 0 })
    const { nodeId } = await this.send('DOM.querySelector', { nodeId: root.nodeId, selector })
    if (!nodeId) throw new Error(`${selector}: no element`)
    await this.send('DOM.setFileInputFiles', { nodeId, files: paths })
  }

  /** Drag files from outside the browser onto an element and drop them there. */
  async drop(selector, paths) {
    const { x, y } = await this.point(selector)
    const data = { items: [], files: paths, dragOperationsMask: 1 }
    for (const type of ['dragEnter', 'dragOver', 'drop']) await this.send('Input.dispatchDragEvent', { type, x, y, data })
  }

  /** A PNG of the viewport, or of the whole page with full = true. */
  async screenshot(path, { full = false } = {}) {
    const r = await this.send('Page.captureScreenshot', { format: 'png', captureBeyondViewport: full })
    writeFileSync(path, Buffer.from(r.data, 'base64'))
  }

  async close() {
    try { await this.send('Browser.close', {}, null) } catch { /* already gone */ }
    await Promise.race([new Promise((resolve) => this.proc.on('exit', resolve)), sleep(3000)])
    this.proc.kill()
    rmSync(this.profile, { recursive: true, force: true, maxRetries: 3 })
  }
}
