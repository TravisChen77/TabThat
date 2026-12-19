'use strict'

const $ = id => document.getElementById(id)
const audio = $('audio')
const video = $('video')
const tuning = [64, 59, 55, 50, 45, 40]
let clip, notes, current, buttons, stopAt, videoUrl, timingSource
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

$('file').onchange = () => {
  if (clip) {
    $('capo').value = ''
    $('vision').value = ''
  }
  $('sample').value = $('file').files[0]?.name.match(/^TT-\d{4}/i)?.[0].toUpperCase() || ''
}
$('upload').onsubmit = async event => {
  event.preventDefault()
  if (undo.length && !confirm('Replace your current draft? Unsaved edits will be lost.')) return
  const form = new FormData(event.target)
  form.set('include_audio', 'true')
  for (const name of ['capo', 'sample_id']) if (!form.get(name)) form.delete(name)
  if (!form.get('vision').name) form.delete('vision')
  $('transcribe').disabled = true
  audio.pause()
  status('message', 'Transcribing…')
  try {
    const response = await check(await fetch('/transcribe', {method: 'POST', body: form}))
    const {audio_url, ...data} = await response.json()
    clip = data
    notes = data.notes.map(n => ({...n}))
    beforeAdd = null
    $('review').hidden = !clip.dropped.length
    $('dropped').replaceChildren(...clip.dropped.map((n, i) =>
      new Option([time(n.start) + ' s', 'MIDI ' + n.pitch, n.reason].join(' · '), i)))
    undo.length = 0
    $('export-id').value = clip.sample_id || ''
    $('fret').max = 19 - clip.capo
    $('title').textContent = clip.source_filename
    $('evidence').textContent = clip.vision_summary || 'Audio only'
    $('json').textContent = JSON.stringify(clip, null, 2)
    audio.src = audio_url
    $('watch').hidden = true
    video.pause()
    if (videoUrl) URL.revokeObjectURL(videoUrl)
    video.removeAttribute('src')
    if (/\.(mov|mp4)$/i.test(clip.source_filename)) {
      videoUrl = URL.createObjectURL(form.get('file'))
      video.src = videoUrl
    }
    status('message')
    $('results').hidden = false
    render(notes[0])
  } catch (error) {
    status('message', error.message, true)
  } finally {
    $('transcribe').disabled = false
  }
}

// Keep the local video optional. Some browsers cannot decode phone videos.
video.onloadedmetadata = () => { $('watch').hidden = !video.videoWidth }
video.onerror = () => { $('watch').hidden = true }
function syncVideo() {
  if ($('watch').hidden || !$('watch').open) return video.pause()
  video.currentTime = audio.currentTime
  if (audio.paused) video.pause()
  else video.play().catch(() => { $('watch').hidden = true })
}
$('watch').ontoggle = audio.onseeked = audio.onplay = syncVideo
audio.onpause = () => {
  stopAt = null
  video.pause()
}
audio.ontimeupdate = () => {
  if (stopAt && audio.currentTime >= stopAt) audio.pause()
}
function listenTo(note) {
  audio.currentTime = Math.max(0, note.start - .5)
  stopAt = audio.currentTime + 1.5
  audio.play().catch(error => status('feedback', error.message, true))
}

