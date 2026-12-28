// Ovládání vějíře v prohlížeči: přiblížení, posun, hledání předka a překreslení pro jiné předky.
import type { Slot } from '../generated/site-data';
import { type FanLine, fanSvg } from './fan.ts';
import { escapeHtml, fold } from './format.ts';

export interface FanView {
  show(slots: Slot[]): void;
}

interface Box { x: number; y: number; w: number; h: number }

const views = new WeakMap<HTMLElement, FanView>();

/** Připojí ovládání ke kořeni `.fan-view` (komponenta FanView); podruhé vrátí totéž. */
export function fanView(root: HTMLElement): FanView {
  const existing = views.get(root);
  if (existing) return existing;
  const stage = root.querySelector<HTMLElement>('.fan-stage')!;
  const lines = JSON.parse(root.dataset.lines || '[]') as FanLine[];
  const svg = () => stage.querySelector('svg')!;
  let home: Box;
  let box: Box;
  const apply = () => svg().setAttribute('viewBox', `${box.x} ${box.y} ${box.w} ${box.h}`);
  const reset = () => {
    const full = svg().viewBox.baseVal;
    home = { x: full.x, y: full.y, w: full.width, h: full.height };
    box = { ...home };
  };
  const toSvg = (cx: number, cy: number) => {
    const r = svg().getBoundingClientRect();
    const scale = Math.max(box.w / r.width, box.h / r.height);
    const ox = (r.width * scale - box.w) / 2, oy = (r.height * scale - box.h) / 2;
    return { x: box.x - ox + (cx - r.left) * scale, y: box.y - oy + (cy - r.top) * scale, scale };
  };
  const zoomAt = (factor: number, cx?: number, cy?: number) => {
    const r = svg().getBoundingClientRect();
    const p = toSvg(cx ?? r.left + r.width / 2, cy ?? r.top + r.height / 2);
    const w = Math.min(home.w * 1.2, Math.max(home.w / 80, box.w / factor));
    const k = w / box.w;
    box = { x: p.x - (p.x - box.x) * k, y: p.y - (p.y - box.y) * k, w, h: box.h * k };
    apply();
  };

  // Zoom úměrný velikosti posunu: kolečko myši dá krok asi 1,25×, touchpad jemný plynulý; štípnutí je citlivější.
  stage.addEventListener('wheel', (event) => {
    event.preventDefault();
    let delta = event.deltaY;
    if (event.deltaMode === 1) delta *= 33; else if (event.deltaMode === 2) delta *= 300; // řádky / stránky → px
    delta = Math.max(-120, Math.min(120, delta));
    zoomAt(Math.exp(-delta * (event.ctrlKey ? 0.012 : 0.0022)), event.clientX, event.clientY);
  }, { passive: false });

  // tažení posouvá (myš, jeden prst), dva prsty přibližují
  const pointers = new Map<number, { x: number; y: number }>();
  let moved = 0, pinch = 0;
  stage.addEventListener('pointerdown', (event) => {
    pointers.set(event.pointerId, { x: event.clientX, y: event.clientY });
    moved = 0;
  });
  stage.addEventListener('pointermove', (event) => {
    const previous = pointers.get(event.pointerId);
    if (!previous) return;
    pointers.set(event.pointerId, { x: event.clientX, y: event.clientY });
    if (pointers.size === 2) {
      const [a, b] = [...pointers.values()] as [{ x: number; y: number }, { x: number; y: number }];
      const distance = Math.hypot(a.x - b.x, a.y - b.y);
      if (pinch) zoomAt(distance / pinch, (a.x + b.x) / 2, (a.y + b.y) / 2);
      pinch = distance;
      moved += 10;
      return;
    }
    const { scale } = toSvg(event.clientX, event.clientY);
    const dx = event.clientX - previous.x, dy = event.clientY - previous.y;
    moved += Math.abs(dx) + Math.abs(dy);
    if (moved > 4) {
      stage.setPointerCapture(event.pointerId);
      box.x -= dx * scale;
      box.y -= dy * scale;
      apply();
    }
  });
  const release = (event: PointerEvent) => {
    pointers.delete(event.pointerId);
    if (pointers.size < 2) pinch = 0;
  };
  stage.addEventListener('pointerup', release);
  stage.addEventListener('pointercancel', release);
  stage.addEventListener('click', (event) => {
    if (moved > 4) { event.preventDefault(); event.stopPropagation(); }
  }, true);

  root.querySelectorAll<HTMLButtonElement>('.fan-btns button').forEach((button) =>
    button.addEventListener('click', () => {
      const factor = Number(button.dataset.z);
      if (factor) zoomAt(factor); else { box = { ...home }; apply(); }
    }));

  // hledání: přiblíží výseč předka a zvýrazní ji
  const form = root.querySelector<HTMLFormElement>('.fan-search')!;
  form.addEventListener('submit', (event) => {
    event.preventDefault();
    const query = fold(form.querySelector('input')!.value.trim());
    if (!query) return;
    const links = [...svg().querySelectorAll<SVGAElement>('.fan-links a')];
    links.forEach((link) => link.classList.remove('hit'));
    const hits = links.filter((link) => fold(link.querySelector('title')?.textContent ?? '').includes(query));
    if (!hits.length) return;
    hits.forEach((link) => link.classList.add('hit'));
    const area = (hits[0]!.lastElementChild as SVGGraphicsElement).getBBox();
    // na okraji jsou výseče úzké jak vlas a písmo drobné, tam je potřeba blíž
    const far = Math.hypot(area.x + area.width / 2 - 2260, area.y + area.height / 2 - 2260) > 2240;
    const side = Math.max(area.width, area.height) * (far ? 2 : 7);
    box = { x: area.x + area.width / 2 - side / 2, y: area.y + area.height / 2 - side / 2, w: side, h: side };
    apply();
  });

  reset();
  const view: FanView = {
    show(slots) {
      stage.innerHTML = fanSvg(slots, lines, { link: true, compact: false });
      root.querySelector('datalist')!.innerHTML = fanNames(slots)
        .map(({ name }) => `<option value="${escapeHtml(name)}"></option>`).join('');
      reset();
    },
  };
  views.set(root, view);
  return view;
}

/** Jména do našeptávače: jen ti, na které jde kliknout, bez výchozí osoby. */
/** Každé jméno jednou, i s tím, čí je. */
export const fanNames = (slots: Slot[]): { id: string; name: string }[] => [...new Map(slots
  .filter((slot) => slot.number > 1 && slot.person.id !== null)
  .map((slot) => [slot.person.name, { id: slot.person.id!, name: slot.person.name }])).values()]
  .sort((a, b) => a.name.localeCompare(b.name, 'cs'));
