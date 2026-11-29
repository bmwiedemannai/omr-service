#!/usr/bin/env node
// Walk through the web UI in a real browser and check what a user would see.
//
//   node tests/ui/walk.mjs [--url http://127.0.0.1:8771] [--token TOKEN] [--photo FILE]
//                          [--job ID [--write]] [--shots DIR]
//
// It needs three things and says SKIP (exit status 0) when one is missing:
//   * a running omr-service at --url (or $OMR_UI_URL) with real engines, and a user
//     token for it in --token (or $OMR_UI_TOKEN);
//   * a Chromium or Chrome on PATH (or $OMR_UI_BROWSER), run headless through
//     tests/ui/cdp.mjs; Node 22 or newer; no node packages;
//   * a photo of a page of music, --photo (or $OMR_UI_PHOTO). The default is the page
//     of ../singakademie whose number of staffs changes, so the "which staff is which
//     part" form is walked too.
//
// The walk: sign in (wrong token, then the right one), the job list, a new job, Start
// without pages, a photo through the file input, Start, progress (nothing moves, the
// focus stays), the result links, the page with the staffs drawn on it, the list with
// its filters and crops, list -> page -> list, a correction of the guess with two more
// runs, a verdict on a place of the list (given, changed, kept over a reload, taken
// back), a bar written out by hand (saved into the job options, a run with it, removed),
// phone width, dark colours, a dropped photo, a second photo of a page, a file that is
// no image, stopping a running job, a PDF job that fails, delete, sign out.
// One page takes one to two minutes to read, the whole walk about ten. The jobs it
// makes are deleted at the end.
//
// --job ID walks a finished job of that user instead of making one: sign in, result,
// page, list, phone, dark. Nothing is changed. With --write the verdict and the bar
// written out by hand are walked in that job too, without a run; both are taken back,
// so the job is left as it was (but for a verdict on the first place of its list).
// --shots DIR keeps screenshots.
import { existsSync, mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { dirname, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { Browser, findBrowser } from './cdp.mjs'

const here = dirname(fileURLToPath(import.meta.url))
const arg = (name, fallback) => {
  const i = process.argv.indexOf('--' + name)
  return i > 0 && process.argv[i + 1] ? process.argv[i + 1] : fallback
}
const URL_ = arg('url', process.env.OMR_UI_URL || 'http://127.0.0.1:8771').replace(/\/$/, '')
const TOKEN = arg('token', process.env.OMR_UI_TOKEN || '')
const PHOTO = resolve(arg('photo', process.env.OMR_UI_PHOTO || join(here, '../../../singakademie/lieder/photo/PXL_20261129_064249216.jpg')))
const JOB = arg('job', '')
const WRITE = !JOB || process.argv.includes('--write')       // may this walk change the job?
const SHOTS = arg('shots', '')
const sleep = (ms) => new Promise((r) => setTimeout(r, ms))
const skip = (why) => { console.log('SKIP: ' + why); process.exit(0) }

if (typeof WebSocket !== 'function') skip('this Node has no WebSocket (22 or newer is needed)')
const binary = findBrowser()
if (!binary) skip('no chromium or chrome on PATH (set OMR_UI_BROWSER)')
if (!TOKEN) skip('no token (--token or OMR_UI_TOKEN)')
try {
  const r = await fetch(URL_ + '/v1/health', { signal: AbortSignal.timeout(5000) })
  if (!r.ok) throw new Error('status ' + r.status)
} catch (e) { skip(`no omr-service at ${URL_} (${e.message})`) }
if (!JOB && !existsSync(PHOTO)) skip(`no photo at ${PHOTO} (--photo)`)

let failed = 0, passed = 0
const check = (what, ok, detail = '') => {
  if (ok) passed++; else failed++
  console.log(`${ok ? 'ok  ' : 'FAIL'} ${what}${ok || detail === '' ? '' : ' — ' + (typeof detail === 'string' ? detail : JSON.stringify(detail))}`)
  return ok
}
const note = (text) => console.log('     ' + text)
const auth = { Authorization: 'Bearer ' + TOKEN }
const made = []                       // jobs to delete at the end
const tmp = mkdtempSync(join(tmpdir(), 'omr-walk-'))
if (SHOTS) mkdirSync(SHOTS, { recursive: true })

const b = await Browser.launch(binary)
const shot = async (name, full = true) => { if (SHOTS) await b.screenshot(join(SHOTS, name + '.png'), { full }) }
const q = (sel) => `document.querySelector(${JSON.stringify(sel)})`
const text = (sel) => b.eval(`(${q(sel)} || {}).textContent || ''`)
const active = () => b.eval(`document.activeElement.id || document.activeElement.tagName`)
const jobState = () => text('#state')

// What must not move while a job runs: where the fixed parts of the job page are, and
// that they are still the same elements.
const watchOn = () => b.eval(`(() => {
  const sel = ['#top', '#state', '#stages', '#setup', '#start', '#del']
  const w = window.__w = { moved: [], nodes: sel.map(s => document.querySelector(s)), replaced: false, shift: 0 }
  const pos = () => sel.map(s => { const r = document.querySelector(s).getBoundingClientRect(); return Math.round(r.top + scrollY) + '/' + Math.round(r.height) }).join(' ')
  w.last = pos()
  w.timer = setInterval(() => {
    const p = pos()
    if (p !== w.last) { w.moved.push(w.last + ' -> ' + p); w.last = p }
    if (sel.some((s, i) => document.querySelector(s) !== w.nodes[i])) w.replaced = true
  }, 40)
  try { w.po = new PerformanceObserver(l => { for (const e of l.getEntries()) if (!e.hadRecentInput) w.shift += e.value }); w.po.observe({ type: 'layout-shift', buffered: false }) } catch {}
  return true
})()`)
const watchOff = () => b.eval(`(() => { const w = window.__w; clearInterval(w.timer); if (w.po) w.po.disconnect(); return { moved: w.moved, replaced: w.replaced, shift: Math.round(w.shift * 1000) / 1000 } })()`)

/** Wait for the running job on screen to end; returns what was seen on the way. */
async function untilOver(seconds = 600) {
  const seen = { steps: [], previewWhileRunning: false, staffsWhileRunning: false }
  const end = Date.now() + seconds * 1000
  for (;;) {
    const s = await b.eval(`({ state: ${q('#state')}.textContent, steps: [...document.querySelectorAll('#stages li')].map(li => li.lastChild.textContent).join(','),
      img: [...document.querySelectorAll('.sheet img')].some(i => i.complete && i.naturalWidth > 0), staffs: document.querySelectorAll('.sheet polygon').length })`)
    if (seen.steps.at(-1) !== s.steps) { seen.steps.push(s.steps); note(`${s.state}  [${s.steps}]`) }
    if (/^(Done|Failed|Cancelled)/.test(s.state)) return { ...seen, state: s.state }
    if (s.img) seen.previewWhileRunning = true
    if (s.staffs) seen.staffsWhileRunning = true
    if (Date.now() > end) throw new Error(`the job did not end within ${seconds}s`)
    await sleep(200)
  }
}

async function signIn() {
  await b.goto(URL_ + '/')
  await b.until(q('#t'), 'the sign-in form')
  check('sign in: the token field has the focus', await active() === 't')
  await b.type('not-the-token-0000000000')
  await b.key('Enter')
  await b.until(`${q('#terr')}.textContent`, 'an answer to a wrong token')
  check('sign in: a wrong token is refused in plain words', (await text('#terr')) === 'This token is not known.', await text('#terr'))
  check('sign in: the focus is back in the field', await active() === 't')
  await b.type(TOKEN)                       // the wrong one is selected, so this replaces it
  await b.key('Enter')
  await b.until(q('#new'), 'the job list after signing in')
  check('sign in: the user is named at the top', /\S+ · Sign out/.test(await text('#who')), await text('#who'))
  await shot('list')
}

async function found(id) {
  const lay = await b.eval(`fetch('/v1/jobs/${id}/layout').then(r => r.json())`)
  const page = lay.pages[0], staffs = lay.pages.reduce((n, p) => n + p.systems.reduce((m, s) => m + s.staffs.length, 0), 0)
  await b.until(`document.querySelectorAll('.sheet polygon').length === ${staffs}`, 'the staffs drawn on the page')
  await b.until(`[...document.querySelectorAll('.sheet img')].every(i => i.complete && i.naturalWidth > 0)`, 'the page preview', 30)
  const img = await b.eval(`(i => [i.naturalWidth, i.naturalHeight])(${q('#page-1 .sheet img')})`)
  check('page: the preview is a small image', Math.max(...img) <= 1600 && Math.abs(img[0] / img[1] - page.width / page.height) < 0.01, img)
  const first = page.systems[0].staffs[0], pts = first.top.concat(first.bottom)
  const want = [Math.min(...pts.map(p => p[0])) / page.width, Math.min(...pts.map(p => p[1])) / page.height,
    Math.max(...pts.map(p => p[0])) / page.width, Math.max(...pts.map(p => p[1])) / page.height]
  const got = await b.eval(`(() => { const s = ${q('#page-1 .sheet')}.getBoundingClientRect(), r = ${q('#page-1 polygon')}.getBoundingClientRect()
    return [(r.left - s.left) / s.width, (r.top - s.top) / s.height, (r.right - s.left) / s.width, (r.bottom - s.top) / s.height, s.width / s.height] })()`)
  check('page: the first staff is drawn where the layout says', want.every((w, i) => Math.abs(w - got[i]) < 0.006), { want, got })
  check('page: the sheet keeps the shape of the page', Math.abs(got[4] - page.width / page.height) < 0.01, got[4])
  const tags = await b.eval(`({ sys: document.querySelectorAll('.tag.sysno').length - document.querySelectorAll('#legend .tag.sysno').length,
    part: document.querySelectorAll('.tag.part').length, guess: document.querySelectorAll('.tag.part.guess').length,
    change: [...document.querySelectorAll('.tag.change')].map(t => t.textContent), line: document.querySelectorAll('line.change').length,
    legend: ${q('#legend')}.textContent, text: document.querySelectorAll('figure .text li').length, forms: document.querySelectorAll('#joins fieldset').length })`)
  const systems = lay.pages.reduce((n, p) => n + p.systems.length, 0)
  check('page: every system has its number, every staff its part', tags.sys === systems && tags.part === staffs, tags)
  check('page: the legend names the parts', lay.parts.every((n, i) => tags.legend.includes(`${i + 1}: ${n}`)), tags.legend)
  check('page: the same is there as text', tags.text === systems, tags.text)
  let changes = 0, before = null
  for (const p of lay.pages) for (const s of p.systems) { if (before !== null && before !== s.staffs.length) changes++; before = s.staffs.length }
  check(`page: ${changes} change(s) of the number of staffs are marked`, tags.change.length === changes && tags.line === changes, tags.change)
  check(`page: ${lay.joins.length} join(s) have a form`, tags.forms === lay.joins.length, tags.forms)
  if (lay.joins.some(j => j.source === 'guess')) check('page: guessed parts carry a question mark', tags.guess > 0 && tags.change.some(t => t.includes('guessed')), tags)
  return lay
}

// The notes of a line of the correction notation, written as the list writes a reading
// (onset:pitch/length, in quarters) and sorted: what omrpipe/fix.py makes of the line.
const asPython = (x) => String(+x.toPrecision(6))
function sounding(line) {
  const out = []
  for (const voice of line.split('|')) {
    let t = 0
    for (const tok of voice.trim().split(/\s+/).filter(Boolean)) {
      const m = tok.match(/^(.+?)\/(\d+)(?:\/(\d+))?~?$/), d = m[2] / (m[3] || 1)
      if (m[1] !== 's') for (const p of m[1].split('+')) out.push(`${asPython(t)}:${p}/${asPython(d)}`)
      t += d
    }
  }
  return out.sort().join(' ')
}
const isBarOfPart = (i) => i.kind === 'bar' && i.part && Number.isInteger(i.bar) && typeof i.winner === 'string'
const press = async (sel) => { await b.eval(`(${q(sel)}.focus(), true)`); await b.key('Enter') }
const retype = async (sel, value) => { await b.eval(`(i => { i.focus(); i.select(); return true })(${q(sel)})`); await b.type(value) }

async function reviewList(id, lay) {
  const rv = await b.eval(`fetch('/v1/jobs/${id}/review.json').then(r => r.json())`)
  const QUIET = ['vote.unverified', 'vote.single_reading', 'e11.unsure', 'vote.two_readers_agree']
  const doubt = (i) => i.reasons.some(r => !QUIET.includes(r.code))
  const shown = () => b.eval(`[...document.querySelectorAll('#items > li')].map(li => li.id.slice(3))`)
  check('list: all items are there', (await shown()).length === Math.min(200, rv.items.length), (await shown()).length)
  check('list: it is in the order of review.json', (await shown()).join() === rv.items.slice(0, 200).map(i => i.id).join())
  // filters: the part through the select, the toggle with a real click
  const setSelect = (sel, value) => b.eval(`(s => { s.focus(); s.value = ${JSON.stringify(value)}; s.dispatchEvent(new Event('change', { bubbles: true })); return true })(${q(sel)})`)
  const part = rv.items.find(i => i.part).part
  await setSelect('#fpart', part)
  let ids = await shown(), want = rv.items.filter(i => i.part === part).map(i => i.id)
  check(`list: the part filter shows the ${want.length} items of ${part}`, ids.join() === want.join(), ids.length)
  await b.click('#fdoubt')
  ids = await shown(); want = rv.items.filter(i => i.part === part && i.kind === 'bar' && doubt(i)).map(i => i.id)
  check(`list: "only bars with a sign of doubt" leaves ${want.length}`, ids.join() === want.join(), ids.length)
  check('list: the count is said', (await text('#count')).startsWith(`${want.length} of ${rv.items.length} match.`), await text('#count'))
  await setSelect('#fpart', '')
  const page = String(rv.items.find(i => i.page != null).page)
  await setSelect('#fpage', page)
  ids = await shown(); want = rv.items.filter(i => String(i.page) === page && i.kind === 'bar' && doubt(i)).map(i => i.id)
  check(`list: the page filter and the toggle together leave ${want.length}`, ids.join() === want.join(), ids.length)
  await setSelect('#fpage', '')
  await b.click('#fdoubt')
  check('list: without filters all are back', (await shown()).length === Math.min(200, rv.items.length))
  // every reason in plain words; lines of words; a line to start from for every bar
  const named = ['vote.takes_disagree', 'vote.engines_disagree', 'vote.two_readers_agree', 'layout.new_piece', 'attr.time_uncertain',
    'text.title_unverified', 'engine.gated_out', 'lyrics.syllable_count', 'lyrics.unknown_word', 'lyrics.low_ocr_confidence']
  const codes = [...new Set(rv.items.flatMap(i => i.reasons.map(r => r.code)).concat(named))]
  const plain = await b.eval(`({ none: ${JSON.stringify(codes)}.filter(c => !WHY[c]), group: ['e11.new', 'homr.new', 'lyrics.new'].filter(c => !why(c)),
    raw: [...document.querySelectorAll('#items .why > li')].filter(li => li.firstChild.textContent.trim() === li.querySelector('code').textContent).length })`)
  check(`list: each of the ${codes.length} reasons has a line in plain words`, !plain.none.length && !plain.group.length && plain.raw === 0, plain)
  const line = rv.items.slice(0, 200).find(i => i.kind === 'lyric_line')
  if (line) {
    const li = await b.eval(`(li => ({ head: li.querySelector('strong').textContent, said: (li.querySelector('q') || {}).textContent, fix: !!li.querySelector('details.fix'), verdict: li.querySelectorAll('button[data-v]').length }))(${q('#it-' + line.id)})`)
    check('list: a line of words shows its verse, its bars and the text as read', li.head.startsWith(`Words, verse ${line.verse}, bar`) && li.head.includes(String(line.last_bar)) && li.said === line.winner && !li.fix && li.verdict === 3, li)
  }
  const drafts = await b.eval(`[...document.querySelectorAll('#items form[data-key]')].map(f => [f.closest('li').id.slice(3), f.dataset.key, f.querySelector('input').value])`)
  const barsOfParts = rv.items.slice(0, 200).filter(isBarOfPart)
  const off = barsOfParts.filter(i => { const d = drafts.find(x => x[0] === i.id); return !d || d[1] !== `${i.part}:${i.bar}` || sounding(d[2]) !== i.winner.split(' ').filter(Boolean).sort().join(' ') })
  check(`list: each of the ${barsOfParts.length} bars has a line to start from that holds the notes of its reading`, drafts.length === barsOfParts.length && !off.length, off.slice(0, 3).map(i => [i.id, i.winner, (drafts.find(x => x[0] === i.id) || [])[2]]))
  // a crop: it loads, and its place was kept free at the right size
  const crop = rv.items.find(i => i.crop)
  if (crop) {
    const sel = `#it-${crop.id} img`
    await b.eval(`(${q(sel)}.scrollIntoView({ block: 'center' }), true)`)
    await b.until(`${q(sel)}.complete && ${q(sel)}.naturalWidth > 0`, 'a crop image', 20)
    const d = await b.eval(`(i => [i.naturalWidth, i.naturalHeight, +i.getAttribute('width'), +i.getAttribute('height')])(${q(sel)})`)
    check('list: the crop of a bar loads and has the size the page kept free', d[0] === d[2] && d[1] === d[3], d)
  }
  // list -> page -> list, with the keyboard
  const item = rv.items.find(i => i.bbox && i.page != null)
  const btn = `#it-${item.id} button[data-show]`
  await b.eval(`(${q(btn)}.focus(), true)`)
  await b.key('Enter')
  await b.until(q('#back'), 'the box on the page')
  await b.until(`(r => r.top >= 0 && r.bottom <= innerHeight)(${q('rect.hl')}.getBoundingClientRect())`, 'the box scrolled into view')
  const pg = lay.pages.find(p => p.page === item.page)
  const box = await b.eval(`(() => { const s = ${q(`#page-${item.page} .sheet`)}.getBoundingClientRect(), r = ${q('rect.hl')}.getBoundingClientRect()
    return [(r.left - s.left) / s.width, (r.top - s.top) / s.height, (r.right - s.left) / s.width, (r.bottom - s.top) / s.height] })()`)
  const wantBox = [item.bbox[0] / pg.width, item.bbox[1] / pg.height, item.bbox[2] / pg.width, item.bbox[3] / pg.height]
  check('list -> page: the box of the item is drawn at its place', wantBox.every((w, i) => Math.abs(w - box[i]) < 0.008), { wantBox, box })
  check('list -> page: the focus is on the way back', await active() === 'back')
  check('list -> page: the item is marked in the list', await b.eval(`${q(`#it-${item.id}`)}.classList.contains('sel')`))
  await shot('highlight', false)
  await b.key('Enter')
  await b.until(`document.activeElement === ${q(btn)}`, 'the focus back on the item')
  await b.until(`(r => r.top >= 0 && r.bottom <= innerHeight)(${q(btn)}.getBoundingClientRect())`, 'the item scrolled into view')
  check('page -> list: back at the item', true)
  // a bar with a sign of doubt, clicked on the page
  if (await b.eval(`!!${q('rect.doubt')}`)) {
    const id2 = await b.eval(`${q('rect.doubt')}.dataset.id`)
    // the way back to the list scrolls smoothly; a click while the page still moves would hit another bar
    await b.until(`new Promise(r => { const y = scrollY; setTimeout(() => r(scrollY === y), 200) })`, 'the page to stand still')
    await b.click('rect.doubt')
    await b.until(`${q('#back')} && ${q('#back')}.dataset.item === ${JSON.stringify(id2)}`, 'a click on a marked bar')
    await b.click('#back')
    await b.until(`document.activeElement === ${q(`#it-${id2} button[data-show]`)}`, 'the list item of the marked bar')
    check('page -> list: a click on a marked bar leads to its item', true)
  }
  return rv
}

// A verdict on the first place of the list: given with the keyboard, a note added, changed,
// filtered away, still there after loading the page again. takeBack() ends it.
async function verdict(id, rv) {
  const it = rv.items[0], li = `#it-${it.id}`, n = rv.items.length
  const server = async () => (await b.eval(`fetch('/v1/jobs/${id}/verdicts').then(r => r.json())`)).verdicts
  const state = () => b.eval(`(li => ({ ok: li.querySelector('[data-v=ok]').getAttribute('aria-pressed'), wrong: li.querySelector('[data-v=wrong]').getAttribute('aria-pressed'),
    back: !li.querySelector('[data-v=""]').hidden, note: li.querySelector('[data-note]').value, said: li.querySelector('.vst').textContent, same: li === window.__li,
    focus: document.activeElement.dataset.v, count: ${q('#vcount')}.textContent }))(${q(li)})`)
  await b.eval(`fetch('/v1/jobs/${id}/review/${it.id}', { method: 'POST', body: '{"verdict": ""}' }).then(r => r.ok)`)
  await b.reload()
  await b.until(q(li), 'the list after loading the page again', 30)
  let s = await state()
  check('verdict: every place has Right and Wrong, and none is given yet', await b.eval(`[...document.querySelectorAll('#items > li')].every(li => li.querySelectorAll('button[data-v][aria-pressed]').length === 2 && li.querySelector('input[data-note]'))`)
    && s.ok === 'false' && s.wrong === 'false' && !s.back && s.count === `0 of ${n} have your verdict.`, s)
  check('verdict: it is said near the list that a run makes the list anew', (await text('#review')).includes('After “Run again” the list is made anew, so a verdict from before may then stand at another place.'))
  await b.eval(`(window.__li = ${q(li)}, true)`)
  await press(`${li} button[data-v=ok]`)
  await b.until(`${q(li + ' button[data-v=ok]')}.getAttribute('aria-pressed') === 'true'`, 'the answer to Right')
  s = await state()
  check('verdict: Right, given with the keyboard, is saved', JSON.stringify(await server()) === JSON.stringify({ [it.id]: { note: '', verdict: 'ok' } }) && s.said === 'You said: right.' && s.back, [await server(), s])
  check('verdict: the focus stays on the button, the list is not built again', s.focus === 'ok' && s.same, s)
  check('verdict: the number of verdicts is said', s.count === `1 of ${n} have your verdict: 1 right, 0 wrong.`, s.count)
  await b.click(`${li} input[data-note]`)
  await b.type('an octave')
  await b.key('Enter')
  await b.until(`${q(li + ' .vst')}.textContent === 'You said: right. The note is saved.'`, 'the answer to a note')
  check('verdict: a note is saved with it', (await server())[it.id].note === 'an octave' && await b.eval(`document.activeElement === ${q(li + ' input[data-note]')}`), await server())
  // another note and, without a pause, a click: leaving the field saves the note, and the click must count too
  await retype(`${li} input[data-note]`, 'an octave too low')
  await b.click(`${li} button[data-v=wrong]`)
  await b.until(`${q(li + ' button[data-v=wrong]')}.getAttribute('aria-pressed') === 'true'`, 'the answer to Wrong')
  s = await state()
  check('verdict: Wrong replaces Right and keeps the note', JSON.stringify(await server()) === JSON.stringify({ [it.id]: { note: 'an octave too low', verdict: 'wrong' } })
    && s.ok === 'false' && s.count === `1 of ${n} have your verdict: 0 right, 1 wrong.`, [await server(), s])
  const shown = () => b.eval(`[...document.querySelectorAll('#items > li')].map(li => li.id.slice(3))`)
  await b.click('#ffresh')
  check(`verdict: "only places not yet looked at" leaves ${n - 1}`, (await shown()).join() === rv.items.filter(i => i.id !== it.id).slice(0, 200).map(i => i.id).join()
    && (await text('#count')).startsWith(`${n - 1} of ${n} match.`), await text('#count'))
  await b.click('#ffresh')
  await b.reload()
  await b.until(q(li), 'the list after loading the page again', 30)
  s = await state()
  check('verdict: after loading the page again it is still shown', s.wrong === 'true' && s.ok === 'false' && s.back && s.note === 'an octave too low' && s.said === 'You said: wrong.'
    && s.count.startsWith(`1 of ${n} have your verdict`) && await b.eval(`${q(li)}.classList.contains('v-wrong')`), s)
  return async function takeBack() {
    await b.eval(`(window.__li = ${q(li)}, true)`)
    await press(`${li} button[data-v=""]`)
    await b.until(`${q(li + ' button[data-v=""]')}.hidden`, 'the answer to Take back')
    s = await state()
    check('verdict: Take back removes it, and the focus goes to the button that was pressed', JSON.stringify(await server()) === '{}' && s.wrong === 'false' && s.focus === 'wrong' && s.same
      && s.count === `0 of ${n} have your verdict.` && s.said.startsWith('Taken back.'), [await server(), s])
  }
}

// A bar written out by hand: the line to start from, a slip, the save into the job
// option "fixes" beside an entry that was there already. Returns the bar and its line.
async function writeOut(id, rv) {
  const bars = rv.items.slice(0, 200).filter(i => isBarOfPart(i) && i.winner)
  const bar = bars[0], other = bars[1], key = `${bar.part}:${bar.bar}`, li = `#it-${bar.id}`
  const options = async () => (await b.eval(`fetch('/v1/jobs/${id}').then(r => r.json())`)).options
  const put = (fixes) => b.eval(`fetch('/v1/jobs/${id}/options', { method: 'PUT', body: ${JSON.stringify(JSON.stringify({ fixes }))} }).then(r => r.ok)`)
  check('by hand: the job has no bar written out yet, and no list of them is shown', JSON.stringify((await options()).fixes || {}) === '{}' && await b.eval(`${q('#byhand')}.hidden`), await options())
  await b.eval(`(window.__li = ${q(li)}, true)`)
  await press(`${li} details.fix summary`)
  await b.until(`${q(li + ' details.fix')}.open`, '"Write this bar out" to open')
  const line = await b.eval(`${q(li + ' form input')}.value`)
  const told = await text(`${li} form small`)
  check('by hand: the field holds a line to start from, said to be one, and the notation is explained', sounding(line) === bar.winner.split(' ').sort().join(' ')
    && told.includes('This line is a start, made from the reading.') && told.includes('pitch/length in quarters') && told.includes('upper one first'), [line, told])
  await retype(`${li} form input`, 'X9/1 C4/1/0')
  await b.key('Enter')
  await b.until(`${q(li + ' .fst')}.textContent`, 'an answer to a slip')
  check('by hand: a slip is said in plain words and nothing is saved', (await text(`${li} .fst`)) === '“X9” is not a pitch like C4, F#3 or Bb2.' && JSON.stringify((await options()).fixes || {}) === '{}'
    && await active() === `fx-${bar.id}`, [await text(`${li} .fst`), await active()])
  // an entry made elsewhere in the meantime must survive the save
  const otherKey = `${other.part}:${other.bar}`, otherLine = await b.eval(`${q(`#it-${other.id} form input`)}.value`)
  await put({ [otherKey]: otherLine })
  await retype(`${li} form input`, '  ' + line.replace(/ /g, '  ') + ' ')
  await b.key('Enter')
  await b.until(`${q(li + ' .fst')}.textContent.startsWith('Saved.')`, 'the bar to be saved')
  const fixes = (await options()).fixes
  check(`by hand: the bar is in the job option fixes as "${key}", beside the entry that was there`, JSON.stringify(fixes) === JSON.stringify(Object.fromEntries([[key, line], [otherKey, otherLine]].sort())), fixes)
  check('by hand: it says to press "Run again"', (await text(`${li} .fst`)).includes('Press “Run again”') && (await text('#fixsay')).includes('The score does not have these changes yet. Press “Run again”'), [await text(`${li} .fst`), await text('#fixsay')])
  check('by hand: the focus stays in the field, the list is not built again', await active() === `fx-${bar.id}` && await b.eval(`${q(li)} === window.__li`) && (await text(`${li} .fwhat`)) === 'This is the line you saved for this bar.', await active())
  const rows = await b.eval(`[...document.querySelectorAll('#fixlist li')].map(li => [li.querySelector('strong').textContent, li.querySelector('code').textContent, li.querySelector('button').dataset.unfix, li.querySelector('.muted').textContent])`)
  check('by hand: both bars are listed with a way to remove each', !await b.eval(`${q('#byhand')}.hidden`) && rows.length === 2 && rows.some(r => r[0].startsWith(`Bar ${bar.bar}, `) && r[1] === line && r[2] === key && r[3] === 'Not in the score yet.'), rows)
  await press(`#fixlist button[data-unfix="${otherKey}"]`)
  await b.until(`document.querySelectorAll('#fixlist li').length === 1`, 'the other bar to be removed')
  check('by hand: Remove takes one bar out of the option and leaves the other', JSON.stringify((await options()).fixes) === JSON.stringify({ [key]: line })
    && (await text('#fixsay')).includes('is removed.') && await b.eval(`document.activeElement.dataset.unfix`) === key, [await options(), await text('#fixsay')])
  return { bar, key, line, options }
}

// After a run with the bar written out: it is in the score and no longer in the list.
async function builtByHand(id, w) {
  const rv = await b.eval(`fetch('/v1/jobs/${id}/review.json').then(r => r.json())`)
  await b.until(`!${q('#review')}.inert && ${q('#items > li')} && /In the score|Could not/.test(${q('#fixlist')}.textContent)`, 'the list of the run with the bar', 30)
  check('by hand: after "Run again" the bar is in the score and no longer in the list', rv.summary.fixed_by_hand === 1 && !rv.items.some(i => isBarOfPart(i) && `${i.part}:${i.bar}` === w.key)
    && await b.eval(`!${q(`#items form[data-key="${w.key}"]`)}`) && (await text('#fixlist')).includes('In the score.') && (await text('#fixsay')) === 'The score was built with this bar.', [rv.summary.fixed_by_hand, await text('#fixlist'), await text('#fixsay')])
  check('by hand: the result says how many bars were written out', (await text('#result')).includes('1 bar was written out by hand. It is not in the list below.'), await text('#result .facts'))
}

async function removeByHand(w, built) {
  await press(`#fixlist button[data-unfix="${w.key}"]`)
  await b.until(`!${q('#fixlist li')}`, 'the bar to be removed')
  const said = await text('#fixsay')
  check('by hand: Remove empties the option, and it says what to do now', JSON.stringify((await w.options()).fixes) === '{}' && said.includes('is removed.')
    && said.endsWith(built ? 'Press “Run again” at the top of the page.' : 'No bar is written out by hand now.') && await active() === 'fixtop', [await w.options(), said, await active()])
}

async function narrowAndDark(name) {
  await b.viewport(390, 800, { mobile: true, scale: 2 })
  await sleep(400)
  const w = await b.eval(`({ doc: document.documentElement.scrollWidth, win: innerWidth,
    out: [...document.querySelectorAll('button, input, select, a, img, .sheet, .card, li')].filter(e => e.getClientRects().length && e.getBoundingClientRect().right > innerWidth + 1).map(e => e.tagName + '#' + e.id).slice(0, 5) })`)
  check(`${name} at phone width: nothing is wider than the screen`, w.doc <= w.win && w.win === 390 && !w.out.length, w)
  const small = await b.eval(`[...document.querySelectorAll('button:not(.link):not(.chip), select, input[type=text]')].filter(e => e.getClientRects().length && e.getBoundingClientRect().height < 40).map(e => e.id || e.textContent).slice(0, 5)`)
  check(`${name} at phone width: buttons and fields are at least 40 px high`, !small.length, small)
  await shot(name + '-phone')
  const lum = () => b.eval(`(c => { const [r, g, bl] = c.match(/\\d+/g).map(Number); return (0.2126 * r + 0.7152 * g + 0.0722 * bl) / 255 })(getComputedStyle(document.body).backgroundColor)`)
  await b.scheme('dark')
  await sleep(200)
  const dark = await lum(), ink = await b.eval(`getComputedStyle(document.body).color`)
  await shot(name + '-phone-dark')
  await b.scheme('light')
  await sleep(200)
  check(`${name}: dark and light colours follow the system`, dark < 0.15 && (await lum()) > 0.85, { dark, ink })
  await b.viewport(1100, 900)
  await sleep(300)
}

try {
  note(`${b.version}, ${URL_}`)
  await signIn()

  let id = Number(JOB)
  if (!JOB) {
    // ---- the list, with the keyboard: heading -> title -> button
    await b.key('Tab')
    check('list: Tab goes to the title field', await active() === 'title', await active())
    await b.type('UI walk')
    await b.key('Tab')
    check('list: then to "New job"', await b.eval(`document.activeElement.textContent`) === 'New job')
    await b.key('Enter')
    await b.until(`/^#\\/job\\/\\d+$/.test(location.hash) && ${q('#start')}`, 'the page of the new job')
    id = Number((await b.eval(`location.hash`)).split('/')[2])
    made.push(id)
    check('new job: it says that it is new', (await jobState()).startsWith('New.'), await jobState())
    const steps = (await b.eval(`fetch('/v1/info').then(r => r.json())`)).stages
    check(`new job: photos and settings are open, the ${steps.length} steps are listed`, await b.eval(`${q('#setup')}.open && [...document.querySelectorAll('#stages li')].every(li => li.lastChild.textContent === 'not yet')`)
      && await b.eval(`document.querySelectorAll('#stages li').length`) === steps.length)
    await b.click('#start')
    await b.until(`${q('#msg')}.textContent`, 'an answer to Start without pages')
    check('new job: Start without pages says what to do', (await text('#msg')) === 'Add a photo, a scan or a PDF first.', await text('#msg'))
    // ---- settings typed before the upload must survive it
    await b.click('#names')
    await b.type('Sopran, Alt, Männer')
    await b.files('#pick', [PHOTO])
    await b.until(q('#pages .card'), 'the card of page 1', 60)
    check('upload: page 1 has one photo', /Page 1\s+1 photo, \d+\.\d MB/.test(await text('#pages .card')), await text('#pages .card'))
    check('upload: it is said', (await text('#msg')) === '1 file added.', await text('#msg'))
    check('upload: what was typed is still there', await b.eval(`${q('#names')}.value`) === 'Sopran, Alt, Männer')
    check('upload: a second photo of the page can be added', await b.eval(`!!${q('#more-1')}`))
    await shot('new-job')
    // ---- start and watch
    await watchOn()
    await b.click('#start')
    await b.until(`/^(Waiting|Running)/.test(${q('#state')}.textContent)`, 'the job to start')
    check('start: the fields are off while it runs', await b.eval(`${q('#title')}.disabled && ${q('#pick')}.disabled && ${q('#start')}.disabled`))
    await b.eval(`(${q('#del')}.focus(), true)`)
    const run = await untilOver()
    const w = await watchOff()
    check('run: it ends with "Done."', run.state.startsWith('Done.'), run.state)
    check('run: nothing above the results moved', !w.moved.length, w.moved)
    check('run: the page was not built again', !w.replaced)
    check('run: the keyboard focus stayed on its button', await active() === 'del', await active())
    check('run: the page image shows before the job ends', run.previewWhileRunning)
    check('run: the staffs are drawn before the job ends', run.staffsWhileRunning)
    note(`layout shift reported by the browser during the run: ${w.shift}`)
    const job = await b.eval(`fetch('/v1/jobs/${id}').then(r => r.json())`)
    check('start: the settings were saved', job.options.part_names.join() === 'Sopran,Alt,Männer' && job.options.title === 'UI walk', job.options)
  } else {
    await b.goto(`${URL_}/#/job/${id}`)
    await b.until(q('#start'), 'the page of job ' + id)
  }

  // ---- result
  await b.until(q('#result a'), 'the result links', 30)
  await b.until(q('#items > li'), 'the list', 30)
  const links = await b.eval(`Promise.all([...document.querySelectorAll('#result a')].map(async a => { const r = await fetch(a.href); return [a.textContent, r.status, r.headers.get('content-type'), (await r.arrayBuffer()).byteLength] }))`)
  const job0 = await b.eval(`fetch('/v1/jobs/${id}').then(r => r.json())`), score = await b.eval(`fetch('/v1/jobs/${id}/score.json').then(r => r.json())`)
  const wanted = ['score.pdf', 'score.ly', 'score.musicxml', 'result.zip'].concat(score.voices_ly && score.voices_ly.written ? ['voices.ly', 'voices.pdf'] : [], job0.outputs.filter(f => /^piece-\d+\./.test(f)))
  check(`result: the ${wanted.length} files of the score are linked by their names`, wanted.every(n => links.some(l => l[0] === n)), [wanted, links.map(l => l[0])])
  check(`result: each of the ${links.length} links can be fetched`, links.every(l => l[1] === 200 && l[3] > 100), links.filter(l => l[1] !== 200))
  const rv0 = await b.eval(`fetch('/v1/jobs/${id}/review.json').then(r => r.json())`), sum = rv0.summary, res = await text('#result')
  check('result: the summary sentence is shown', /\d+ bars in \d+ part/.test(res) && res.includes(sum.sentence))
  check('result: it says what is known of the words, of the second reader, and what was not read', (!sum.lyrics.lines || res.includes(`Words: ${sum.lyrics.lines} line`) && res.includes(`${sum.lyrics.lines_listed} of the lines`))
    && res.includes(sum.confirmed_by_second_reader ? `A second reader has the same notes in ${sum.confirmed_by_second_reader} of the ${sum.staff_bars} bars` : 'No bar was confirmed by a second reader.')
    && res.includes(`Not read at all: ${sum.not_read.join(', ')}.`), await text('#result .facts'))
  const lay = await found(id)
  await shot('job')
  await reviewList(id, lay)

  // ---- correct the guess, run again, take the correction back
  if (!JOB && lay.joins.some(j => j.source === 'guess')) {
    const jn = lay.joins.find(j => j.source === 'guess')
    const sels = await b.eval(`[...document.querySelectorAll('#joins select[data-join="${jn.bar}"]')].map(s => s.id)`)
    const setv = (sid, v) => b.eval(`(s => { s.focus(); s.value = '${v}'; s.dispatchEvent(new Event('change', { bubbles: true })); return true })(${q('#' + sid)})`)
    await setv(sels[0], jn.slots[1])
    await b.click('#joins button.primary')
    await b.until(`${q('#jmsg')}.textContent`, 'an answer to two staffs on one part')
    check('joins: two staffs on one part are refused in plain words', (await text('#jmsg')).includes('every staff needs a part of its own'), await text('#jmsg'))
    check('joins: nothing was started', (await jobState()).startsWith('Done.'))
    const large = Math.max(jn.before, jn.after)
    const other = [...Array(large).keys()].filter(k => !jn.slots.includes(k))[0]
    const want = [jn.slots[0], other].concat(jn.slots.slice(2)).sort((x, y) => x - y)
    for (const [i, sid] of sels.entries()) await setv(sid, want[i])
    const height = await b.eval(`document.documentElement.scrollHeight`)
    await watchOn()
    await b.click('#joins button.primary')
    await b.until(`/^(Waiting|Running)/.test(${q('#state')}.textContent)`, 'the second run to start')
    check('joins: while it runs again, the old result stays, greyed and off', await b.eval(`${q('#review')}.inert && ${q('#result')}.inert && !!${q('#items > li')} && document.querySelectorAll('.sheet polygon').length > 0 && ${q('#joins select')}.disabled`))
    check('joins: the page keeps its length', Math.abs(await b.eval(`document.documentElement.scrollHeight`) - height) < 40, [height, await b.eval(`document.documentElement.scrollHeight`)])
    let run = await untilOver()
    let w = await watchOff()
    check('joins: the second run ends with "Done."', run.state.startsWith('Done.'), run.state)
    check('joins: nothing above the results moved', !w.moved.length && !w.replaced, w)
    await b.until(`[...document.querySelectorAll('.tag.change')].some(t => t.textContent.includes('set by you'))`, 'the mark of a set join', 30)
    const job = await b.eval(`fetch('/v1/jobs/${id}').then(r => r.json())`)
    const lay2 = await b.eval(`fetch('/v1/jobs/${id}/layout').then(r => r.json())`)
    check(`joins: the job option is {"${jn.bar}": [${want}]}`, JSON.stringify(job.options.joins) === JSON.stringify({ [jn.bar]: want }), job.options.joins)
    check('joins: the score was built with it', lay2.joins[0].source === 'job' && lay2.joins[0].slots.join() === want.join(), lay2.joins)
    const tags = await b.eval(`({ guess: document.querySelectorAll('.tag.part.guess').length, parts: [...document.querySelectorAll('.tag.part')].map(t => t.textContent).join(''), said: ${q('#joins fieldset p')}.textContent })`)
    check('joins: the page shows the new parts, without question marks', tags.guess === 0 && tags.said.includes('You set this.'), tags)
    await shot('joins-set')
    await b.until(`!${q('#review')}.inert && ${q('#items > li')}`, 'the new list')
    await b.click('#joins button[data-guess]')
    await b.until(`/^(Waiting|Running)/.test(${q('#state')}.textContent)`, 'the third run to start')
    run = await untilOver()
    await b.until(`!!${q('.tag.part.guess')}`, 'the guess back on the page', 30)
    const job3 = await b.eval(`fetch('/v1/jobs/${id}').then(r => r.json())`)
    check('joins: "Back to the guess" removes the option and runs again', run.state.startsWith('Done.') && JSON.stringify(job3.options.joins) === '{}', job3.options.joins)
  }

  // ---- a verdict, and a bar written out by hand
  if (WRITE) {
    const rv = await b.eval(`fetch('/v1/jobs/${id}/review.json').then(r => r.json())`)
    const takeBack = await verdict(id, rv)
    const w = await writeOut(id, rv)
    await shot('by-hand')
    await narrowAndDark('job')          // with a verdict, an open field and the list of bars by hand
    await takeBack()
    if (!JOB) {
      await watchOn()
      await b.click('#start')
      await b.until(`/^(Waiting|Running)/.test(${q('#state')}.textContent)`, 'the run with the bar to start')
      const run = await untilOver(), moved = await watchOff()
      check('by hand: the run with the bar ends with "Done.", and nothing above the results moved', run.state.startsWith('Done.') && !moved.moved.length && !moved.replaced, [run.state, moved])
      await builtByHand(id, w)
      await shot('by-hand-built')
    }
    await removeByHand(w, !JOB)
  } else await narrowAndDark('job')

  if (!JOB) {
    // ---- the list again, at phone width too
    await b.goto(URL_ + '/#/')
    await b.until(q('#new'), 'the job list')
    check('list: the job of this walk is listed as done', (await text(`#st-${id}`)).startsWith('Done.'), await text(`#st-${id}`))
    await narrowAndDark('list')
    const fresh = async (not) => {
      await b.goto(URL_ + '/#/')
      await b.until(q('#new'), 'the job list')
      await b.click('#new button')
      await b.until(`/^#\\/job\\/\\d+$/.test(location.hash) && ${q('#pick')} && ![${not}].includes(+location.hash.split('/')[2])`, 'another new job')
      const n = Number((await b.eval(`location.hash`)).split('/')[2])
      made.push(n)
      return n
    }
    // ---- a second job: a photo dropped on the page, a second photo of it, refused files, stop
    const id2 = await fresh([id])
    await b.drop('#drop', [PHOTO])
    await b.until(q('#pages .card'), 'the card of the dropped photo', 60)
    check('drop: a photo dropped on the page becomes page 1', /Page 1\s+1 photo/.test(await text('#pages .card')), await text('#pages .card'))
    await b.files('#more-1', [PHOTO])
    await b.until(`/2 photos/.test(${q('#pages .card')}.textContent)`, 'the second photo of page 1', 60)
    check('upload: a second photo of a page is taken', /2 photos/.test(await text('#pages .card')), await text('#pages .card'))
    const txt = join(tmp, 'notes.jpg')
    writeFileSync(txt, 'this is not an image')
    await b.files('#pick', [txt])
    await b.until(`${q('#msg')}.classList.contains('bad')`, 'an answer to a file that is no image')
    check('upload: a file that is no image is refused with its name', (await text('#msg')).startsWith('notes.jpg: this is not a JPEG'), await text('#msg'))
    await b.click('#start')
    await b.until(`/^Running/.test(${q('#state')}.textContent)`, 'the second job to run', 30)
    check('stop: the button says what it does now', (await text('#del')) === 'Stop and delete', await text('#del'))
    await b.click('#del')
    await b.until(`location.hash === '#/' && ${q('#new')}`, 'the list after stopping', 150)
    check('stop: a running job can be stopped and deleted', b.dialogs.at(-1) === 'Stop this job and delete it with its files?' && await b.eval(`!${q(`#st-${id2}`)}`), b.dialogs)
    // ---- a third job: a PDF. Start must be possible although no page is listed yet;
    //      this PDF is empty, so the job fails and has to say why
    const id3 = await fresh([id, id2])
    const pdf = join(tmp, 'empty.pdf')
    writeFileSync(pdf, '%PDF-1.4\n%%EOF\n')
    await b.files('#pick', [pdf])
    await b.until(`${q('#msg')}.textContent.includes('PDF')`, 'the PDF to arrive')
    check('pdf: after a PDF upload Start can be pressed', await b.eval(`!${q('#start')}.disabled`), await text('#msg'))
    await b.click('#start')
    await b.until(`/^Failed/.test(${q('#state')}.textContent)`, 'the job with the empty PDF to fail', 60)
    check('failed job: it says why, and which step', /^Failed\. The PDF could not be turned into page images/.test(await jobState())
      && (await text('#errs')).startsWith('Take the pages out of the PDF:') && await b.eval(`${q('#stages li')}.className`) === 'failed', [await jobState(), await text('#errs')])
    await shot('failed', false)
    // ---- delete through the UI
    const asked = b.dialogs.length
    for (const n of [id3, id]) {
      await b.goto(`${URL_}/#/job/${n}`)
      await b.until(`${q('#top')} && ${q('#top')}.textContent.startsWith('Job ${n}') && ${q('#del')}`, 'the page of job ' + n)
      await b.click('#del')
      await b.until(`location.hash === '#/' && ${q('#new')}`, 'the list after deleting')
    }
    check('delete: it asks first', b.dialogs.length === asked + 2 && b.dialogs.slice(asked).every(d => d === 'Delete this job and its files?'), b.dialogs)
    check('delete: the jobs are gone from the list', await b.eval(`!${q(`#st-${id}`)} && !${q(`#st-${id3}`)}`))
    await b.goto(`${URL_}/#/job/${id}`)
    await b.until(`${q('#app')}.textContent.includes('There is no such job.')`, 'the page of a deleted job')
    check('delete: the page of a deleted job says so', true)
  }

  // ---- sign out
  await b.click('#out')
  await b.until(q('#t'), 'the sign-in form after signing out')
  check('sign out: the session is over', await b.eval(`fetch('/v1/info').then(r => r.status)`) === 401)

  // refused on purpose in this walk: no token, Start without pages, a file that is no
  // image, the page of a deleted job
  const expected = /status of (401|409|415)|status of 404 .*\/v1\/jobs\/\d+$/
  const errors = b.errors.filter(e => !expected.test(e))
  check('no script error and no failed request besides the refused ones', !errors.length, errors)
} catch (e) {
  failed++
  console.log('FAIL the walk stopped: ' + e.message)
  await shot('stopped').catch(() => {})
  if (b.errors.length) console.log('     page errors: ' + JSON.stringify(b.errors))
} finally {
  await b.close()
  rmSync(tmp, { recursive: true, force: true })
  for (const n of made) await fetch(`${URL_}/v1/jobs/${n}`, { method: 'DELETE', headers: auth }).catch(() => {})
}
console.log(`${passed} ok, ${failed} failed`)
process.exit(failed ? 1 : 0)