function conflict(note, exclude) {
  return notes.find(n => n !== exclude && note.string === n.string &&
    note.start < n.end && n.start < note.end)
}
function pitch(note) {
  return tuning[note.string - 1] + clip.capo + note.fret
}
function alternatives(note) {
  return (note.candidates || []).filter(p => p.string !== note.string &&
    !conflict({...note, ...p}, note))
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

function fields(note) {
  timingSource = note
  $('string').value = note.string
  $('fret').value = note.fret
  $('start').value = time(note.start)
  $('end').value = time(note.end)
  $('cancel').hidden = Boolean(current)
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
  $('edit').hidden = !current
  for (const [n, button] of buttons) {
    button.classList.toggle('selected', n === current)
    button.setAttribute('aria-pressed', n === current)
    button.parentNode.classList.toggle('active', n.column === current?.column)
  }
  if (!current) return
  fields(current)
  const score = note.confidence == null ? 'Manual' : 'Model score ' + note.confidence.toFixed(2)
  $('selection').textContent = [
    'Note ' + (index + 1) + ' of ' + notes.length, 'MIDI ' + note.pitch, score,
    note.vision_used ? 'Vision hint used' : '',
    note.recovered ? 'Possible additional chord tone' : ''
  ].filter(Boolean).join(' · ')
  const button = buttons.get(current)
  button.scrollIntoView({block: 'nearest', inline: 'nearest'})
  if (listen) {
    button.focus({preventScroll: true})
    listenTo(current)
  }
}

// Rebuild columns after a change, leaving the original onset times intact.
function render(note) {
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
  $('stats').textContent = [
    'Standard tuning', 'Capo ' + clip.capo, notes.length + ' notes',
    clip.dropped.length + ' dropped in the first pass', time(clip.duration_s) + ' s'
  ].join(' · ')
  buttons = new Map()
  $('tab').replaceChildren()
  for (let string = 1; string <= 6; string++) {
    const row = document.createElement('div')
    const label = document.createElement('b')
    label.textContent = 'eBGDAE'[string - 1] + '|'
    row.append(label)
    for (const col of columns) {
      const n = col[string]
      if (!n) {
        row.append('---')
        continue
      }
      const button = document.createElement('button')
      button.textContent = n.fret
      button.className = 'note' + (lowScore(n) ? ' low' : '')
      button.title = 'String ' + string + ', fret ' + n.fret + ' at ' + time(n.start) + ' s'
      button.setAttribute('aria-label', button.title)
      button.onclick = () => select(n, true)
      buttons.set(n, button)
      const cell = document.createElement('span')
      cell.append(button, '-')
      row.append(cell)
    }
    row.append('|')
    $('tab').append(row)
  }
  $('undo').disabled = !undo.length
  select(note)
  if (!notes.length) status('feedback', 'No notes in this draft. Seek in the audio and use Add at playhead.')
}

$('prev').onclick = () => select(notes[notes.indexOf(current) - 1], true)
$('next').onclick = () => select(notes[notes.indexOf(current) + 1], true)
$('uncertain').onclick = () => {
  const rest = notes.slice(notes.indexOf(current) + 1)
  select(rest.find(lowScore) || notes.find(lowScore), true)
}
$('replay').onclick = () => listenTo(current)
$('tab').onkeydown = event => {
  const action = {ArrowLeft: 'prev', ArrowRight: 'next', ' ': 'replay'}[event.key]
  if (action && !event.altKey && !event.metaKey && !event.ctrlKey) {
    event.preventDefault()
    $(action).click()
  }
}

let beforeAdd
function add(note) {
  if (current) beforeAdd = current
  select(null)
  $('edit').hidden = false
  $('selection').textContent = 'New note'
  fields(note)
  $('fret').focus()
  $('fret').select()
}
function positions(midi) {
  return tuning.map((base, i) => ({string: i + 1, fret: midi - base - clip.capo}))
    .filter(p => p.fret >= 0 && p.fret <= 19 - clip.capo)
}
$('hear').onclick = () => listenTo(clip.dropped[$('dropped').value])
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
  audio.pause()
  const start = audio.currentTime
  if (start >= clip.duration_s) return status('feedback', 'Move the playhead before the end.', true)
  insert(start, Math.min(clip.duration_s, start + .25))
}
$('cancel').onclick = () => select(current || beforeAdd)
$('edit').oninput = () => {
  $('cancel').hidden = false
  $('cycle').disabled = true
  resetVerification()
}
function change(replacement) {
  undo.push({notes: [...notes], current: current || beforeAdd})
  const index = notes.indexOf(current)
  if (index === -1) notes.push(replacement)
  else if (replacement) notes[index] = replacement
  else notes.splice(index, 1)
  render(replacement || notes[index] || notes.at(-1))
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
  change({...current, ...next, candidates, vision_used: false})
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
  draft.candidates = [{string: draft.string, fret: draft.fret}]
  const options = samePitch ? current.candidates : positions(draft.pitch)
  for (const option of options || []) {
    if (draft.candidates.length < 3 && option.string !== draft.string) draft.candidates.push(option)
  }
  change(draft)
}

async function download(format) {
  if (!$('edit').hidden && !$('cancel').hidden) {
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
