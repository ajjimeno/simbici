"""Crown metrics from a picture of one tree against the sky, scale-free.
porosity: sky inside the crown's silhouette; solidity: silhouette / its convex hull;
rough: outline length / hull outline length; lumcv: light-and-shade spread in the crown;
all over the crown's top part (its top down 0.45 of its width), the crown scaled to 240 px wide."""
import sys, json, numpy as np
from PIL import Image
from scipy import ndimage as nd
from scipy.spatial import ConvexHull
def tree_mask(a):
    r, g, b = a[..., 0], a[..., 1], a[..., 2]; L = 0.299 * r + 0.587 * g + 0.114 * b
    mx, mn = np.maximum(np.maximum(r, g), b), np.minimum(np.minimum(r, g), b)
    sat = (mx - mn) / np.maximum(mx, 1)
    # blue sky: much bluer than red (grey-green gum leaves are barely); cloud: bright and grey
    sky = ((b > r + 28) & (b > g + 2)) | ((L > 170) & (sat < 0.16))
    return ~sky, L
def metrics(path, box=(0, 0, 1, 1)):
    im = Image.open(path).convert('RGB'); w, h = im.size
    im = im.crop((int(box[0] * w), int(box[1] * h), int(box[2] * w), int(box[3] * h)))
    a = np.asarray(im).astype(float); m, L = tree_mask(a)
    m = nd.binary_opening(m, iterations=1)
    lab, n = nd.label(m)
    if n == 0: return None
    sizes = nd.sum(m, lab, range(1, n + 1)); big = lab == (1 + int(np.argmax(sizes)))
    ys, xs = np.nonzero(big); x0, x1, y0 = xs.min(), xs.max(), ys.min()
    W = x1 - x0 + 1; y1 = min(m.shape[0], y0 + int(0.45 * W))
    sub = m[y0:y1, x0:x1 + 1].astype(float); Ls = L[y0:y1, x0:x1 + 1]
    k = 240 / W
    sm = np.asarray(Image.fromarray((sub * 255).astype(np.uint8)).resize((240, max(8, int(sub.shape[0] * k))), Image.BOX)) > 127
    Lr = np.asarray(Image.fromarray(Ls.astype(np.uint8)).resize(sm.shape[::-1], Image.BOX)).astype(float)
    sil = nd.binary_fill_holes(nd.binary_closing(sm, iterations=2))
    lab2, n2 = nd.label(sil); sizes2 = nd.sum(sil, lab2, range(1, n2 + 1)); sil = lab2 == (1 + int(np.argmax(sizes2)))
    por = 1 - (sm & sil).sum() / sil.sum()
    pts = np.argwhere(sil)
    hull = ConvexHull(pts)
    solidity = sil.sum() / hull.volume
    edge = sil & ~nd.binary_erosion(sil)
    # (the bottom cut is a straight line in both: leave it out of the outline)
    edge[-2:, :] = False
    rough = edge.sum() / (hull.area - 240 * 0.9)
    tl = Lr[sm & sil]
    return dict(porosity=round(float(por), 3), solidity=round(float(solidity), 3), rough=round(float(rough), 3),
                lumcv=round(float(tl.std() / max(1, tl.mean())), 3), rows=int(sm.shape[0]))
if __name__ == '__main__':
    box = tuple(map(float, sys.argv[2].split(','))) if len(sys.argv) > 2 else (0, 0, 1, 1)
    print(json.dumps(metrics(sys.argv[1], box)))
