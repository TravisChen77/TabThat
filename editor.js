'use strict'

const $ = id => document.getElementById(id)
const audio = $('audio')
const video = $('video')
const tuning = [64, 59, 55, 50, 45, 40]
const previewDuration = 1.5
const strumMicroseconds = 55000  // timing.STRUM_US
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
  return tuning[note.string - 1] + clip.capo + note.fret
}
// Mirror fingering.playable_shape. A barre cannot cross a lower sounding fret.
function playableShape(frets) {
  const held = [...new Set(frets.filter(f => f > 0))]
  if (Math.max(...held) - Math.min(...held) > 7) return false
  let fingers = 0
  for (const fret of held) {
    let barring = false
    for (const f of frets) {
      if (f === fret) {
        if (!barring) fingers++
        barring = true
      } else if (f != null && f < fret) barring = false
    }
  }
  return fingers <= 4
}
function alternatives(note) {
  // Consider every position in a stable ring so repeated clicks reach each
  // valid string, including ones freed since the prediction was generated.
  const options = positions(note.pitch)
  const i = options.findIndex(p => p.string === note.string)
  const others = notes.filter(n => n !== note && note.start < n.end && n.start < note.end)
  const busy = new Set(others.map(n => n.string))
  const shapes = []
  let live = []
  for (const n of others) {
    live = live.filter(old => old.end > n.start)
    live.push(n)
    const shape = Array(6).fill(null)
    for (const old of live) shape[old.string - 1] = old.fret
    shapes.push(shape)
  }
  return [...options.slice(i + 1), ...options.slice(0, i)].filter(p =>
    !busy.has(p.string) && shapes.every(shape => {
      const test = shape.slice()
      test[p.string - 1] = p.fret
      return playableShape(test)
    }))
}
function time(value) { return Number(value.toFixed(4)) }
function needsReview(note) {
  return (note.confidence != null && note.confidence < .5) ||
    note.placement_conflict || note.damped || note.audio_end > note.end
}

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

function fields(note) {
  timingSource = note
  $('string').value = note.string
  $('fret').value = note.fret
  $('start').value = time(note.start)
  $('end').value = time(note.end)
  $('cancel').hidden = Boolean(current)
  $('apply').textContent = current ? 'Apply' : 'Add note'
  $('cycle').hidden = $('delete').hidden = !current
  const other = current ? alternatives(note) : []
  $('cycle').disabled = !other.length
  $('choices').textContent = !current ? '' : other.length
    ? 'Alternatives · ' + other.map(p => 'String ' + p.string + ', fret ' + p.fret).join(' / ')
    : 'No other free candidate for this pitch'
}

function select(note, listen = false) {
  if (!canLeaveNote()) return
  current = note
  status('feedback')
  const index = notes.indexOf(note)
  $('prev').disabled = index <= 0
  $('next').disabled = index < 0 || index === notes.length - 1
  $('replay').disabled = $('add').disabled = !current
  $('uncertain').disabled = !current || !notes.some(needsReview)
  $('edit').hidden = !current
  for (const [n, button] of buttons) {
    button.classList.toggle('selected', n === current)
    button.setAttribute('aria-pressed', n === current)
    button.classList.toggle('active', n.column === current?.column)
  }
  if (!current) return
  fields(current)
  const score = note.confidence == null ? 'Manual' : 'Model score ' + note.confidence.toFixed(2)
  const names = ['C','C♯','D','D♯','E','F','F♯','G','G♯','A','A♯','B']
  $('selection').textContent = names[note.pitch%12] + (Math.floor(note.pitch/12)-1) +
    ' · Selected ' + (index+1) + ' of ' + notes.length
  $('note-detail').textContent = [score,
    note.vision_changed ? 'Vision changed placement from string ' + note.audio_position.string +
      ', fret ' + note.audio_position.fret : '',
    note.vision_used ? note.vision_evidence : '',
    note.audio_end > note.end ? 'Vision shortened sustain by ' +
      Math.round((note.audio_end - note.end) * 1000) + ' ms' : '',
    note.detected_end > note.end ? (note.damped ? 'Finger released' : 'String reused') +
      ' · original end ' + time(note.detected_end) + ' s' : '',
    note.short_attack ? 'Short attack recovered' : '',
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
    if (!col || Math.round(n.start * 1e6) - Math.round(col.start * 1e6) > strumMicroseconds || col[n.string]) {
      col = {start: n.start}
      columns.push(col)
    }
    col[n.string] = n
    n.column = columns.length - 1
  }
  $('stats').textContent = [clip.sample_id, 'Standard tuning', 'Capo ' + clip.capo,
    notes.length+' notes', columns.filter(c=>Object.keys(c).length>2).length+' chords',
    notes.filter(needsReview).length+' flagged'].filter(Boolean).join('  ·  ')
  drawScore(columns)
  $('undo').disabled = !undo.length
  select(note)
  if (!notes.length) status('feedback', 'Seek in the recording and use + At playhead to add a note.')
}

