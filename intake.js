// Preview the original file locally. Only the final submit sends it to FastAPI.
const preview = $('preview')
const frame = $('frame')
const slider = $('frame-time')
const guidance = $('guidance')
let recording, previewUrl, points = [], availability

function loadFile(file) {
  if (!file) return
  recording = file
  $('file').value = ''
  $('filename').textContent = file.name
  $('capo').value = ''
  $('sample').value = file.name.match(/^TT-\d{4}/i)?.[0].toUpperCase() || ''
  $('vision').value = ''
  guidance.value = 'auto'
  points = []
  frame.hidden = true
  if (previewUrl) URL.revokeObjectURL(previewUrl)
  preview.removeAttribute('src')
  preview.load()
  const isVideo = /\.(mov|mp4)$/i.test(file.name)
  guidance.querySelector('[value=manual]').disabled = !isVideo
  if (isVideo) {
    previewUrl = URL.createObjectURL(file)
    preview.src = previewUrl
  }
  status('message')
  guidance.onchange()
}
$('file').onchange = () => loadFile($('file').files[0])
$('drop').ondragover = e => {e.preventDefault(); $('drop').classList.add('drag')}
$('drop').ondragleave = () => $('drop').classList.remove('drag')
$('drop').ondrop = e => {
  e.preventDefault()
  $('drop').classList.remove('drag')
  loadFile(e.dataTransfer.files[0])
}

async function chooseSample(url, name, id = '') {
  $('intake').inert = true
  status('message', 'Loading recording…')
  try {
    const response = await check(await fetch(url, {headers:{'X-TabThat':'editor'}}))
    const media = await response.blob()
    loadFile(new File([media], name, {type:media.type}))
    $('sample').value = id
  } catch (e) {
    return status('message', e.message, true)
  } finally {
    $('intake').inert = false
  }
  if (!id) {
    $('blank').checked = false
    $('upload').requestSubmit()
  }
}
for (const btn of document.querySelectorAll('[data-demo]')) {
  btn.onclick = () => chooseSample('/demo/'+btn.dataset.demo, btn.dataset.demo+'.wav')
}
async function setUp() {
  const setup = await (await check(await fetch('/api/setup'))).json()
  availability = setup.vision
  $('queue').hidden = !setup.samples.length
  for (const {id,name} of setup.samples) {
    const btn = document.createElement('button')
    btn.textContent = id + '   ' + readableTitle(name)
    btn.onclick = () => chooseSample('/api/review/'+id, name, id)
    $('clips').append(btn)
  }
}
setUp().catch(() => status('message','Review set unavailable. Choose a recording above.',true))

function readableTitle(name) {
  return name.replace(/\.[^.]+$/, '').replace(/[_-]+/g,' ').replace(/([a-z])([A-Z])/g,'$1 $2')
}
function wireNumbers() { return [$('first').valueAsNumber, $('last').valueAsNumber] }

function paintFrame() {
  if (availability === false) return
  if (preview.readyState < 2 || !preview.videoWidth || preview.seeking) return
  frame.width = preview.videoWidth
  frame.height = preview.videoHeight
  const ctx = frame.getContext('2d')
  ctx.drawImage(preview, 0, 0)
  const r = frame.width / 90
  ctx.lineWidth = r / 3
  ctx.strokeStyle = '#c2fc5a'
  ctx.fillStyle = ctx.strokeStyle
  ctx.beginPath()
  for (const p of points) ctx.lineTo(...p)
  if (points.length === 4) ctx.closePath()
  ctx.stroke()
  for (const p of points) {
    ctx.beginPath()
    ctx.arc(...p, r, 0, Math.PI*2)
    ctx.fill()
  }
  frame.hidden = false
  const [a,b] = wireNumbers()
  const prompts = [a+' at the thick E', b+' at the thick E', b+' at the thin E', a+' at the thin E']
  $('cal-info').textContent = points.length === 4 ? 'Ready to track from this frame.' :
    'Point '+(points.length+1)+' of 4 · Click wire '+prompts[points.length]+' string.'
}
preview.onloadeddata = () => {
  slider.max = Math.max(0, preview.duration-.05)
  slider.value = 0
  paintFrame()
}
preview.onerror = () => status('cal-info','This browser cannot preview this recording. Use audio only or attach vision data.',true)
preview.onseeked = paintFrame
slider.oninput = () => {
  points = []
  preview.currentTime = slider.valueAsNumber
}
frame.onclick = e => {
  if (points.length === 4 || preview.seeking) return
  const box = frame.getBoundingClientRect()
  points.push([(e.clientX-box.left)*frame.width/box.width, (e.clientY-box.top)*frame.height/box.height])
  paintFrame()
}
$('clear').onclick = () => { points = []; paintFrame() }
$('first').oninput = $('last').oninput = $('clear').onclick
guidance.onchange = () => {
  $('guidance-note').hidden = guidance.value !== 'auto' || !recording || !/\.(mov|mp4)$/i.test(recording.name)
  $('first').disabled = $('last').disabled = guidance.value !== 'manual'
  $('attach').hidden = guidance.value !== 'attach'
  $('calibration').hidden = guidance.value !== 'manual'
  if (!$('calibration').hidden) {
    status('cal-info','Choose a video with two visible fret wires.')
    paintFrame()
    if (availability === false) status('cal-info','Install the optional tracker from VISION.md first.',true)
  }
}

