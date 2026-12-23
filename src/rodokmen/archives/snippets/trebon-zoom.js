async () => {
  const [x0, y0, x1, y1] = [185, 688, 590, 795];   // rohy zápisu na snímku okna (CSS px)
  const f = document.querySelector('iframe[name=ram_obsah]'), d = f.contentDocument, vp = f.contentWindow.Z.Viewport;
  if (!d.getElementById('rodokmen-skryj')) d.head.insertAdjacentHTML('beforeend',
    '<style id="rodokmen-skryj">#navigat_b,#thumbs_b{display:none!important}</style>');
  const r = f.getBoundingClientRect(), z = vp.getZoom(), c = vp.calculateCurrentCenterCoordinates();
  const W = vp.getViewW(), H = vp.getViewH();
  const obr = (x, y) => ({x: (x - r.left - W / 2) / z + c.x, y: (y - r.top - H / 2) / z + c.y});
  const a = obr(x0, y0), b = obr(x1, y1);
  vp.zoomAndPanToView((a.x + b.x) / 2, (a.y + b.y) / 2, Math.min(W / (b.x - a.x), H / (b.y - a.y)));
  await new Promise(ok => setTimeout(ok, 6000));
  return location.href;
}
