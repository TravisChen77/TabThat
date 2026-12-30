// Map times to score space, reserving one readable slot per attack. Interpolate
// between those anchors for both the cursor and the inverse click-to-seek map.
const tab = $('tab')
const cursor = document.createElement('div')
cursor.className = 'cursor'
let scoreRows = [], scoreColumns = [], lastWidth = 0
function tabText(n) {
  switch (n.technique) {
    case 'slide_up': return '/'+n.fret
    case 'slide_down': return '\\'+n.fret
    case 'hammer_on': return 'h'+n.fret
    case 'pull_off': return 'p'+n.fret
    case 'harmonic': return '<'+n.fret+'>'
    case 'bend': return n.fret+'b'+Number((n.fret+n.bend_semitones).toFixed(2))
    default: return String(n.fret)
  }
}
function columnWidth(col) {
  let chars = 2
  for (let s=1;s<=6;s++) if (col[s]) chars = Math.max(chars, tabText(col[s]).length)
  const label = chords.get(col)?.name || ''
  return Math.max(10*chars + 10, label.length*9+18)
}
function interpolate(value, from, to) {
  let i = 1
  while (i < from.length - 1 && from[i] < value) i++
  const frac = (value-from[i-1]) / (from[i]-from[i-1])
  return to[i-1] + Math.max(0,Math.min(1,frac)) * (to[i]-to[i-1])
}
function revealRow(row) {
  const top = row.offsetTop - (row.classList.contains("named") ? 64 : 32)
  if (top < tab.scrollTop || row.offsetTop + row.offsetHeight + 14 > tab.scrollTop + tab.clientHeight)
    tab.scrollTop = Math.max(0, top - 8)
}
function moveHead(t) {
  if (sheetView) return moveSheetHead(t)
  const row = scoreRows.find(r => t < r.end) || scoreRows.at(-1)
  if (!row) return
  if (cursor.parentNode !== row.el) row.el.append(cursor)
  cursor.style.left = row.position(t)+'%'
  if ($('follow').getAttribute('aria-pressed') === 'true') revealRow(row.el)
  for (const [n,button] of buttons)
    button.classList.toggle('sounding',t >= n.start && t < n.end)
}

function drawScore(columns) {
  scoreColumns = columns
  scoreRows = []
  buttons = new Map()
  tab.replaceChildren()
  lastWidth = tab.clientWidth
  const width = Math.max(150,lastWidth-86)
  const seconds = Math.max(2,Math.min(6, Math.floor(width/145)))
  let first = 0
  for (let start=0; start < clip.duration_s;) {
    let end = Math.min(clip.duration_s,start+seconds)
    // Longer symbols such as 12b14 need room, including in fast passages.
    const group = [], centers = []
    let used = 0
    while (first < columns.length && columns[first].start < end) {
      const col = columns[first]
      const slot = columnWidth(col)
      if (used + slot > width && group.length) {
        end = (group.at(-1).start + col.start)/2
        break
      }
      group.push(col)
      centers.push(used+slot/2)
      used += slot
      first++
    }
    const el = document.createElement('div')
    el.className = 'staff'
    if (group.some(col=>chords.get(col)?.name)) el.classList.add('named')
    tab.append(el)
    const times = group.map(c=>c.start)
    const xs = times.map((t,i)=>100*(centers[i]+(width-used)*(t-start)/(end-start))/width)
    if (times[0] !== start) {times.unshift(start); xs.unshift(0)}
    times.push(end)
    xs.push(100)
    const position = t => interpolate(t,times,xs)
    scoreRows.push({el,position,end})
    el.onclick = e => {
      const bounds = el.getBoundingClientRect()
      seekTo(interpolate((e.clientX-bounds.left)*100/bounds.width,xs,times))
    }

    for (let i=0;i<6;i++) {
      const line = document.createElement('span')
      line.className = 'string'
      line.style.top = (20*i)+'%'
      line.textContent = 'eBGDAE'[i]
      el.append(line)
    }
    let labelX = -100
    for (let t=start;t<end;t+=1) {
      const x = position(t)
      if (x-labelX < 100*52/width) continue
      labelX = x
      const tick = document.createElement('span')
      tick.className = 'tick'
      tick.style.left = x+'%'
      tick.textContent = clock(t)
      el.append(tick)
    }
    for (const col of group) {
      const chord = chords.get(col)
      if (chord?.name) {
        const tag = document.createElement('button')
        tag.className = 'chord-tag'
        tag.textContent = chord.name
        tag.style.left = position(col.start)+'%'
        tag.title = 'Preview '+chord.name+' · '+chord.voices.map(n=>noteName(n.pitch)).join(' ')
        tag.onclick = e => {
          e.stopPropagation()
          if (!canLeaveNote()) return
          select(chord.voices[0])
          previewChord(chord)
        }
        el.append(tag)
      }
      for (let s=1;s<=6;s++) {
        const n = col[s]
        if (!n) continue
        const button = document.createElement('button')
        button.textContent = tabText(n)
        button.className = 'note' + (needsReview(n) ? ' low' : '') + (n.technique ? ' articulation' : '')
        button.style.top = ((s-1)*20)+'%'
        button.style.left = position(col.start)+'%'
        button.title = 'String '+s+', fret '+n.fret+' at '+time(n.start)+' s'
        if (n.technique) button.title += ' · '+techniqueNames[n.technique]
        if (n.technique === 'bend') button.title += ' by '+n.bend_semitones+' semitones'
        button.setAttribute('aria-label',button.title)
        button.setAttribute('aria-pressed',n===current)
        button.classList.toggle('selected',n===current)
        button.classList.toggle('active',n.column===current?.column)
        button.onclick = ev => {ev.stopPropagation();select(n,true)}
        el.append(button)
        buttons.set(n,button)
      }
    }
    start = end
  }
  updateProgress()
}
new ResizeObserver(() => {
  if (clip && tab.clientWidth && tab.clientWidth!==lastWidth) drawScore(scoreColumns)
}).observe(tab)