$('upload').onsubmit = async e => {
  e.preventDefault()
  if (!recording) return status('message','Choose a recording first.',true)
  const form = new FormData(e.target)
  const source = recording
  form.set('file',source)
  form.set('include_audio','true')
  if (guidance.value !== 'attach') form.delete('vision')
  else if (!form.get('vision').name) return status('message','Choose a vision JSONL file.',true)
  if (guidance.value === 'auto') form.set('auto_hints','true')
  const tracking = guidance.value === 'manual'
  if (tracking) {
    const frets = wireNumbers()
    if (availability === false || points.length !== 4 || preview.seeking || !(frets[0]<frets[1]))
      return status('message','Check tracker setup, wire numbers and four points, or use audio only.',true)
    form.set('calibration', JSON.stringify({corners:points, frets, time_s:preview.currentTime,
      width:frame.width, height:frame.height}))
  }
  for (const name of ['capo','sample_id']) if (!form.get(name)) form.delete(name)
  if (hasChanges() && !confirm('Leave this draft? Changes that could not be saved locally will be lost.')) return
  const blank = $('blank').checked
  $('intake').inert = true
  $('transcribe').textContent = 'Working…'
  status('message',tracking ? 'Transcribing and tracking the fretboard. This can take several minutes.' : 'Transcribing…')
  try {
    const response = await check(await fetch('/transcribe',{method:'POST',body:form}))
    const {audio_url, ...data} = await response.json()
    clip = data
    $('tracking').hidden = blank || !/\.(mov|mp4)$/i.test(source.name) ||
      !(clip.tip_trace?.length || clip.notes.some(n => n.vision_contact))
    $('tracking').setAttribute('aria-pressed', 'false')
    $('tracking-label').hidden = true
    notes = blank ? [] : data.notes.map(n=>({...n}))
    beforeAdd = null
    $('review').hidden = blank || !clip.dropped.length
    $('dropped').replaceChildren(...clip.dropped.map((n,i) =>
      new Option([time(n.start)+' s', 'MIDI '+n.pitch, n.reason].join(' · '),i)))
    undo.length = 0
    $('export-id').value = clip.sample_id || ''
    $('fret').max = 19-clip.capo
    $('title').textContent = readableTitle(clip.source_filename)
    $('evidence').textContent = blank ? 'Manual session' : (clip.vision_counts ? 'Original prediction · ' : '') + clip.vision_summary
    $('json').parentElement.hidden = blank
    $('json').textContent = JSON.stringify(clip,null,2)
    openEditor()
    resetPlayer(source, audio_url)
    resetSheet()
    startDraft(blank)
    resetTimer(blank)
    $('blank').checked = false
    status('message')
  } catch (err) { status('message',err.message,true) }
  finally {
    $('transcribe').textContent = 'Transcribe'
    $('intake').inert = false
  }
}
function openEditor() {
  $('intake').hidden = true
  $('new').hidden = $('results').hidden = $('export').hidden = false
  window.scrollTo(0,0)
}
$('new').onclick = () => {
  if (!canLeaveNote()) return
  pauseTransport()
  if (timerStart) $('timer').click()
  $('intake').hidden = $('back').hidden = false
  $('results').hidden = $('new').hidden = $('export').hidden = true
}
$('back').onclick = openEditor
$('shortcuts').onclick = () => $('help').showModal()
$('export').onclick = () => {pauseTransport(); $('exports').showModal()}
for (const b of document.querySelectorAll('[data-close]')) b.onclick = () => b.closest('dialog').close()
let timerStart = 0, accumulated = 0
function resetTimer(blank) {
  timerStart = accumulated = 0
  $('timer').textContent = 'Time review'
  if (blank) $('timer').click()
}
function showTimer() {
  $('timer').textContent = (timerStart ? 'Pause ' : 'Resume ') +
    clock((accumulated+(timerStart ? performance.now()-timerStart : 0))/1000)
}
$('timer').onclick = () => {
  if (timerStart) {
    accumulated += performance.now()-timerStart
    timerStart = 0
  } else timerStart = performance.now()
  showTimer()
}
setInterval(()=>{if(timerStart) showTimer()},500)
