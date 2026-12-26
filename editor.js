'use strict'

const $ = id => document.getElementById(id)
const audio = $('audio')
const video = $('video')
const tuning = [64, 59, 55, 50, 45, 40]
const harmonicIntervals = {5: 24, 7: 19, 12: 12}
const techniqueNames = {hammer_on: 'Hammer-on', pull_off: 'Pull-off', bend: 'Bend', harmonic: 'Natural harmonic'}
const previewDuration = 1.5
let clip, notes, current, buttons, stopAt, videoUrl, timingSource
let synthContext, synthMaster, synthPlayback
const synthBuffers = new Map()
const undo = []

function status(id, text = '', error = false) {
  $(id).textContent = text
  $(id).classList.toggle('error', error)
}

async function check(response) {
  if (response.ok) return response
  const {detail} = await response.json().catch(() => ({}))
  throw Error(Array.isArray(detail) ? detail.map(d => d.msg).join(' · ') :
    detail || 'Request failed. Check that TabThat is running.')
}

function conflict(note, exclude) {
  return notes.find(n => n !== exclude && note.string === n.string &&
    note.start < n.end && n.start < note.end)
}
function pitch(note) {
  const interval = note.technique === 'harmonic' ? harmonicIntervals[note.fret] : note.fret
  return tuning[note.string - 1] + clip.capo + interval
}
function noteName(midi) {
  const names = ['C','C♯','D','D♯','E','F','F♯','G','G♯','A','A♯','B']
  return names[midi%12] + (Math.floor(midi/12)-1)
}
function legato(note) {
  return note.technique === 'hammer_on' || note.technique === 'pull_off'
}
function predecessor(note, exclude = null) {
  return notes.findLast(n => n !== exclude && n.string === note.string && n.start < note.start)
}
function validLink(note, previous) {
  return previous && previous.technique !== 'harmonic' &&
    (note.technique === 'hammer_on' ? previous.fret < note.fret : previous.fret > note.fret)
}
function alternatives(note) {
  return (note.candidates || []).filter(p => {
    const option = {...note, ...p}
    return p.string !== note.string && pitch(option) === note.pitch &&
      !conflict(option, note) && (!legato(note) || validLink(option, predecessor(option, note)))
  })
}
function time(value) { return Number(value.toFixed(4)) }
function lowScore(note) { return note.confidence != null && note.confidence < .5 }

function resetVerification() {
  $('verified').checked = false
  $('verified').onchange()
  status('export-status')
}
$('verified').onchange = () => {
  document.querySelector('[data-download=json]').textContent =
    $('verified').checked ? 'Verified JSON' : 'Draft JSON'
}
$('export-id').oninput = resetVerification

function techniqueInfo() {
  const technique = $('technique').value
  $('bend').disabled = $('bend-field').hidden = technique !== 'bend'
  const messages = []
  if (technique && current?.technique === technique && $('cancel').hidden) {
    const source = current.technique_source
    if (source === 'audio' || source === 'audio+video') {
      messages.push('Suggested by ' + (source === 'audio+video' ? 'audio and video' : 'audio') + '.')
      if (current.technique_evidence) messages.push(current.technique_evidence)
    }
  }
  const fret = $('fret').valueAsNumber
  const touch = technique === 'harmonic' && fret in harmonicIntervals
  const hint = {
    harmonic: touch
      ? 'Touch fret ' + fret + ' lightly for ' + noteName(pitch({fret, technique, string:Number($('string').value)})) + '.'
      : 'Enter the touch fret (5, 7 or 12) relative to the capo.',
    bend: 'Enter the starting fret. A full bend raises it by two semitones.',
    hammer_on: 'Hammer onto this fret from a lower fret on the same string.',
    pull_off: 'Pull off to this fret from a higher fret on the same string.'
  }
  if (technique) messages.push(hint[technique])
  $('technique-info').textContent = messages.join(' ')
}
function fields(note) {
  timingSource = note
  $('string').value = note.string
  $('fret').value = note.fret
  $('start').value = time(note.start)
  $('end').value = time(note.end)
  $('cancel').hidden = Boolean(current)
  $('technique').value = note.technique || ''
  $('bend').value = note.bend_semitones ?? 2
  techniqueInfo()
  $('apply').textContent = current ? 'Apply' : 'Add note'
  $('cycle').hidden = $('delete').hidden = !current
  const other = alternatives(note)
  $('cycle').disabled = !other.length
  $('choices').textContent = !current ? '' : other.length
    ? 'Alternatives · ' + other.map(p => 'String ' + p.string + ', fret ' + p.fret).join(' / ')
    : 'No other free candidate for this pitch'
}

