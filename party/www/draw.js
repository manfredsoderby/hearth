// One canvas, used by the TV and the phones. Points are integers 0..1000 on both axes; the canvas is 4:3.
function paintStrokes(canvas, strokes, players) {
  var c = canvas.getContext("2d"), w = canvas.width, h = canvas.height;
  c.fillStyle = "#fffaf0"; c.fillRect(0, 0, w, h);
  c.lineCap = c.lineJoin = "round"; c.lineWidth = w / 130;
  strokes.forEach(function (s) {
    var p = players.filter(function (x) { return x.n === s.n; })[0];
    c.strokeStyle = s.colour || (p ? p.colour : "#777");
    c.beginPath();
    s.p.forEach(function (q, i) { c[i ? "lineTo" : "moveTo"](q[0] * w / 1000, q[1] * h / 1000); });
    c.stroke();
  });
}
