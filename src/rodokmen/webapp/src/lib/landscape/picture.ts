// Obrázek země pro krajinu. Bez three.js, aby ho mohl malovat i pomocník na pozadí (live/worker.ts).
import { type Relief, seeded } from '../relief.ts';

export type Level = 'base' | 'mid' | 'near';

const COLORS = ['#b3bf83', '#6d8c5c', '#d9c78d', '#d5b797', '#79a7b8', '#c8bca2'].map(rgb);
const FIELDS = ['#d9c78d', '#cdbd7c', '#e3d5a6', '#bfc487', '#cdae74', '#d6c99b'].map(rgb);
const PIXELS: Record<Level, number> = { base: 2, mid: 3, near: 4 };

function rgb(hex: string): [number, number, number] {
  const value = parseInt(hex.slice(1), 16);
  return [value >> 16, (value >> 8) & 255, value & 255];
}

const sheet = (size: number): OffscreenCanvas | HTMLCanvasElement => {
  if (typeof OffscreenCanvas !== 'undefined') return new OffscreenCanvas(size, size);
  const canvas = document.createElement('canvas');
  canvas.width = canvas.height = size;
  return canvas;
};
const context = (canvas: OffscreenCanvas | HTMLCanvasElement) => canvas.getContext('2d') as CanvasRenderingContext2D;

/** Obrázek pokryvu; políčka polí jsou ozdoba, řeky a cesty z mapy. */
export function picture({ file, points, heights, cover }: Relief, level: Level): OffscreenCanvas | HTMLCanvasElement {
  const chance = seeded(points + Math.round(file.x));
  const small = sheet(points);
  const image = new ImageData(points, points);
  const field = level === 'base' ? null : patches(file, points, level === 'near' ? 13 : 7);
  for (let i = 0; i < cover.length; i++) {
    const kind = cover[i]!;
    const [r, g, b] = kind === 2 && field ? FIELDS[field[i]!]! : (COLORS[kind] ?? COLORS[0]!);
    const pale = kind === 4 ? 0 : Math.min(Math.max((heights[i]! - 500) / 2200, 0), 0.55); // hory blednou
    const grain = (chance() - 0.5) * (kind === 4 ? 2 : 9);
    image.data.set([r + (236 - r) * pale + grain, g + (230 - g) * pale + grain, b + (215 - b) * pale + grain, 255], i * 4);
  }
  context(small).putImageData(image, 0, 0);
  const scale = PIXELS[level];
  const canvas = sheet(points * scale);
  const ctx = context(canvas);
  ctx.imageSmoothingQuality = 'high';
  ctx.drawImage(small, 0, 0, canvas.width, canvas.height);
  ctx.lineCap = ctx.lineJoin = 'round';
  const draw = (lines: number[][] | undefined, width: number, color: string, dash: number[] = []) => {
    ctx.strokeStyle = color;
    ctx.lineWidth = width;
    ctx.setLineDash(dash);
    ctx.beginPath();
    for (const line of lines ?? []) for (let i = 0; i < line.length; i += 2) {
      const [x, y] = [(line[i]! / 100 + 0.5) * scale, (line[i + 1]! / 100 + 0.5) * scale];
      if (i) ctx.lineTo(x, y); else ctx.moveTo(x, y);
    }
    ctx.stroke();
  };
  if (file.waters) { // vodní plochy z mapy mají hladký břeh
    ctx.fillStyle = '#79a7b8';
    ctx.beginPath();
    for (const ring of file.waters) {
      for (let i = 0; i < ring.length; i += 2) {
        const [x, y] = [(ring[i]! / 100 + 0.5) * scale, (ring[i + 1]! / 100 + 0.5) * scale];
        if (i) ctx.lineTo(x, y); else ctx.moveTo(x, y);
      }
      ctx.closePath();
    }
    ctx.fill('evenodd');
  }
  if (level === 'base') {
    draw(file.rivers, 1.5, '#79a7b8');
    draw(file.borders, 2.4, 'rgba(251, 244, 230, 0.75)');
    draw(file.borders, 1.3, '#8b5a4a', [5, 4]);
  } else if (level === 'mid') {
    draw(file.rivers, 2, '#79a7b8');
    draw(file.roads, 1.6, 'rgba(250, 240, 220, 0.8)');
  } else {
    draw(file.streams, 1.4, '#86b0be');
    draw(file.rivers, 4, '#79a7b8');
    draw(file.tracks, 0.9, 'rgba(243, 231, 205, 0.7)');
    draw(file.roads, 3.2, 'rgba(120, 95, 70, 0.35)');
    draw(file.roads, 2.2, '#f6ead1');
    draw(file.rails, 1.8, '#6b5a4c');
    draw(file.rails, 1, '#e9dcc4', [3, 3]);
  }
  return canvas;
}

/** Nepravidelná políčka: číslo barvy pro každý bod. Drží se míst na zemi, takže sousední čtverce na sebe navazují. */
export function patches({ x, y, size, cells }: Pick<Relief['file'], 'x' | 'y' | 'size' | 'cells'>, points: number, wide: number): Uint8Array {
  const [left, top] = [Math.round((x / size) * cells), Math.round((-(y + size) / size) * cells)];
  const [west, north] = [Math.floor(left / wide) - 1, Math.floor(top / wide) - 1];
  const across = Math.ceil(points / wide) + 4;
  const seeds = Array.from({ length: across * across }, (_, i) => {
    const [cx, cy] = [west + (i % across), north + Math.floor(i / across)];
    const chance = seeded(Math.imul(cx, 73856093) ^ Math.imul(cy, 19349663));
    return { x: (cx + chance()) * wide - left, y: (cy + chance()) * wide - top, color: Math.floor(chance() * FIELDS.length) };
  });
  const found = new Uint8Array(points * points);
  for (let row = 0, i = 0; row < points; row++) for (let col = 0; col < points; col++, i++) {
    const [cx, cy] = [Math.floor((col + left) / wide) - west, Math.floor((row + top) / wide) - north];
    let least = Infinity;
    for (let sy = cy - 1; sy <= cy + 1; sy++) for (let sx = cx - 1; sx <= cx + 1; sx++) {
      const seed = seeds[sy * across + sx]!;
      const far = Math.abs(seed.x - col) * 1.6 + Math.abs(seed.y - row); // pole bývají protáhlá
      if (far < least) [least, found[i]] = [far, seed.color];
    }
  }
  return found;
}