function select(note, listen = false) {
  current = note
  status('feedback')
  const index = notes.indexOf(note)
  $('prev').disabled = index <= 0
  $('next').disabled = index < 0 || index === notes.length - 1
  $('replay').disabled = $('add').disabled = !current
  $('uncertain').disabled = !current || !notes.some(lowScore)
  $('next-technique').disabled = !current
  showChord(note)
  selectWrittenNote(note, listen)
  $('edit').hidden = !current
  for (const [n, button] of buttons) {
    button.classList.toggle('selected', n === current)
    button.setAttribute('aria-pressed', n === current)
    button.classList.toggle('active', n.column === current?.column)
  }
  if (!current) return
  fields(current)
  const score = note.confidence == null ? 'Manual' : 'Model score ' + note.confidence.toFixed(2)
  $('selection').textContent = noteName(note.pitch) +
    ' · Selected ' + (index+1) + ' of ' + notes.length
  $('note-detail').textContent = [score,
    note.vision_used ? 'Vision hint used' : '',
    note.position?.shift ? 'Position shift '+note.position.shift : '',
    note.position?.held ? 'Position estimated across tracking gap' : '',
    note.detected_end > note.end ? 'String reused · original end ' + time(note.detected_end) + ' s' : '',
    note.recovered ? 'Possible additional chord tone' : ''
  ].filter(Boolean).join(' · ')
  const button = buttons.get(current)
  if (listen || audio.paused) revealRow(button.parentElement)
  if (listen) {
    button.focus({preventScroll: true})
    listenTo(current)
  }
}

// Rebuild columns after a change, leaving the original onset times intact.
function render(note) {
  pauseTransport()
  resetVerification()
  notes.sort((a, b) => a.start - b.start || a.pitch - b.pitch)
  const columns = []
  for (const n of notes) {
    let col = columns.at(-1)
    if (!col || n.start - col.start > .055 || col[n.string]) {
      col = {start: n.start}
      columns.push(col)
    }
    col[n.string] = n
    n.column = columns.length - 1
  }
  chords = chordGroups(columns)
  $('stats').textContent = [clip.sample_id, 'Standard tuning', 'Capo ' + clip.capo,
    notes.length+' notes', Array.from(chords.values()).filter(g=>g.name).length+' named chords',
    notes.filter(lowScore).length+' flagged'].filter(Boolean).join('  ·  ')
  const techniques = notes.filter(n => n.technique).length
  $('technique-key').hidden = !techniques
  $('next-technique').textContent = 'Next technique (' + techniques + ')'
  drawScore(columns)
  if (sheetView) drawSheet()
  $('undo').disabled = !undo.length
  select(note)
  if (!notes.length) status('feedback', 'Seek in the recording and use + At playhead to add a note.')
}

