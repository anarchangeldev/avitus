// Zarovnání generací v pohledu „všichni příbuzní“ (topola, chart: 'relatives').
//
// Knihovna topola skládá rodinu otce a rodinu matky každého předka nad sebe (aby se jejich potomci nepřekrývali), takže
// lidé stejného období končí desítky řádků od sebe. Tady se rozložení přepočítá:
//   1. každá generace má jeden společný řádek (výška podle nejvyšší kartičky v generaci),
//   2. bloky rodin (pár předků a jejich ostatní potomci, jak je topola sestavila) se kladou vedle sebe: každý se postaví
//      nad dítě, a když by se v některém řádku s něčím překrýval, posune se ven – rodina otce doleva, matky doprava.
// Uvnitř bloku zůstává vodorovné rozložení z topoly. Funkce se volá háčkem config.adjustRelativesPositions
// (patches/topola+*.patch) a vrací novou mapu pozic {along, across}.

const NONE = { alongBefore: 0, alongAfter: 0, acrossBefore: 0, acrossAfter: 0 };

export function alignGenerations(stage1: any, measured: any, positions: any, theme: any = {}): any {
  const gs = Number.isFinite(theme.generationSpacing) ? theme.generationSpacing : 0;
  const gap = 2 * (Number.isFinite(theme.siblingSpacing) ? theme.siblingSpacing : 0);
  const nodes = stage1.orderedNodes ?? [];
  if (!nodes.length || !stage1.focusPrimaryRoot) return positions;
  const ext = (id: string) => measured.get(id)?.extents ?? NONE;

  // 1. Řádky generací
  const height = new Map<number, number>();
  for (const n of nodes) {
    const e = ext(n.id);
    height.set(n.generation, Math.max(height.get(n.generation) ?? 0, e.alongBefore + e.alongAfter));
  }
  const generations = [...height.keys()].sort((a, b) => a - b);
  const top = new Map<number, number>();
  let y = 0;
  for (const g of generations) {
    top.set(g, y);
    y += height.get(g)! + gs;
  }
  const generationOf = new Map<string, number>(nodes.map((n: any) => [n.id, n.generation]));

  // 2. bloky: kořen, uzly, vodorovné polohy vůči kořeni
  const blocks = new Map<string, any>();
  const inBlock = new Set();
  for (const b of stage1.postOrderBlocks ?? []) {
    const ids = b.bfsNodes.map((n: any) => n.id);
    ids.forEach((id: string) => inBlock.add(id));
    blocks.set(b.skeletonId, { blk: b, root: b.primaryRootNode.id, ids });
  }
  const focus = { root: stage1.focusPrimaryRoot.id, ids: nodes.map((n: any) => n.id).filter((id: string) => !inBlock.has(id)) };
  const relative = (block: any): Map<string, number> => {
    const k = positions.get(block.root)?.across ?? 0;
    return new Map<string, number>(block.ids.map((id: string) => [id, (positions.get(id)?.across ?? 0) - k]));
  };
  const outline = (block: any, rel: Map<string, number>) => {
    const o = new Map<number, [number, number]>();
    for (const id of block.ids) {
      const e = ext(id), g = generationOf.get(id)!, x = rel.get(id)!;
      const [lo, hi] = o.get(g) ?? [Infinity, -Infinity];
      o.set(g, [Math.min(lo, x - e.acrossBefore), Math.max(hi, x + e.acrossAfter)]);
    }
    return o;
  };

  const taken = new Map<number, [number, number][]>();  // generace → [[od, do], …]
  const result = new Map<string, { along: number; across: number }>();
  const place = (block: any, rel: Map<string, number>, shift: number) => {
    for (const id of block.ids) {
      result.set(id, { along: top.get(generationOf.get(id)!)! + ext(id).alongBefore, across: shift + rel.get(id)! });
    }
    for (const [g, [lo, hi]] of outline(block, rel)) (taken.get(g) ?? taken.set(g, []).get(g)!).push([lo + shift, hi + shift]);
  };
  /** Nejbližší shift ve směru side (-1 vlevo, +1 vpravo), od kterého se outline s ničím nepřekrývá. */
  const freeShift = (o: Map<number, [number, number]>, shift: number, side: number) => {
    for (let i = 0; i < 100000; i++) {
      let collision = false;
      for (const [g, [lo, hi]] of o) {
        for (const [a, b] of taken.get(g) ?? []) {
          if (lo + shift < b + gap && a < hi + shift + gap) {
            shift = side < 0 ? a - gap - hi : b + gap - lo;
            collision = true;
          }
        }
      }
      if (!collision) return shift;
    }
    return shift;
  };

  // 3. Fokus zůstává, kde ho topola dala; blocks předků se kladou shora dolů od něj.
  const focusRel = new Map<string, number>(focus.ids.map((id: string) => [id, positions.get(id)?.across ?? 0] as [string, number]));
  place(focus, focusRel, 0);
  const queue: any[] = [{ child: focus.root, indi: stage1.focusIndiParentSkeletonId, spouse: stage1.focusSpouseParentSkeletonId }];
  while (queue.length) {
    const { child, indi, spouse } = queue.shift();
    const sides: { block: any; slot: string; side: number }[] = [];
    for (const [skel, slot] of [[indi, 'indiParents'], [spouse, 'spouseParents']] as [string, string][]) {
      const block = skel && blocks.get(skel);
      if (!block) continue;
      const side = block.blk.middle ? (slot === 'indiParents' ? -1 : 1) : block.blk.left ? -1 : 1;
      sides.push({ block, slot, side });
    }
    // Na téže straně nejdřív ten bližší dítěti: vlevo rodina matky (vnitřní), vpravo rodina otce.
    sides.sort((a, b) => (a.side === b.side ? (a.side < 0 ? (a.slot === 'spouseParents' ? -1 : 1) : (a.slot === 'indiParents' ? -1 : 1)) : 0));
    for (const { block, slot, side } of sides) {
      const rel = relative(block);
      const md = measured.get(child), mk = measured.get(block.root);
      const ideal = (result.get(child)?.across ?? 0) + (md?.anchors?.[slot]?.across ?? 0) - (mk?.anchors?.children?.across ?? 0);
      const o = outline(block, rel);
      let shift = freeShift(o, ideal, side);
      if (block.blk.middle) {  // střední předci (rodiče výchozí osoby): kratší shift z obou stran
        const other = freeShift(o, ideal, -side);
        if (Math.abs(other - ideal) < Math.abs(shift - ideal)) shift = other;
      }
      place(block, rel, shift);
      queue.push({ child: block.root, indi: block.blk.indiParentSkeletonId, spouse: block.blk.spouseParentSkeletonId });
    }
  }
  // Uzly, ke kterým se nedošlo (nemělo by nastat): jen srovnat do řádku.
  for (const n of nodes) {
    if (!result.has(n.id)) {
      result.set(n.id, { along: top.get(n.generation)! + ext(n.id).alongBefore, across: positions.get(n.id)?.across ?? 0 });
    }
  }
  return result;
}
