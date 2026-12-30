// Shared by the editor and the standalone tracker. The serialized points are
// always centers on the two E strings, in the original display coordinates.
const fretCalibration = (() => {
  function valid([first, last]) {
    return Number.isInteger(first) && Number.isInteger(last) &&
      1 <= first && first < last && last <= 19
  }

  // Project the unit square onto the clicked quadrilateral, preserving
  // perspective even when the neck runs right to left or is tilted.
  function projection(points) {
    const [a,b,c,d] = points
    const diff = (p,q) => [p[0]-q[0], p[1]-q[1]]
    const cross = (p,q) => p[0]*q[1] - p[1]*q[0]
    const turns = points.map((p,i) =>
      cross(diff(points[(i+1)%4],p), diff(points[(i+3)%4],p)))
    if (!(turns.every(t=>t>0) || turns.every(t=>t<0))) return
    const x = diff(b,c), y = diff(d,c), z = diff(diff(a,b),y)
    const g = cross(z,y)/cross(x,y), h = cross(x,z)/cross(x,y)
    return (u,v) => a.map((n,i) => n + ((1+g)*u*(b[i]-n) + (1+h)*v*(d[i]-n))/(1+g*u+h*v))
  }

  function grid(points, frets) {
    if (points.length !== 4 || !valid(frets)) return
    const project = projection(points)
    if (!project) return
    const [first, last] = frets
    const xs = Array.from({length:last-first+2}, (_,i)=>1-2**(-i/12))
    const left = xs[1]/2, right = (xs.at(-1)+xs.at(-2))/2
    const at = (x,y) => project((x-left)/(right-left),y)
    const lines = xs.map(x=>[at(x,0),at(x,1)])
    const outline = [lines[0][0],lines.at(-1)[0],lines.at(-1)[1],lines[0][1]]
    if (!projection(outline)) return
    const labels = xs.slice(1).map((x,i)=>at((xs[i]+x)/2,.5))
    return {lines, labels, outline}
  }

  function prompt(points, frets) {
    if (!valid(frets)) return 'Enter two increasing whole fret numbers from 1 to 19.'
    if (points.length === 4) return grid(points, frets)
      ? 'Check that each number sits in its fret. Undo a point if the grid is off.'
      : 'The points cross or overlap. Undo a point and check the click order.'
    const [first,last] = frets
    const fret = [first,last,last,first][points.length]
    const string = points.length < 2 ? 'thick' : 'thin'
    return 'Point '+(points.length+1)+' of 4 · Click the '+string+' E string at the center of fret '+fret+'.'
  }

  function draw(ctx, points, frets) {
    const scale = ctx.canvas.width / (ctx.canvas.clientWidth || 700)
    const preview = grid(points, frets)
    ctx.save()
    ctx.lineJoin = 'round'
    ctx.lineWidth = 1.5 * scale
    ctx.strokeStyle = '#b9fb63'
    ctx.beginPath()
    for (const p of preview?.outline || points) ctx.lineTo(...p)
    if (preview) {
      ctx.closePath()
      ctx.fillStyle = '#b9fb6320'
      ctx.fill()
      for (const [a,b] of preview.lines) {
        ctx.moveTo(...a)
        ctx.lineTo(...b)
      }
    }
    ctx.stroke()
    ctx.textAlign = 'center'
    ctx.textBaseline = 'middle'
    ctx.font = 'bold '+12*scale+'px system-ui'
    for (const [i,[x,y]] of (preview?.labels || []).entries()) {
      ctx.fillStyle = '#101624e8'
      ctx.fillRect(x-10*scale,y-9*scale,20*scale,18*scale)
      ctx.fillStyle = '#fff'
      ctx.fillText(frets[0]+i,x,y)
    }
    for (const p of points) {
      ctx.beginPath()
      ctx.arc(...p,5*scale,0,2*Math.PI)
      ctx.fillStyle = '#b9fb63'
      ctx.fill()
      ctx.strokeStyle = '#101624'
      ctx.stroke()
    }
    ctx.restore()
  }

  function payload(points, frets) {
    return {corners:points, frets, calibration_mode:'fret_centers'}
  }
  return {valid, grid, prompt, draw, payload}
})()