$('prev').onclick = () => select(notes[notes.indexOf(current) - 1], true)
$('next').onclick = () => select(notes[notes.indexOf(current) + 1], true)
function nextMatching(test) {
  const rest = notes.slice(notes.indexOf(current) + 1)
  select(rest.find(test) || notes.find(test), true)
}
$('uncertain').onclick = () => nextMatching(lowScore)
$('next-technique').onclick = () => nextMatching(n => n.technique)
$('replay').onclick = () => listenTo(current)
let beforeAdd
function add(note) {
  if (current || !notes.includes(beforeAdd)) beforeAdd = current
  select(null)
  $('edit').hidden = false
  $('selection').textContent = 'New note'
  $('note-detail').textContent = ''
  fields(note)
  $('fret').focus()
  $('fret').select()
}
function positions(midi, technique) {
  if (technique === 'harmonic') {
    return tuning.flatMap((_, i) => Object.keys(harmonicIntervals)
      .map(fret => ({string:i+1, fret:Number(fret)}))
      .filter(p => p.fret + clip.capo <= 19 && pitch({...p, technique}) === midi))
  }
  return tuning.map((base, i) => ({string: i + 1, fret: midi - base - clip.capo}))
    .filter(p => p.fret >= 0 && p.fret <= 19 - clip.capo)
}
$('hear').onclick = () => listenToOriginal(clip.dropped[$('dropped').value].start)
$('restore').onclick = () => {
  const n = clip.dropped[$('dropped').value]
  const options = positions(n.pitch, n.technique)
  if (!options.length) {
    return status('feedback', 'This pitch is outside the fret range. Add a corrected pitch at the playhead.', true)
  }
  const pick = options.find(p => !conflict({...n, ...p}))
  add({...n, ...(pick || options[0])})
  if (!pick) status('feedback', 'All candidates overlap another note. Check the timing first.', true)
}
function insert(start, end) {
  const string = [1, 2, 3, 4, 5, 6].find(string => !conflict({start, end, string}))
  if (!string) return status('feedback', 'No free string for that duration. Shorten a ringing note or adjust the times.', true)
  add({start, end, string, fret: 0})
}
$('add').onclick = () => insert(current.start, current.end)
$('insert').onclick = () => {
  pauseTransport()
  const start = audio.currentTime
  if (start >= clip.duration_s) return status('feedback', 'Move the playhead before the end.', true)
  insert(start, Math.min(clip.duration_s, start + .25))
}
$('cancel').onclick = () => select(current || beforeAdd)
$('edit').oninput = () => {
  $('cancel').hidden = false
  $('cycle').disabled = true
  techniqueInfo()
  resetVerification()
}
function change(replacement) {
  undo.push({notes: [...notes], current: current || beforeAdd})
  const index = notes.indexOf(current)
  const links = new Map(notes.filter(legato).map(n => [n, predecessor(n)]))
  if (index === -1) notes.push(replacement)
  else if (replacement) notes[index] = replacement
  else notes.splice(index, 1)
  // Moving or deleting the source of a slur can invalidate its destination.
  // Clone that note so undo restores both ends of the gesture.
  notes.sort((a, b) => a.start - b.start || a.pitch - b.pitch)
  let cleared = false
  notes = notes.map(n => {
    if (n === replacement || !legato(n)) return n
    const expected = links.get(n) === current ? replacement : links.get(n)
    const previous = predecessor(n)
    if (previous === expected && validLink(n, previous)) return n
    cleared = true
    const {technique, technique_source, technique_evidence, ...plain} = n
    return plain
  })
  render(replacement || notes[index] || notes.at(-1))
  if (cleared) status('feedback', 'A linked hammer-on or pull-off lost its starting note. Undo restores it.')
}
$('undo').onclick = () => {
  const previous = undo.pop()
  notes = previous.notes
  render(previous.current)
}
$('delete').onclick = () => change(null)
$('cycle').onclick = () => {
  const next = alternatives(current)[0]
  const candidates = current.candidates.filter(p => p.string !== current.string)
  candidates.push({string: current.string, fret: current.fret})
  const {technique_source, technique_evidence, ...note} = current
  change({...note, ...next, candidates, position: undefined, vision_used: false,
    technique_source: note.technique ? 'manual' : undefined})
}
$('edit').onsubmit = event => {
  event.preventDefault()
  const draft = {string: Number($('string').value), fret: Number($('fret').value)}
  for (const field of ['start', 'end']) {
    const value = Number($(field).value)
    // Preserve the unrounded timestamps of untouched fields.
    draft[field] = time(timingSource[field]) === value ? timingSource[field] : value
  }
  if (draft.end <= draft.start || draft.end > clip.duration_s) {
    return status('feedback', 'End must follow start and stay within the recording.', true)
  }
  const occupied = conflict(draft, current)
  if (occupied) {
    return status('feedback', 'String ' + draft.string + ' is busy from ' +
      time(occupied.start) + ' to ' + time(occupied.end) + ' s.', true)
  }
  const technique = $('technique').value
  if (technique) {
    draft.technique = technique
    draft.technique_source = 'manual'
    if (technique === 'bend') draft.bend_semitones = $('bend').valueAsNumber
    if (technique === 'harmonic' && !(draft.fret in harmonicIntervals)) {
      return status('feedback', 'A natural harmonic needs a touch at fret 5, 7 or 12.', true)
    }
    if (legato(draft) && !validLink(draft, predecessor(draft, current))) {
      const direction = technique === 'hammer_on' ? 'lower' : 'higher'
      return status('feedback', 'The previous note on this string must have a ' +
        direction + ' fret and cannot be a harmonic.', true)
    }
  }
  draft.pitch = pitch(draft)
  if (current && ['start','end','string','fret','technique','bend_semitones']
    .every(key => (current[key] ?? undefined) === draft[key])) return select(current)
  const samePitch = current && current.pitch === draft.pitch
  draft.confidence = samePitch ? current.confidence : null
  if (samePitch && current.start === draft.start && current.string === draft.string) {
    draft.position = current.position
    draft.vision_used = current.vision_used
    draft.recovered = current.recovered
    if (current.end === draft.end) draft.detected_end = current.detected_end
  }
  draft.candidates = [{string: draft.string, fret: draft.fret}]
  const options = samePitch && current.technique === draft.technique
    ? current.candidates : positions(draft.pitch, draft.technique)
  for (const option of options || []) {
    if (draft.candidates.length < 3 && option.string !== draft.string) draft.candidates.push(option)
  }
  change(draft)
}

