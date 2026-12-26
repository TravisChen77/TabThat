// Match sounding pitch classes, independent of string choice and capo.
const chordRoots = 'C C♯ D E♭ E F F♯ G A♭ A B♭ B'.split(' ')
const chordTypes = new Map([
  ['0,4,7',''], ['0,3,7','m'], ['0,3,6','dim'], ['0,4,8','aug'],
  ['0,2,7','sus2'], ['0,5,7','sus4'], ['0,7','5'],
  // Third and seventh establish the quality even with the fifth omitted.
  ['0,4,10','7'], ['0,4,11','maj7'], ['0,3,10','m7'],
  ['0,4,7,10','7'], ['0,4,7,11','maj7'], ['0,3,7,10','m7'],
  ['0,3,7,11','mMaj7'], ['0,3,6,10','m7♭5'], ['0,3,6,9','dim7'],
  ['0,4,7,9','6'], ['0,3,7,9','m6'], ['0,2,4,7','add9'],
  ['0,2,3,7','madd9'], ['0,5,7,10','7sus4']
])

function chordName(voices) {
  if (voices.length < 2) return ''
  const bass = Math.min(...voices.map(n=>n.pitch))%12
  const pcs = [...new Set(voices.map(n=>n.pitch%12))]
  const matches = []
  for (const root of pcs) {
    const intervals = pcs.map(p=>(12+p-root)%12).sort((a,b)=>a-b)
    const type = chordTypes.get(intervals.join(','))
    if (type === undefined || (type === '5' && root !== bass)) continue
    const name = chordRoots[root]+type
    // Prefer a bass root for inherently ambiguous sets like Am7 and C6.
    if (root === bass) return name
    matches.push(name+'/'+chordRoots[bass])
  }
  return matches.length === 1 ? matches[0] : ''
}

function chordGroups(columns) {
  const groups = new Map()
  for (const col of columns) {
    const voices = Array.from({length:6},(_,i)=>col[6-i]).filter(Boolean)
    if (voices.length < 2) continue
    const group = {voices, name:chordName(voices), start:col.start}
    groups.set(col,group)
  }
  return groups
}

let chords = new Map()

function previewChord(group) {
  if (!$('synth').checked) return previewAt(group.start)
  pauseTransport()
  seekTo(group.start)
  playSynth(group.voices.map(note=>({
    note, offset:note.start-group.start, duration:Math.max(.35, Math.min(1.5,note.end-note.start))
  })))
}

function showChord(note) {
  const column = note && scoreColumns[note.column]
  const group = chords.get(column)
  $('chord-card').hidden = !group
  if (!group) return
  $('chord-title').textContent = group.name || 'Unclassified'
  $('chord-tones').textContent = group.voices.map(n=>noteName(n.pitch)).join(' · ')
  $('hear-chord').onclick = ()=>previewChord(group)
  const shape = $('shape')
  shape.replaceChildren()
  const frets = group.voices.map(n=>n.fret).filter(Boolean)
  const first = Math.max(...frets,0) <= 5 ? 1 : Math.min(...frets)
  const rows = Math.max(5, Math.max(...frets,0)-first+1)
  const strings = [6,5,4,3,2,1]
  shape.setAttribute('aria-label','Low to high frets '+strings.map(s=>column[s]?.fret ?? 'absent').join(', '))
  shape.dataset.first = first+'fr'
  for (const s of strings) {
    const n = column[s]
    const wire = document.createElement('span')
    const mark = document.createElement('b')
    mark.textContent = !n ? '×' : n.fret ? String(n.fret) : '○'
    if (n) {
      mark.className = (n.fret ? 'finger' : 'open') + (n===note ? ' chosen' : '')
      if (n.fret) mark.style.top = (n.fret-first+.5)*100/rows+'%'
    }
    wire.append(mark)
    shape.append(wire)
  }
  shape.style.setProperty('--rows',rows)
}