$('prev').onclick = () => select(notes[notes.indexOf(current) - 1], true)
$('next').onclick = () => select(notes[notes.indexOf(current) + 1], true)
$('uncertain').onclick = () => {
  const rest = notes.slice(notes.indexOf(current) + 1)
  select(rest.find(needsReview) || notes.find(needsReview), true)
}
$('replay').onclick = () => listenTo(current)
let beforeAdd
function add(note, restoring = false) {
  if (!canLeaveNote()) return
  if (current || !notes.includes(beforeAdd)) beforeAdd = current
  select(null)
  $('edit').hidden = false
  $('selection').textContent = 'New note'
  $('note-detail').textContent = ''
  fields(note)
  $('fret').focus()
  $('fret').select()
  pendingEdit = true
  resetVerification()
  if (!restoring) saveDraft()
}
function positions(midi) {
  return tuning.map((base, i) => ({string: i + 1, fret: midi - base - clip.capo}))
    .filter(p => p.fret >= 0 && p.fret <= 19 - clip.capo)
}
$('hear').onclick = () => listenToOriginal(clip.dropped[$('dropped').value].start)
$('restore').onclick = () => {
  const n = clip.dropped[$('dropped').value]
  const options = positions(n.pitch)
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
$('cancel').onclick = () => {
  pendingEdit = false
  select(current || beforeAdd)
  saveDraft()
}
$('edit').oninput = () => {
  pendingEdit = true
  $('cancel').hidden = false
  $('cycle').disabled = true
  resetVerification()
  saveDraft()
}
function change(replacement) {
  pendingEdit = false
  undo.push({notes: [...notes], current: current || beforeAdd})
  const index = notes.indexOf(current)
  if (index === -1) notes.push(replacement)
  else if (replacement) notes[index] = replacement
  else notes.splice(index, 1)
  render(replacement || notes[index] || notes.at(-1))
  saveDraft()
}
$('undo').onclick = () => {
  if (!canLeaveNote()) return
  const previous = undo.pop()
  notes = previous.notes
  render(previous.current)
  saveDraft()
}
$('delete').onclick = () => { if (canLeaveNote()) change(null) }
$('cycle').onclick = () => {
  const next = alternatives(current)[0]
  if (!next) return
  const {pitch, start, end, confidence} = current
  change({...next, pitch, start, end, confidence})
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
  draft.pitch = pitch(draft)
  const samePitch = current && current.pitch === draft.pitch
  draft.confidence = samePitch ? current.confidence : null
  if (current && Object.keys(draft).every(key => current[key] === draft[key])) {
    if (pendingEdit) $('cancel').click()
    return
  }
  change(draft)
}

async function download(format) {
  if (pendingEdit) {
    return status('export-status', 'Apply or cancel the pending edit before exporting.', true)
  }
  if (format === 'json' && !$('export-id').reportValidity()) return
  const {source_filename, source_checksum, capo, duration_s} = clip
  const sample_id = $('export-id').checkValidity() ? $('export-id').value : null
  const payload = {
    source_filename, source_checksum, capo, duration_s, sample_id,
    verified: format === 'json' && $('verified').checked,
    notes: notes.map(({string, fret, pitch, start, end}) => ({string, fret, pitch, start, end}))
  }
  status('export-status', 'Preparing download…')
  try {
    const response = await check(await fetch('/export?format=' + format, {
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
