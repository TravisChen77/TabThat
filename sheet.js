// Sheet music shares the editable performance and the original recording clock.
// Only the engraved score is quantized. Clock anchors use the original attacks.
const paper = $('paper')
const notation = $('notation')
const sheetCursor = document.createElement('div')
sheetCursor.className = 'cursor'
let sheetView = false, sheetRequest, sheetWidth = 0, sheetRows = [], written = new Map()

function beatOptions() {
  const count = Number($('meter').value.split('/')[0])
  $('first-beat').replaceChildren(...Array.from({length:count}, (_,i) => new Option(i+1,i)))
}

function resetSheet() {
  // Pick a plausible quarter-note pulse from the median gap between attacks.
  const gaps = []
  let last = -Infinity
  for (const n of notes) {
    const gap = n.start - last
    if (Math.round(n.start*1e6) - Math.round(last*1e6) <= strumMicroseconds) continue
    if (gap >= .11 && gap <= 1.5) gaps.push(gap)
    last = n.start
  }
  const initial = gaps.slice(0,12).sort((a,b)=>a-b)
  let bpm = 60/(initial[Math.floor(initial.length/2)] || .5)
  while (bpm > 165) bpm /= 2
  while (bpm < 75) bpm *= 2
  $('tempo').value = Math.round(bpm)
  $('meter').value = '4/4'
  beatOptions()
  notation.scrollTop = 0
}

function sheetSettings() {
  if (!$('tempo').checkValidity()) throw Error('Enter a tempo from 40 to 240 BPM in Sheet music.')
  return '&' + new URLSearchParams({bpm:$('tempo').value, meter:$('meter').value,
    pickup:$('first-beat').value})
}

function changeView(show) {
  sheetView = show
  $('music-view').setAttribute('aria-pressed',show)
  $('tab-view').setAttribute('aria-pressed',!show)
  $('rhythm').hidden = notation.hidden = !show
  tab.hidden = show
  if (show) drawSheet()
  else {
    sheetRequest?.abort()
    clearSheet()
    drawScore(scoreColumns)
  }
}
$('tab-view').onclick = () => changeView(false)
$('music-view').onclick = () => changeView(true)
$('meter').onchange = () => {beatOptions(); drawSheet()}
$('tempo').onchange = $('first-beat').onchange = () => drawSheet()
$('print-sheet').onclick = () => {pauseTransport(); window.print()}

function showSystem(row) {
  if (row.top < notation.scrollTop || row.top + row.height > notation.scrollTop + notation.clientHeight)
    notation.scrollTop = Math.max(0,row.top - 18)
}
function selectWrittenNote(note, reveal) {
  if (!sheetView) return
  for (const [n,parts] of written) for (const part of parts) {
    part.el.classList.toggle('selected',n===note)
    part.el.setAttribute('aria-pressed',n===note)
  }
  const first = written.get(note)?.[0]
  if (first && reveal) showSystem(first.row)
}
function moveSheetHead(t) {
  if (!sheetRows.length) return
  const row = sheetRows.find(r=>r.end>t) || sheetRows.at(-1)
  sheetCursor.style.top = row.top+'px'
  sheetCursor.style.height = row.height+'px'
  sheetCursor.style.left = interpolate(t,row.times,row.xs)+'px'
  if ($('follow').getAttribute('aria-pressed')==='true') showSystem(row)
  for (const [n,parts] of written) for (const part of parts)
    part.el.classList.toggle('sounding',t>=n.start && t<n.end)
}

function bindSheet() {
  const bounds = paper.getBoundingClientRect()
  for (const system of paper.querySelectorAll('g.system')) {
    const box = system.getBoundingClientRect()
    const staff = system.querySelector('g.staff > path').getBoundingClientRect()
    const row = {top:Math.max(0,staff.top-bounds.top-28), height:96, times:[], xs:[]}
    const anchors = new Map()
    for (const el of system.querySelectorAll('g.note[id^="tt"]')) {
      const [index,fragment] = el.id.slice(2).split('-').map(Number)
      const n = notes[index]
      if (!n) continue
      const head = el.querySelector('.notehead').getBoundingClientRect()
      if (fragment===0 && !anchors.has(n.column))
        anchors.set(n.column,head.left-bounds.left+head.width/2)
      if (!written.has(n)) written.set(n,[])
      written.get(n).push({el,row})
      el.classList.toggle('low',needsReview(n))
      el.setAttribute('role','button')
      el.setAttribute('tabindex',fragment ? '-1' : '0')
      el.setAttribute('aria-label',noteName(n.pitch)+' · '+buttons.get(n).title)
      el.onclick = e => { e.stopPropagation(); select(n,true) }
      el.onkeydown = e => { if (e.key==='Enter') {e.preventDefault(); select(n,true)} }
    }
    for (const [column,x] of Array.from(anchors).sort((a,b)=>a[0]-b[0])) {
      row.times.push(scoreColumns[column].start)
      row.xs.push(x)
    }
    if (!row.times.length) continue
    row.right = box.right-bounds.left
    sheetRows.push(row)
  }
  for (const [i,row] of sheetRows.entries()) {
    row.end = sheetRows[i+1]?.times[0] ?? clip.duration_s
    row.times.push(row.end)
    row.xs.push(Math.max(row.right,row.xs.at(-1)+1))
  }
  paper.append(sheetCursor)
  paper.onclick = e => {
    if (!sheetRows.length) return
    const box = paper.getBoundingClientRect()
    const distance = r => Math.abs(e.clientY-box.top-r.top-r.height/2)
    const row = sheetRows.reduce((a,b)=>distance(a)<distance(b) ? a:b)
    seekTo(interpolate(e.clientX-box.left,row.xs,row.times))
  }
  sheetCursor.hidden = !sheetRows.length
  selectWrittenNote(current,false)
  moveSheetHead(audio.currentTime)
}

function clearSheet() {
  sheetRows = []
  written.clear()
  paper.replaceChildren()
  paper.onclick = null
  $('print-sheet').disabled = true
}

async function drawSheet() {
  sheetRequest?.abort()
  const request = new AbortController()
  sheetRequest = request
  sheetWidth = notation.clientWidth
  clearSheet()
  status('sheet-status','Writing score…')
  try {
    const width = Math.min(1500,Math.max(240,sheetWidth-20))
    const url = '/export?format=sheet&width='+width+sheetSettings()
    const response = await check(await fetch(url,{method:'POST', signal:request.signal,
      headers:{'Content-Type':'application/json'}, body:JSON.stringify(exportPayload())}))
    const {pages} = await response.json()
    if (request.signal.aborted) return
    // Only the local engraver supplies SVG. It receives validated note fields.
    const parser = new DOMParser()
    paper.replaceChildren(...pages.map(svg=>parser.parseFromString(svg,'image/svg+xml').documentElement))
    status('sheet-status')
    bindSheet()
    $('print-sheet').disabled = false
  } catch (err) {
    if (!request.signal.aborted) status('sheet-status',err.message,true)
  }
}
let resizeSheet
new ResizeObserver(()=>{
  if (!sheetView || !notation.clientWidth || sheetWidth===notation.clientWidth) return
  clearTimeout(resizeSheet)
  resizeSheet = setTimeout(()=>{ if(sheetView) drawSheet() },120)
}).observe(notation)