function exportPayload() {
  const {source_filename, source_checksum, capo, duration_s} = clip
  const sample_id = $('export-id').checkValidity() ? $('export-id').value : null
  return {
    source_filename, source_checksum, capo, duration_s, sample_id,
    notes: notes.map(({string, fret, pitch, start, end, technique, bend_semitones}) =>
      ({string, fret, pitch, start, end, technique, bend_semitones}))
  }
}

async function download(format) {
  if (!$('edit').hidden && !$('cancel').hidden) {
    return status('export-status', 'Apply or cancel the pending edit before exporting.', true)
  }
  if (format === 'json' && !$('export-id').reportValidity()) return
  const payload = exportPayload()
  const {sample_id, source_filename} = payload
  payload.verified = format === 'json' && $('verified').checked
  status('export-status', 'Preparing download…')
  try {
    const settings = format === 'musicxml' ? sheetSettings() : ''
    const response = await check(await fetch('/export?format=' + format + settings, {
      method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(payload)
    }))
    const link = document.createElement('a')
    link.href = URL.createObjectURL(await response.blob())
    link.download = (sample_id || source_filename.replace(/\.[^.]+$/, '')) + '.' + format
    link.click()
    setTimeout(() => URL.revokeObjectURL(link.href), 30000)
    status('export-status', 'Download requested for ' + link.download)
  } catch (error) {
    status('export-status', error.message, true)
  }
}
for (const button of document.querySelectorAll('[data-download]')) {
  button.onclick = () => download(button.dataset.download)
}
