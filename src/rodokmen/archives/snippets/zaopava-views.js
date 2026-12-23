await new Promise(r => setTimeout(r, 3000));
const z = 0.5;   // 1 = plné rozlišení (4× víc dlaždic), jen na těžko čitelné místo
const [W, H, vw, vh] = [Z.imageW, Z.imageH, Z.viewerW, Z.viewerH];
const sx = vw / z, sy = vh / z, nx = Math.ceil(W / sx), ny = Math.ceil(H / sy);
const stred = (n, i, s, D) => n === 1 ? D / 2 : Math.min(D - s / 2, s / 2 + i * s);
for (let j = 0; j < ny; j++) for (let i = 0; i < nx; i++) {
  Z.Viewport.zoomAndPanToView(stred(nx, i, sx, W), stred(ny, j, sy, H), z);
  await new Promise(r => setTimeout(r, 2500));
}
[Z.imagePath, W + 'x' + H, nx * ny + ' pohledů']
