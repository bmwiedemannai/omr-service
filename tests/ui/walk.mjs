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
// its filters and crops, list -> page -> list, the PDFs to view and to download, the
// score drawn in the browser (not installed, not loadable, loaded, the marks of the list
// on the right bars, mark -> list -> mark, several sheets, phone, dark), a correction of
// the guess with two more runs, a verdict on a place of the list (given, changed, kept over a reload, taken
// back), a bar written out by hand (saved into the job options, a run with it, removed),
// phone width, dark colours, a dropped photo, a second photo of a page, a file that is
// no image, stopping a running job, a PDF job that fails, delete, sign out.
// One page takes one to two minutes to read, the whole walk about ten. The jobs it
// makes are deleted at the end.
//
// --job ID walks a finished job of that user instead of making one: sign in, result,
// page, list, score, phone, dark. Nothing is changed. With --write the verdict and the bar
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
const tmp = mkdtempSync(join(resolve(tmpdir()), 'omr-walk-'))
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

// The list starts with the bars that carry a sign of doubt; a page that was loaded anew is
// asked for all places before the walk goes on.
const allPlaces = async () => {
  await b.until(q('#fdoubt'), 'the filters of the list', 30)
  if (await b.eval(`${q('#fdoubt')}.checked`)) await b.click('#fdoubt')
}

