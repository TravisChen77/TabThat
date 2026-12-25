// Map times to score space, reserving one readable slot per attack. Interpolate
// between those anchors for both the cursor and the inverse click-to-seek map.
const tab = $('tab')
const cursor = document.createElement('div')
cursor.className = 'cursor'
let scoreRows = [], scoreColumns = [], lastWidth = 0
function interpolate(value, from, to) {
  let i = 1
  while (i < from.length - 1 && from[i] < value) i++
  const frac = (value-from[i-1]) / (from[i]-from[i-1])
  return to[i-1] + Math.max(0,Math.min(1,frac)) * (to[i]-to[i-1])
}
function revealRow(row) {
  const top = row.offsetTop - 32
  if (top < tab.scrollTop || top + row.offsetHeight + 46 > tab.scrollTop + tab.clientHeight)
    tab.scrollTop = Math.max(0, top - 8)
}
function moveHead(t) {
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
  const maxColumns = Math.floor(width/30)
  let first = 0
  for (let start=0; start < clip.duration_s;) {
    let end = Math.min(clip.duration_s,start+seconds)
    if (columns[first+maxColumns]?.start < end) {
      end = (columns[first+maxColumns-1].start + columns[first+maxColumns].start)/2
    }
    const el = document.createElement('div')
    el.className = 'staff'
    tab.append(el)
    const group = []
    while (first < columns.length && columns[first].start < end) group.push(columns[first++])
    const slot = 100*26/width
    const free = 100-slot*group.length
    const times = group.map(c=>c.start)
    const xs = times.map((t,i)=>slot*(i+.5)+free*(t-start)/(end-start))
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
      for (let s=1;s<=6;s++) {
        const n = col[s]
        if (!n) continue
        const button = document.createElement('button')
        button.textContent = n.fret
        button.className = 'note' + (needsReview(n) ? ' low' : '')
        button.style.top = ((s-1)*20)+'%'
        button.style.left = position(col.start)+'%'
        button.title = 'String '+s+', fret '+n.fret+' at '+time(n.start)+' s'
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
