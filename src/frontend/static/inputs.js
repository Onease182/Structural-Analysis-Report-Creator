// Row tables and the property-line plan of the input front end (TASKS T16).
function rowsTable() { return document.getElementById('rows'); }

function addRow(values) {
  const t = rowsTable(); const last = t.rows[t.rows.length - 1];
  const row = last.cloneNode(true); const i = t.rows.length - 1;
  row.classList.remove('bad'); row.cells[0].textContent = i + 1;
  row.querySelectorAll('.err').forEach(e => e.remove());
  row.querySelectorAll('input, select').forEach((el, c) => {
    el.name = el.name.replace(/:(\d+):(\d+)$/, ':' + i + ':' + c);
    el.value = values && values[c] != null ? values[c] : '';
  });
  last.parentNode.appendChild(row);
  return row;
}

function emptyRow() {
  const t = rowsTable();
  for (let r = 1; r < t.rows.length; r++) {
    const els = t.rows[r].querySelectorAll('input, select');
    if ([...els].every(el => el.value === '')) return t.rows[r];
  }
  return addRow();
}

function clearRow(btn) {
  btn.closest('tr').querySelectorAll('input, select').forEach(el => el.value = '');
  if (window._redraw) window._redraw();
}

function drawPlan(columns, rows) {
  const svg = document.getElementById('plan'); const NS = 'http://www.w3.org/2000/svg';
  const xs = columns.map(c => c.x), ys = columns.map(c => c.y);
  const minX = Math.min(...xs), maxX = Math.max(...xs), minY = Math.min(...ys), maxY = Math.max(...ys);
  const pad = 1.2, w = (maxX - minX) + 2 * pad, h = (maxY - minY) + 2 * pad;
  svg.setAttribute('viewBox', `0 0 ${w} ${h}`);
  const sx = x => x - minX + pad, sy = y => maxY - y + pad;   // plan: +Y up
  const chosen = () => {
    const map = {};
    for (let r = 1; r < rowsTable().rows.length; r++) {
      const els = rowsTable().rows[r].querySelectorAll('input, select');
      if (els[0].value) map[els[0].value] = els[1].value;
    }
    return map;
  };
  function redraw() {
    svg.innerHTML = ''; const sel = chosen();
    const axis = document.createElementNS(NS, 'text');
    axis.setAttribute('x', 0.2); axis.setAttribute('y', h - 0.2); axis.setAttribute('class', 'axis');
    axis.textContent = 'X →   Y ↑'; svg.appendChild(axis);
    for (const c of columns) {
      const g = document.createElementNS(NS, 'g'); g.setAttribute('class', 'col' + (c.label in sel ? ' sel' : ''));
      const r = document.createElementNS(NS, 'rect');
      r.setAttribute('x', sx(c.x) - c.cx / 2); r.setAttribute('y', sy(c.y) - c.cy / 2);
      r.setAttribute('width', c.cx); r.setAttribute('height', c.cy);
      const hit = document.createElementNS(NS, 'circle');
      hit.setAttribute('cx', sx(c.x)); hit.setAttribute('cy', sy(c.y)); hit.setAttribute('r', 0.45);
      hit.setAttribute('class', 'hit');
      const t = document.createElementNS(NS, 'text');
      t.setAttribute('x', sx(c.x) + 0.3); t.setAttribute('y', sy(c.y) - 0.3); t.textContent = c.label;
      const side = sel[c.label];
      if (side) {
        const L = document.createElementNS(NS, 'line'); const d = 0.4;
        const [x1, y1, x2, y2] = {
          'X-': [sx(c.x) - d, sy(c.y) - 0.6, sx(c.x) - d, sy(c.y) + 0.6], 'X+': [sx(c.x) + d, sy(c.y) - 0.6, sx(c.x) + d, sy(c.y) + 0.6],
          'Y-': [sx(c.x) - 0.6, sy(c.y) + d, sx(c.x) + 0.6, sy(c.y) + d], 'Y+': [sx(c.x) - 0.6, sy(c.y) - d, sx(c.x) + 0.6, sy(c.y) - d]}[side] || [0, 0, 0, 0];
        L.setAttribute('x1', x1); L.setAttribute('y1', y1); L.setAttribute('x2', x2); L.setAttribute('y2', y2);
        L.setAttribute('class', 'pline'); g.appendChild(L);
      }
      g.appendChild(r); g.appendChild(hit); g.appendChild(t);
      g.addEventListener('click', () => {
        if (!(c.label in chosen())) { const row = emptyRow(); row.querySelector('input').value = c.label; }
        redraw();
      });
      const title = document.createElementNS(NS, 'title');
      title.textContent = `${c.label}: (${c.x}, ${c.y}) m, ${c.cx * 1000} x ${c.cy * 1000} mm`; g.appendChild(title);
      svg.appendChild(g);
    }
  }
  window._redraw = redraw;
  rowsTable().addEventListener('change', redraw);
  redraw();
}