async function reviewList(id, lay) {
  const rv = await b.eval(`fetch('/v1/jobs/${id}/review.json').then(r => r.json())`)
  const doubt = inDoubt
  const shown = () => b.eval(`[...document.querySelectorAll('#items > li')].map(li => li.id.slice(3))`)
  // the list starts with the bars that carry a sign of doubt, where there are any
  const first = rv.items.filter(i => i.kind === 'bar' && doubt(i)).map(i => i.id), ticked = await b.eval(`${q('#fdoubt')}.checked`)
  check(`list: it starts with ${first.length ? `the ${first.length} bars with a sign of doubt, the box ticked` : 'all places, as no bar carries a sign of doubt'}`,
    ticked === first.length > 0 && (await shown()).join() === (first.length ? first : rv.items.map(i => i.id)).slice(0, 200).join()
    && (await text('#count')).startsWith(first.length && first.length < rv.items.length ? `${first.length} of ${rv.items.length} match.` : `All ${rv.items.length} shown.`), [ticked, (await shown()).length, await text('#count')])
  if (ticked) await b.click('#fdoubt')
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
  const named = ['vote.takes_disagree', 'vote.engines_disagree', 'vote.two_readers_agree', 'layout.new_piece', 'attr.time_uncertain', 'bar.length',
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
  // rings: every note that was read has one on the crop, at its place on the page, with its name
  // a bar with a note outside its picture, where the job has one: there the line below matters
  const outside = i => i.heads.some(h => h.x < i.crop_box[0] || h.x > i.crop_box[2] || h.y < i.crop_box[1] || h.y > i.crop_box[3])
  const withRings = rv.items.slice(0, 200).filter(i => i.crop && i.crop_box && (i.heads || []).length)
  const ringed = withRings.find(outside) || withRings[0]
  if (ringed) {
    const sel = `#it-${ringed.id}`, box = ringed.crop_box, more = (ringed.suggestion || {}).heads || []
    await b.eval(`(${q(sel + ' img')}.scrollIntoView({ block: 'center' }), true)`)
    await b.until(`${q(sel + ' img')}.complete && ${q(sel + ' img')}.naturalWidth > 0`, 'the crop of a bar with rings', 20)
    const got = await b.eval(`(li => { const im = li.querySelector('.crop img').getBoundingClientRect(), k = im.width / ${box[2] - box[0]};
      return { rings: [...li.querySelectorAll('.rings circle')].map(c => { const r = c.getBoundingClientRect(); return [(r.left + r.width / 2 - im.left) / k, (r.top + r.height / 2 - im.top) / k, c.getAttribute('class')] }),
        names: [...li.querySelectorAll('.rings text')].map(t => t.textContent), key: (li.querySelector('.ringkey') || {}).textContent || '',
        stroke: [...li.querySelectorAll('.rings circle')].map(c => getComputedStyle(c).stroke) } })(${q(sel)})`)
    // a note that was read at a place outside the picture has no ring; the line below names it
    const inside = h => h.x >= box[0] && h.x <= box[2] && h.y >= box[1] && h.y <= box[3]
    const lost = ringed.heads.filter(h => !inside(h)).map(h => h.name)
    const want = ringed.heads.filter(inside).map(h => [h.x - box[0], h.y - box[1], h.voice > 1 ? 'v2' : 'v1']).concat(more.filter(inside).map(h => [h.x - box[0], h.y - box[1], 'sg']))
    check(`list: the ${want.length} notes of a bar have their rings on the picture, each at its place and in the colour of its voice`,
      got.rings.length === want.length && got.rings.every((r, n) => Math.abs(r[0] - want[n][0]) < 1.5 && Math.abs(r[1] - want[n][1]) < 1.5 && r[2] === want[n][2])
      && new Set(got.stroke).size === new Set(want.map(w => w[2])).size, [got.rings, want])
    check('list: each ring has the name of its note, and a line below says what the rings are',
      got.names.join() === ringed.heads.filter(inside).map(h => h.name).concat(more.filter(inside).map(h => h.name)).join() && got.key.startsWith('Rings:')
      && (lost.length ? got.key.includes(`No ring for ${lost.join(', ')}:`) : !got.key.includes('No ring')), [got.names, got.key, lost])
    await b.click('#frings')
    const off = await b.eval(`[document.querySelectorAll('#items .rings').length, [...document.querySelectorAll('#items .rings')].filter(e => e.getClientRects().length).length, [...document.querySelectorAll('#items > li')].length]`)
    await b.click('#frings')
    const on = await b.eval(`[...document.querySelectorAll('#items .rings')].filter(e => e.getClientRects().length).length`)
    check('list: the rings can be taken away and put back, and the list stays as it is', off[0] > 0 && off[1] === 0 && on === off[0] && off[2] === Math.min(200, rv.items.length), [off, on])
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
  await allPlaces()
  await b.until(q(li), 'the list after loading the page again', 30)
  let s = await state()
  check('verdict: every place has Right and Wrong, and none is given yet', await b.eval(`[...document.querySelectorAll('#items > li')].every(li => li.querySelectorAll('button[data-v][aria-pressed]').length === 2 && li.querySelector('input[data-note]'))`)
    && s.ok === 'false' && s.wrong === 'false' && !s.back && s.count === `0 of ${n} have your verdict.`, s)
  check('verdict: it is said near the list that a verdict stays with its bar', (await text('#review')).includes('A verdict stays with its bar or text line when the job runs again.'))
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
  await allPlaces()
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
  const rows = await b.eval(`[...document.querySelectorAll('#fixlist li')].map(li => [li.querySelector('strong').textContent, li.querySelector('code').textContent, li.querySelector('button[data-unfix]').dataset.unfix, li.querySelector('.muted').textContent])`)
  check('by hand: both bars are listed with a way to remove each', !await b.eval(`${q('#byhand')}.hidden`) && rows.length === 2 && rows.some(r => r[0].startsWith(`Bar ${bar.bar}, `) && r[1] === line && r[2] === key && r[3] === 'Not in the score yet.'), rows)
  if (await b.eval(`!!${q('#fixlist button[data-score]')}`)) {          // the page was loaded again since, so the score view is closed: this opens it
    const closed = await b.eval(`${q('#scoreopen')}.getAttribute('aria-expanded') === 'false' && !${q('#vrv svg')}`)
    await press(`#fixlist button[data-score="${key}"]`)
    await b.until(`document.activeElement === ${q(`#vrv .vm[data-id="${bar.id}"]`)}`, 'the bar in the score', 90)
    check('by hand: "Show in score" on a saved bar opens the score and shows the bar as it was read; no bar is marked as written by hand yet', closed && await b.eval(`!${q('#vrv .vm.hand')}
      && ${q('#scoreopen')}.getAttribute('aria-expanded') === 'true' && document.querySelectorAll('#vrv .hl').length === 1 && document.querySelectorAll('#fixlist button[data-score]').length === 2`), closed)
  }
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
  check('list: built again, it still shows all places, as the box was unticked', await b.eval(`!${q('#fdoubt')}.checked && document.querySelectorAll('#items > li').length === ${Math.min(200, rv.items.length)}`))
  check('by hand: after "Run again" the bar is in the score and no longer in the list', rv.summary.fixed_by_hand === 1 && !rv.items.some(i => isBarOfPart(i) && `${i.part}:${i.bar}` === w.key)
    && await b.eval(`!${q(`#items form[data-key="${w.key}"]`)}`) && (await text('#fixlist')).includes('In the score.') && (await text('#fixsay')) === 'The score was built with this bar.', [rv.summary.fixed_by_hand, await text('#fixlist'), await text('#fixsay')])
  if (await b.eval(`${q('#scoreopen')}.getAttribute('aria-expanded') === 'true'`)) {
    const hand = `#vrv .vm.hand[data-key="${w.key}"]`
    await b.until(q(hand), 'the score drawn again, with the bar written by hand', 60)
    const xml = await b.eval(`fetch('/v1/jobs/${id}/score.musicxml').then(r => r.text()).then(t => [...new DOMParser().parseFromString(t, 'application/xml').querySelectorAll('score-partwise > part')].map(p => Math.max(1, ...[...p.querySelectorAll('attributes > staves')].map(e => +e.textContent))))`)
    const sheets = await allSheets(), at = placed(sheets, [{ hand: w.key, kind: 'bar', part: w.bar.part, bar: w.bar.bar, reasons: [] }], xml)
    const m = sheets.flatMap(s => s.marks).filter(x => x.key === w.key)
    check('by hand: after the run the score view shows the new score, and the bar is marked "by hand" on its staff', m.length === 1 && m[0].cls === 'hand' && m[0].label.includes('written by hand') && !at.off.length && at.seen.has(w.key)
      && sheets.flatMap(s => s.badges).filter(t => t === 'by hand').length === 1 && (await text('#scorekey')).includes('written by hand') && m[0].dash === 'none', [m, at.off])
    await b.until(q(hand), 'the sheet with the bar', 5).catch(() => press(`#fixlist button[data-score="${w.key}"]`))
    await b.until(q(hand), 'the sheet with the bar')
    await still()
    await b.click(hand)
    await b.until(`document.activeElement === ${q(`#fixlist button[data-score="${w.key}"]`)}`, 'a click on the bar written by hand')
    await press(`#fixlist button[data-score="${w.key}"]`)
    await b.until(`document.activeElement === ${q(hand)} && ${q('#vrv .hl')}`, 'the way back into the score')
    check('by hand: a click on that bar leads to its line among the bars written by hand, and "Show in score" back', true)
    await shot('score-by-hand', false)
  }
  check('by hand: the result says how many bars were written out', (await text('#result')).includes('1 bar was written out by hand. It is not in the list below.'), await text('#result .facts'))
}

async function removeByHand(w, built) {
  await press(`#fixlist button[data-unfix="${w.key}"]`)
  await b.until(`!${q('#fixlist li')}`, 'the bar to be removed')
  const said = await text('#fixsay')
  check('by hand: Remove empties the option, and it says what to do now', JSON.stringify((await w.options()).fixes) === '{}' && said.includes('is removed.')
    && said.endsWith(built ? 'Press “Run again” at the top of the page.' : 'No bar is written out by hand now.') && await active() === 'fixtop', [await w.options(), said, await active()])
}

// ---- the score, drawn in the browser by the Verovio toolkit -----------------------
const QUIET = ['vote.unverified', 'vote.single_reading', 'e11.unsure', 'vote.two_readers_agree', 'vote.readers_agree', 'vote.readers_open', 'vote.strong']
const inDoubt = (i) => i.reasons.some(r => !QUIET.includes(r.code))
const strength = (i) => i.risk == null ? +inDoubt(i) : i.risk < 0.3 ? 1 : i.risk < 0.6 ? 2 : 3
const scorable = (i) => Number.isInteger(i.bar) && (i.kind === 'bar' || (i.kind === 'lyric_line' && /^P\d+$/.test(i.part || '') && Number.isInteger(i.verse)))
const atBarline = (i) => i.reasons.some(r => r.code.startsWith('attr.barline'))
const around = (l) => [Math.min(...l.map(r => r[0])), Math.min(...l.map(r => r[1])), Math.max(...l.map(r => r[2])), Math.max(...l.map(r => r[3]))]
const still = () => b.until(`new Promise(r => { const y = scrollY; setTimeout(() => r(scrollY === y), 200) })`, 'the page to stand still')

// The sheet of the drawing that is on screen, measured there: every bar with the boxes of
// its staffs (around the five lines of each) and of its words, and the marks with theirs.
const sheetNow = () => b.eval(`(() => {
  const box = ${q('#vrv')}, rect = e => { const r = e.getBoundingClientRect(); return [r.left, r.top, r.right, r.bottom].map(n => Math.round(n * 10) / 10) }
  const around = l => [Math.min(...l.map(r => r[0])), Math.min(...l.map(r => r[1])), Math.max(...l.map(r => r[2])), Math.max(...l.map(r => r[3]))]
  const nav = !${q('#scorenav')}.hidden
  return { sheet: nav ? ${q('#spage')}.textContent : '', next: nav && !${q('#snext')}.disabled, systems: box.querySelectorAll('g.system').length, focus: document.activeElement.id,
    bars: [...box.querySelectorAll('g.measure')].map(m => { const staffs = [...m.querySelectorAll(':scope > g.staff')]
      return { staffs: staffs.map(g => around([...g.querySelectorAll(':scope > path')].map(rect))), end: around([...m.querySelectorAll(':scope > g.barLine path')].map(rect)), // the place of a syllable is its text: the dash after it can run on past the end of a short last system
        words: [...m.querySelectorAll('g.verse')].map(g => [staffs.indexOf(g.closest('g.staff')), +g.dataset.n, rect(g.querySelector('text') || g)]) } }),
    marks: [...box.querySelectorAll('.vm')].map(e => ({ id: e.dataset.id || '', key: e.dataset.key || '', cls: e.getAttribute('class').replace('vm ', ''), tab: e.getAttribute('tabindex'), role: e.getAttribute('role'),
      label: e.getAttribute('aria-label') || '', box: rect(e), width: parseFloat(getComputedStyle(e).strokeWidth), dash: getComputedStyle(e).strokeDasharray })),
    badges: [...box.querySelectorAll('.marks text')].map(t => t.textContent) }
})()`)

/** Every sheet of the drawing, from the first to the last, turned with the keyboard. */
async function allSheets() {
  const turn = async (sel, what) => { const was = await text('#spage'); await press(sel); await b.until(`${q('#spage')}.textContent !== ${JSON.stringify(was)}`, what) }
  while (await b.eval(`!${q('#scorenav')}.hidden && !${q('#sprev')}.disabled`)) await turn('#sprev', 'the sheet before')
  const sheets = []
  for (;;) {
    sheets.push(await sheetNow())
    if (!sheets.at(-1).next) return sheets
    await turn('#snext', 'the next sheet')
  }
}

// Where the marks of these places should be, found without what the page itself goes by:
// the bars are counted through the sheets, the staffs of a part by their place in the bar.
// Returns the places whose mark is missing or elsewhere, and the places that have one.
// A bar written by hand is asked for as { hand: 'P2:5', kind: 'bar', part, bar }.
function placed(sheets, items, staves) {
  const off = [], seen = new Set(), from = staves.map((_, p) => staves.slice(0, p).reduce((a, n) => a + n, 0))
  let before = 0
  for (const s of sheets) {
    for (const i of items) {
      const mine = s.marks.filter(m => i.hand ? m.key === i.hand : m.id === i.id), p = i.part ? +i.part.slice(1) - 1 : -1
      const staffsOf = (bar) => p < 0 ? bar.staffs : bar.staffs.slice(from[p], from[p] + staves[p])
      if (i.kind === 'lyric_line') {
        let words = 0
        s.bars.forEach((bar, k) => {
          if (before + k + 1 < i.bar || before + k + 1 > (i.last_bar ?? i.bar)) return
          for (const [staff, verse, r] of bar.words) {
            if (verse !== i.verse || staff < from[p] || staff >= from[p] + staves[p]) continue
            words++
            const x = (r[0] + r[2]) / 2, y = (r[1] + r[3]) / 2
            if (!mine.some(m => x > m.box[0] && x < m.box[2] && y > m.box[1] && y < m.box[3])) off.push([i.id, 'a syllable of bar ' + (before + k + 1) + ' is outside the mark'])
          }
        })
        if (!words && mine.length) off.push([i.id, 'a mark on a sheet without its words'])
        if (words && mine.length) seen.add(i.id)
        continue
      }
      const bar = s.bars[i.bar - 1 - before]
      if (!bar) { if (mine.length) off.push([i.hand || i.id, 'a mark on a sheet without its bar']); continue }
      if (mine.length !== 1) { off.push([i.hand || i.id, mine.length + ' marks']); continue }
      const m = mine[0].box, t = around(staffsOf(bar)), others = p < 0 ? [] : bar.staffs.filter(o => !staffsOf(bar).includes(o))
      // a mark of a barline is around the barline at the end of the bar (the signs of the next bar may follow it on the staff)
      const ok = m[1] < t[1] && m[3] > t[3] && others.every(o => o[3] < m[1] || o[1] > m[3])
        && (p < 0 && atBarline(i) ? m[0] < bar.end[0] && m[2] > bar.end[2] && m[2] - m[0] < bar.end[2] - bar.end[0] + 40 && m[0] > t[0] + 5 : m[0] >= t[0] - 1 && m[2] <= t[2] + 1 && m[2] - m[0] > (t[2] - t[0]) * 0.8)
      if (ok) seen.add(i.hand || i.id); else off.push([i.hand || i.id, { mark: m, staffs: t }])
    }
    before += s.bars.length
  }
  return { off, seen, bars: before }
}

async function scoreView(id) {
  const rv = await b.eval(`fetch('/v1/jobs/${id}/review.json').then(r => r.json())`)
  const xml = await b.eval(`fetch('/v1/jobs/${id}/score.musicxml').then(r => r.text()).then(t => { const d = new DOMParser().parseFromString(t, 'application/xml')
    return { bars: d.querySelectorAll('score-partwise > part:first-of-type > measure').length, staves: [...d.querySelectorAll('score-partwise > part')].map(p => Math.max(1, ...[...p.querySelectorAll('attributes > staves')].map(e => +e.textContent))) } })`)
  const items = rv.items.filter(scorable), listed = rv.items.slice(0, 200).filter(scorable)
  const installed = await b.eval(`info.score_view`)
  // ---- an installation without the toolkit says how to get it, and offers nothing
  await b.eval(`(info.score_view = null, route(), true)`)
  await b.until(`${q('#items > li')} && !${q('#score')}.hidden && !${q('#scoreoff')}.hidden`, 'the job page of an installation without the score view', 30)
  check('score: without the toolkit one sentence says how to get it, and nothing is offered', (await text('#scoreoff')).includes('make verovio') && (await text('#scoreoff')).split('. ').length === 1
    && await b.eval(`!${q('#scoreopen')}.getClientRects().length && !${q('#items button[data-score]')}`), await text('#scoreoff'))
  if (!installed) return note('this service has no score view (make verovio): the rest of it is not walked')
  await b.eval(`(info.score_view = ${JSON.stringify(installed)}, route(), true)`)
  await b.until(`${q('#items button[data-score]')} && ${q('#scoreoff')}.hidden && ${q('#scoreopen')}.getClientRects().length`, 'the job page with the score view', 30)
  await allPlaces()
  check('score: the toolkit is not fetched before the view is opened', await b.eval(`typeof verovio === 'undefined'`) && !b.requests.some(r => r.url.includes('/vendor/')))
  check(`score: each of the ${listed.length} bars and lines of words in the list has "Show in score"`, await b.eval(`[...document.querySelectorAll('#items button[data-score]')].map(x => x.dataset.score).join()`) === listed.map(i => i.id).join())
  // ---- the toolkit cannot be fetched: it is said, and the button stays to try again
  await b.send('Network.setBlockedURLs', { urls: ['*/vendor/*'] })
  await press('#scoreopen')
  await b.until(`${q('#scoresay')}.classList.contains('bad')`, 'an answer to a score view that does not load', 30)
  check('score: a toolkit that does not load is said in plain words, and the button stays', (await text('#scoresay')) === 'The score view could not be loaded. Try again in a moment.'
    && await b.eval(`${q('#scoreopen')}.getAttribute('aria-expanded') === 'false' && ${q('#scorebox')}.hidden`) && await active() === 'scoreopen', [await text('#scoresay'), await active()])
  await b.send('Network.setBlockedURLs', { urls: [] })
  // ---- opened with the keyboard
  await b.eval(`(window.__says = [], new MutationObserver(() => window.__says.push(${q('#scoresay')}.textContent)).observe(${q('#scoresay')}, { childList: true, characterData: true, subtree: true }), true)`)
  await press('#scoreopen')
  await b.until(`${q('#vrv svg')} && /bar/.test(${q('#scoresay')}.textContent)`, 'the score', 90)
  const says = await b.eval(`window.__says`)
  check('score: opened with the keyboard, it says that it loads, then how many bars there are', says.includes('Loading the score view …') && says.includes('Drawing the score …') && says.at(-1) === `${xml.bars} bars.`
    && await b.eval(`${q('#scoreopen')}.getAttribute('aria-expanded') === 'true' && ${q('#scoreopen')}.textContent === 'Hide the score'`) && await active() === 'scoreopen', says)
  const outside = b.requests.filter(r => !r.url.startsWith(URL_ + '/') && !/^(data|about|blob):/.test(r.url)).map(r => r.url)
  check('score: the toolkit was fetched once, and everything comes from the service itself', b.requests.filter(r => r.url.includes('/vendor/')).length === 1 && !outside.length, outside)
  // ---- the bars and the marks
  const desk = await allSheets(), at = placed(desk, items, xml.staves)
  const markedIds = (sheets) => [...new Set(sheets.flatMap(s => s.marks.map(m => m.id)))].sort().join()
  const wordless = items.filter(i => i.kind === 'lyric_line' && !at.seen.has(i.id) && !at.off.some(o => o[0] === i.id))       // a line none of whose syllables is in the score
  const want = items.filter(i => !wordless.includes(i))
  check(`score: the ${xml.bars} bars of score.musicxml are drawn, on ${desk.length} sheet(s)`, at.bars === xml.bars && xml.bars > 0, at.bars)
  check(`score: the marked places are the ${want.length} bars and lines of words of the list`, markedIds(desk) === want.map(i => i.id).sort().join() && want.length > 0 && wordless.length < items.length / 2, [markedIds(desk), wordless.map(i => i.id)])
  check('score: every mark is on its own bar and staff, a barline at the end of its bar, a line of words on its verse', !at.off.length && at.seen.size === want.length, at.off.slice(0, 4))
  const marks = desk.flatMap(s => s.marks), byId = Object.fromEntries(marks.filter(m => m.tab !== null).map(m => [m.id, m]))
  const wide = [0, 1, 2, 3].map(n => marks.filter(m => m.cls === 'l' + n).map(m => m.width)), levels = [0, 1, 2, 3].filter(n => wide[n].length)
  check(`score: more doubt is a thicker and more solid line (levels ${levels.join(', ')} of 0 to 3)`, want.every(i => byId[i.id] && byId[i.id].cls === 'l' + strength(i))
    && levels.every((n, k) => new Set(wide[n]).size === 1 && (k === 0 || wide[n][0] > wide[levels[k - 1]][0]))
    && marks.every(m => (m.cls === 'l3') === (m.dash === 'none')), [levels.map(n => wide[n][0]), want.filter(i => !byId[i.id] || byId[i.id].cls !== 'l' + strength(i)).map(i => i.id).slice(0, 5)])
  const badges = want.filter(i => i.kind === 'bar' && strength(i)).map(i => '!'.repeat(strength(i))).sort().join()
  const legend = await b.eval(`[...document.querySelectorAll('#scorekey li')].map(li => li.textContent)`)
  check('score: and more "!" on it, with a legend that says so', desk.flatMap(s => s.badges).sort().join() === badges && legend.length === new Set(want.map(strength)).size
    && [...new Set(want.map(strength))].every(n => legend.some(l => n ? l.startsWith('!'.repeat(n) + ' ') : l.startsWith('in the list'))), [badges, legend])
  check('score: every mark is a button with a name, and one of them is the stop for Tab', desk.every(s => s.marks.filter(m => m.tab === '0').length === 1)
    && Object.values(byId).every(m => m.role === 'button' && m.label.endsWith('Go to it in the list.')) && want.every(i => byId[i.id] && byId[i.id].label.startsWith(i.kind === 'bar' ? `Bar ${i.bar}` : `Words, verse ${i.verse}, bar`)), Object.values(byId).slice(0, 2))
  await shot('score')
  // ---- list -> score -> list, with the keyboard; then a click on the mark
  const top = listed.find(i => i.kind === 'bar' && i.part) || listed[0], mk = (i) => `#vrv .vm[data-id="${i.id}"]`, btn = (i) => `#it-${i.id} button[data-score]`
  const inView = (sel) => b.until(`(r => r.top >= 0 && r.bottom <= innerHeight)(${q(sel)}.getBoundingClientRect())`, sel + ' scrolled into view')
  await press(btn(top))
  await b.until(`document.activeElement === ${q(mk(top))}`, 'the focus on the mark of the bar')
  await inView(mk(top))
  const frame = await b.eval(`(r => [...document.querySelectorAll('#vrv .hl')].map(h => { const x = h.getBoundingClientRect(); return Math.abs(x.left - r.left) + Math.abs(x.top - r.top) + Math.abs(x.right - r.right) + Math.abs(x.bottom - r.bottom) }))(${q(mk(top))}.getBoundingClientRect())`)
  check('list -> score: "Show in score" frames the bar and puts the focus on its mark', frame.length === 1 && frame[0] < 2 && await b.eval(`${q('#it-' + top.id)}.classList.contains('sel') && ${q(mk(top))}.getAttribute('tabindex') === '0'`), frame)
  await shot('score-bar', false)
  await b.key('Enter')
  await b.until(`document.activeElement === ${q(btn(top))}`, 'the focus back on the item')
  await inView(btn(top))
  check('score -> list: Enter on the mark leads back to its item', true)
  const second = listed.find(i => i.kind === 'bar' && i.part && i !== top)
  if (second) {
    await press(btn(second))          // turns to its sheet, if there are several
    await b.until(`document.activeElement === ${q(mk(second))}`, 'the mark of another bar')
    await b.eval(`(document.activeElement.blur(), true)`)
    await still()
    await b.click(mk(second))
    await b.until(`document.activeElement === ${q(btn(second))} && ${q('#it-' + second.id)}.classList.contains('sel')`, 'a click on a marked bar')
    check('score -> list: a click on a marked bar leads to its item', true)
  }
  for (const [what, it] of [['a line of words', listed.find(i => i.kind === 'lyric_line' && want.includes(i))], ['a barline', listed.find(i => i.kind === 'bar' && !i.part)]]) {
    if (!it) continue
    await press(btn(it))
    await b.until(`document.activeElement === ${q(mk(it))}`, 'the mark of ' + what)
    check(`list -> score: ${what} of the list is shown too`, await b.eval(`document.querySelectorAll('#vrv .hl').length`) === marks.filter(m => m.id === it.id).length || desk.length > 1)
  }
  // ---- one stop for Tab, the arrow keys from mark to mark
  await b.eval(`(${q('#scoreopen')}.focus(), true)`)
  for (let n = 0; n < 4 && !await b.eval(`${q('#vrv')}.contains(document.activeElement)`); n++) await b.key('Tab')
  const order = await b.eval(`[...document.querySelectorAll('#vrv .vm[tabindex]')].map(e => e.dataset.id)`), stop = await b.eval(`document.activeElement.dataset.id || ''`)
  await b.key(order.indexOf(stop) < order.length - 1 ? 'ArrowRight' : 'ArrowLeft')
  const moved = await b.eval(`document.activeElement.dataset.id || ''`)
  // no browser draws an outline around a shape of an SVG, so the mark with the focus has a line of its own
  const ring = await b.eval(`(s => [parseFloat(s.strokeWidth), s.strokeDasharray, s.stroke])(getComputedStyle(document.activeElement))`)
  await b.key('Tab')
  const plain = await b.eval(`getComputedStyle(${q(`#vrv .vm[data-id="${moved}"]`)}).stroke`)
  check('score: Tab stops once in the score, the arrow keys go from mark to mark, and the mark with the focus shows it', order.includes(stop) && Math.abs(order.indexOf(moved) - order.indexOf(stop)) === 1
    && ring[0] === 5 && ring[1] === 'none' && ring[2] !== plain
    && await b.eval(`!${q('#vrv')}.contains(document.activeElement) && document.querySelectorAll('#vrv .vm[tabindex="0"]').length === 1`), [stop, moved, ring, plain])
  // ---- a long score comes on several sheets: made so here with a low sheet
  const relay = async (sheet) => { await b.eval(`(SHEET = ${sheet}, V.sc.drawn = '', true)`); await press('#scoreopen'); await press('#scoreopen') }
  const height = await b.eval(`${q('#vrv')}.getBoundingClientRect().height`)
  if (desk.length === 1 && desk[0].systems > 1) {
    await relay(Math.max(200, Math.round(height / 2.5)))
    await b.until(`!${q('#scorenav')}.hidden && ${q('#vrv svg')}`, 'the score on several sheets', 30)
    const many = await allSheets(), at2 = placed(many, items, xml.staves)
    check(`score: on ${many.length} sheets the bars and the marks are the same, each mark on its bar`, many.length > 1 && at2.bars === xml.bars && markedIds(many) === markedIds(desk) && !at2.off.length
      && many.at(-1).sheet === `Sheet ${many.length} of ${many.length}` && many.at(-1).focus === 'sprev', [many.map(s => s.bars.length), at2.off.slice(0, 3), many.at(-1).focus])
    const bars = listed.filter(i => i.kind === 'bar' && i.part), low = bars.reduce((a, i) => i.bar < a.bar ? i : a), high = bars.reduce((a, i) => i.bar > a.bar ? i : a)
    await press(btn(low))
    await b.until(`document.activeElement === ${q(mk(low))}`, 'the mark of the first bar of the list')
    const sheetLow = await text('#spage')
    await press(btn(high))
    await b.until(`document.activeElement === ${q(mk(high))}`, 'the mark of the last bar of the list')
    check('list -> score: "Show in score" turns to the sheet of the bar', sheetLow === `Sheet 1 of ${many.length}` && (await text('#spage')) === `Sheet ${many.length} of ${many.length}`, [low.bar, sheetLow, high.bar, await text('#spage')])
    await relay(5000)
    await b.until(`${q('#scorenav')}.hidden && ${q('#vrv svg')}`, 'the score on one sheet again', 30)
  }
  // ---- phone width: laid out again, the place that was shown is still shown; dark colours
  await press(btn(top))
  await b.until(`document.activeElement === ${q(mk(top))}`, 'the focus on the mark of the bar')
  const widthOf = `+${q('#vrv svg')}.getAttribute('viewBox').split(' ')[2]`, wide0 = await b.eval(widthOf)
  const colours = () => b.eval(`(() => { const lum = c => { const [r, g, bl] = c.match(/[\\d.]+/g).map(Number); return (0.2126 * r + 0.7152 * g + 0.0722 * bl) / 255 }
    const ink = getComputedStyle(${q('#vrv g.staff')}), mark = ${q('#vrv .vm.l1, #vrv .vm.l2, #vrv .vm.l3')} || ${q('#vrv .vm')}
    return { fill: lum(ink.fill), line: lum(getComputedStyle(${q('#vrv g.staff > path')}).stroke), paper: lum(getComputedStyle(${q('#vrv')}).backgroundColor), mark: lum(getComputedStyle(mark).stroke), opacity: +ink.fillOpacity } })()`)
  const light = await colours()
  await b.viewport(390, 800, { mobile: true, scale: 2 })
  await b.until(`${widthOf} < 400`, 'the score laid out again for the phone', 30)
  check('score at phone width: the bar that was shown keeps its frame and the focus', await b.eval(`document.activeElement === ${q(mk(top))} && document.querySelectorAll('#vrv .hl').length === 1`), await active())
  const phone = await allSheets(), at3 = placed(phone, items, xml.staves)
  const fit = await b.eval(`({ doc: document.documentElement.scrollWidth, win: innerWidth, right: ${q('#vrv svg')}.getBoundingClientRect().right })`)
  check('score at phone width: it is laid out again for the width, with the same bars and marks', wide0 > 600 && fit.doc <= fit.win && fit.right <= fit.win && at3.bars === xml.bars && markedIds(phone) === markedIds(desk) && !at3.off.length
    && phone.reduce((n, s) => n + s.systems, 0) > desk.reduce((n, s) => n + s.systems, 0), [fit, at3.bars, at3.off.slice(0, 3)])
  await b.eval(`(${q('#score')}.scrollIntoView(), true)`)
  await shot('score-phone', false)
  await b.scheme('dark')
  await sleep(200)
  const dark = await colours()
  await shot('score-phone-dark', false)
  await b.scheme('light')
  await sleep(200)
  check('score: the notes are dark on light, and light on dark in the dark colours; the marks stand out in both', light.fill < 0.2 && light.line < 0.2 && light.paper > 0.85 && light.paper - light.mark > 0.4 && light.opacity === 1
    && dark.fill > 0.75 && dark.line > 0.75 && dark.paper < 0.15 && dark.mark - dark.paper > 0.3, { light, dark })
  await b.viewport(1100, 900)
  await b.until(`${widthOf} > 600`, 'the score laid out again for the wide window', 30)
  check('score: back at the wide window it is laid out as before', await b.eval(widthOf) === wide0 && (await sheetNow()).marks.length === desk[0].marks.length, await b.eval(widthOf))
}

async function narrowAndDark(name) {
  await b.viewport(390, 800, { mobile: true, scale: 2 })
  await sleep(400)
  const w = await b.eval(`({ doc: document.documentElement.scrollWidth, win: innerWidth,
    out: [...document.querySelectorAll('button, input, select, a, img, .sheet, .card, li, .vrv, .vrv > svg')].filter(e => e.getClientRects().length && e.getBoundingClientRect().right > innerWidth + 1).map(e => e.tagName + '#' + e.id).slice(0, 5) })`)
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
  const links = await b.eval(`Promise.all([...document.querySelectorAll('#result a')].map(async a => { const r = await fetch(a.href); return [a.dataset.file, r.status, r.headers.get('content-type'), (await r.arrayBuffer()).byteLength,
    a.textContent, a.getAttribute('href'), r.headers.get('content-disposition') || '', a.target] }))`)
  const job0 = await b.eval(`fetch('/v1/jobs/${id}').then(r => r.json())`), score = await b.eval(`fetch('/v1/jobs/${id}/score.json').then(r => r.json())`)
  const wanted = ['score.pdf', 'score.ly', 'score.musicxml', 'result.zip'].concat(score.voices_ly && score.voices_ly.written ? ['voices.ly', 'voices.pdf'] : [], job0.outputs.filter(f => /^piece-\d+\./.test(f)))
  check(`result: the ${wanted.length} files of the score are linked by their names`, wanted.every(n => links.some(l => l[0] === n)), [wanted, links.map(l => l[0])])
  check(`result: each of the ${links.length} links can be fetched`, links.every(l => l[1] === 200 && l[3] > 100), links.filter(l => l[1] !== 200))
  // a PDF has two links, to look at it and to save it; every other file is its name, and is saved
  const pdfs = wanted.filter(n => n.endsWith('.pdf')), others = links.filter(l => !l[0].endsWith('.pdf'))
  const view = (n) => links.filter(l => l[0] === n && l[4] === 'View'), save = (n) => links.filter(l => l[0] === n && l[4] === 'Download')
  check(`pdf: each of the ${pdfs.length} PDFs has "View" (a new tab, ?view=1) and "Download"`, pdfs.length > 0 && pdfs.every(n => links.filter(l => l[0] === n).length === 2
    && view(n).length === 1 && view(n)[0][5] === `/v1/jobs/${id}/${n}?view=1` && view(n)[0][7] === '_blank'
    && save(n).length === 1 && save(n)[0][5] === `/v1/jobs/${id}/${n}` && save(n)[0][7] === ''), links.filter(l => l[0].endsWith('.pdf')))
  check('pdf: "View" is answered with inline, "Download" with attachment, both with the PDF', pdfs.every(n => view(n)[0][6] === `inline; filename="${n}"` && save(n)[0][6] === `attachment; filename="${n}"`
    && view(n)[0][2] === 'application/pdf' && view(n)[0][3] === save(n)[0][3]), links.filter(l => l[0].endsWith('.pdf')).map(l => [l[4], l[6], l[2], l[3]]))
  check('result: every other file is linked by its name and is a download', others.every(l => l[4] === l[0] && l[7] === '' && (l[0].endsWith('.json') ? l[6] === '' : l[6] === `attachment; filename="${l[0]}"`)), others.map(l => [l[0], l[4], l[6]]))
  const rv0 = await b.eval(`fetch('/v1/jobs/${id}/review.json').then(r => r.json())`), sum = rv0.summary, res = await text('#result')
  check('result: the summary sentence is shown', /\d+ bars in \d+ part/.test(res) && res.includes(sum.sentence))
  check('result: it says what is known of the words, of the second reader, and what was not read', (!sum.lyrics.lines || res.includes(`Words: ${sum.lyrics.lines} line`) && res.includes(`${sum.lyrics.lines_listed} of the lines`))
    && res.includes(sum.confirmed_by_second_reader ? `A second reader has the same notes in ${sum.confirmed_by_second_reader} of the ${sum.staff_bars} bars`
      : sum.confirmed_by_readers != null ? `Four more readers read every bar. In ${sum.confirmed_by_readers} of the ${sum.staff_bars} bars` : 'No bar was confirmed by a second reader.')
    && res.includes(`Not read at all: ${sum.not_read.join(', ')}.`), await text('#result .facts'))
  const lay = await found(id)
  await shot('job')
  await reviewList(id, lay)
  await scoreView(id)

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
      check('by hand: while it runs, the score view keeps the old score, greyed and off', await b.eval(`${q('#score')}.inert && !!${q('#vrv svg')} && ${q('#scoreopen')}.getAttribute('aria-expanded') === 'true'`))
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
  // and the score view, kept from loading once
  const expected = /status of (401|409|415)|status of 404 .*\/v1\/jobs\/\d+$|ERR_BLOCKED_BY_CLIENT .*\/vendor\//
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
