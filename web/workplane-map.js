'use strict';

const luxPalette = [[0, [239, 242, 247]], [233, [87, 143, 204]],
  [466, [37, 70, 152]], [700, [19, 34, 76]]];

function luxColor(value) {
  const upper = luxPalette.findIndex(([threshold]) => threshold > value);
  if (upper === -1) return 'rgb(19, 34, 76)';
  const [min, from] = luxPalette[upper - 1];
  const [max, to] = luxPalette[upper];
  const weight = (value - min) / (max - min);
  return `rgb(${from.map((channel, i) => Math.round(channel + weight * (to[i] - channel))).join(',')})`;
}

function paintMap(canvas, values, layout, scenario, model) {
  const context = canvas.getContext('2d');
  const [xs, ys] = model.grid;
  const [width, depth] = model.room;
  const left = 40, top = 33, scale = 38;
  const mapWidth = 460, mapHeight = 305;
  context.setTransform(canvas.width / mapWidth, 0, 0, canvas.height / mapHeight, 0, 0);
  const cellWidth = (xs[1] - xs[0]) * scale;
  const cellHeight = (ys[1] - ys[0]) * scale;
  context.clearRect(0, 0, mapWidth, mapHeight);
  context.fillStyle = '#f2f5fa';
  context.fillRect(left, top, width * scale, depth * scale);
  values.forEach((lx, index) => {
    const x = xs[index % xs.length], y = ys[Math.floor(index / xs.length)];
    context.fillStyle = luxColor(lx);
    context.fillRect(left + x * scale - cellWidth / 2, top + y * scale - cellHeight / 2,
      cellWidth + 0.5, cellHeight + 0.5);
  });
  context.strokeStyle = '#91a6cf';
  context.setLineDash([4, 4]);
  for (const y of [depth / 3, 2 * depth / 3]) {
    context.beginPath();
    context.moveTo(left, top + y * scale);
    context.lineTo(left + width * scale, top + y * scale);
    context.stroke();
  }
  context.setLineDash([]);
  context.strokeStyle = '#354c70';
  context.strokeRect(left, top, width * scale, depth * scale);
  context.lineWidth = 4;
  context.beginPath();
  context.moveTo(left + width * 0.1 * scale, top);
  context.lineTo(left + width * 0.9 * scale, top);
  context.stroke();
  context.lineWidth = 1;
  for (const [x, y] of model.layouts[layout]) {
    context.beginPath();
    context.arc(left + x * scale, top + y * scale, 4, 0, Math.PI * 2);
    context.fillStyle = 'white';
    context.fill();
    context.strokeStyle = '#142a4d';
    context.stroke();
  }
  context.fillStyle = '#45536a';
  context.font = '12px sans-serif';
  context.textAlign = 'center';
  context.fillText(`남향 창면 · WWR ${Math.round(100 * scenario.wwr)}%`, left + width * scale / 2, 21);
  context.fillText(`폭 ${width} m · 깊이 ${depth} m`, left + width * scale / 2, top + depth * scale + 24);
  canvas.onpointermove = (event) => {
    const rect = canvas.getBoundingClientRect();
    const x = (event.clientX - rect.left) * mapWidth / rect.width;
    const y = (event.clientY - rect.top) * mapHeight / rect.height;
    const column = Math.round(((x - left) / scale - xs[0]) / (xs[1] - xs[0]));
    const row = Math.round(((y - top) / scale - ys[0]) / (ys[1] - ys[0]));
    canvas.title = xs[column] !== undefined && ys[row] !== undefined
      ? `x ${xs[column]} m · 깊이 ${ys[row]} m · ${Math.round(values[row * xs.length + column]).toLocaleString('ko-KR')} lx` : '';
  };
}
