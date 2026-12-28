// Šipky na kraji mapy k předkům, kteří jsou mimo obraz; klepnutí k nim mapu přenese.
import { type Area, areaText, besideCard, type Box, edgeSpot, spreadSpots } from './areas.ts';

export class AreaArrows {
  private readonly buttons: HTMLButtonElement[];

  constructor(box: HTMLElement, private readonly areas: Area[], go: (index: number) => void) {
    this.buttons = areas.map((area, index) => {
      const button = document.createElement('button');
      const [arrow, text] = [document.createElement('span'), document.createElement('span')];
      button.type = 'button';
      button.className = 'area-arrow';
      button.hidden = true;
      arrow.className = 'area-arrow-point';
      arrow.setAttribute('aria-hidden', 'true');
      text.textContent = areaText(area);
      button.setAttribute('aria-label', `${areaText(area)}, mimo obraz: ukázat na mapě`);
      button.append(arrow, text);
      button.addEventListener('click', (event) => { event.stopPropagation(); go(index); });
      for (const name of ['mousedown', 'dblclick', 'keydown'] as const) button.addEventListener(name, (event) => event.stopPropagation()); // mapa pod šipkou
      box.append(button);
      return button;
    });
  }

  /** `way(i)` = směr k oblasti na obrazovce od středu obrazu; `null` = je vidět, šipku nechce. */
  place(way: (index: number) => [number, number] | null, box: Box, card = { right: 0, top: box.bottom }): void {
    const off = this.areas.flatMap((_, index) => { const to = way(index); return to ? [{ index, to }] : []; });
    const spots = spreadSpots(off.map(({ to }) => besideCard(edgeSpot(...to, box), card, box)), box);
    this.buttons.forEach((button, index) => {
      const at = off.findIndex((one) => one.index === index);
      button.hidden = at < 0;
      if (at < 0) return;
      const { x, y, angle } = spots[at]!;
      const share = (value: number, low: number, high: number) => (high > low ? (-100 * (value - low)) / (high - low) : -50);
      button.style.transform = `translate(${x.toFixed(1)}px, ${y.toFixed(1)}px) translate(${share(x, box.left, box.right).toFixed(1)}%, ${share(y, box.top, box.bottom).toFixed(1)}%)`;
      button.style.setProperty('--way', `${angle.toFixed(1)}deg`);
    });
  }
}
