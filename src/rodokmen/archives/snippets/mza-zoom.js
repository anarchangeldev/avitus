async () => {
  const [x0, y0, x1, y1] = [145, 435, 595, 500];   // rohy zápisu na snímku okna (CSS px)
  const vp = viewer.viewport, e = viewer.container.getBoundingClientRect();
  const P = (x, y) => vp.pointFromPixel(new OpenSeadragon.Point(x - e.left, y - e.top));
  const a = P(x0, y0), b = P(x1, y1);
  vp.fitBounds(new OpenSeadragon.Rect(a.x, a.y, b.x - a.x, b.y - a.y), true);
  await new Promise(ok => setTimeout(ok, 5000));
  return location.href;
}
