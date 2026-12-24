"""Resistance of real copper between two sets of pads, for power.py.

A job: {"step": mm, "layers": [{"sheet": mOhm per square, "shapes": [[outline, hole, ...], ...]}, ...],
"links": [[x, y, first layer, last layer, mOhm], ...], "from": [[layer, [outline, ...]], ...], "to": the same}, one per pad.
Copper becomes a grid of square cells. 1 A enters evenly over the pads at one end and leaves evenly over the pads at the
other, as it does under a soldered pin. The difference between the mean voltages of the two ends is the resistance.
"""
import numpy as np
from PIL import Image, ImageDraw
from scipy.sparse import coo_matrix, diags
from scipy.sparse.csgraph import connected_components
from scipy.sparse.linalg import spsolve


def solve(job):
    step = job["step"]
    points = np.array([p for layer in job["layers"] for shape in layer["shapes"] for ring in shape for p in ring])
    x0, y0 = points.min(0) - step
    wide, high = (np.ceil((points.max(0) - (x0, y0)) / step).astype(int) + 2).tolist()
    index, total, rows, cols, values = [], 0, [], [], []

    def mask(shapes):
        covered = np.zeros((high, wide), bool)
        for shape in shapes:
            picture = Image.new("1", (4 * wide, 4 * high))  # finer than the grid, because Pillow draws edges too wide
            pen = ImageDraw.Draw(picture)
            for n, ring in enumerate(shape):
                pen.polygon([(4 * (x - x0) / step - .5, 4 * (y - y0) / step - .5) for x, y in ring], fill=int(n == 0))
            covered |= np.array(picture)[2::4, 2::4]
        return covered

    for layer in job["layers"]:
        copper = mask(layer["shapes"])
        cells = np.full(copper.shape, -1)
        cells[copper] = np.arange(total, total + copper.sum())
        total += int(copper.sum())
        index.append(cells)
        for a, b in ((cells[:, :-1], cells[:, 1:]), (cells[:-1], cells[1:])):
            joined = (a >= 0) & (b >= 0)
            rows.append(a[joined]), cols.append(b[joined]), values.append(np.full(joined.sum(), 1 / layer["sheet"]))

    def cell(x, y, layer):
        i, j = int((y - y0) / step), int((x - x0) / step)
        if not (0 <= i < high and 0 <= j < wide):
            return -1
        near = index[layer][max(i - 2, 0):i + 3, max(j - 2, 0):j + 3]
        return int(near.max()) if index[layer][i, j] < 0 else int(index[layer][i, j])

    for x, y, first, last, ohms in job["links"]:
        a, b = cell(x, y, first), cell(x, y, last)
        if a >= 0 and b >= 0:
            rows.append([a]), cols.append([b]), values.append([1 / ohms])
    rows, cols, values = map(np.concatenate, (rows, cols, values))
    graph = coo_matrix((np.r_[values, values], (np.r_[rows, cols], np.r_[cols, rows])), shape=(total, total)).tocsr()
    middle = lambda pad: [(min(q[n] for q in pad[1][0]) + max(q[n] for q in pad[1][0])) / 2 for n in (0, 1)]
    ends = []
    for k in ("from", "to"):
        under = [index[pad[0]][mask([pad[1]]) & (index[pad[0]] >= 0)] for pad in job[k]]
        # a pad narrower than a coarse grid can miss every cell, so take the one at its middle
        under = [u if len(u) else np.array([c for c in [cell(*middle(pad), pad[0])] if c >= 0], int) for u, pad in zip(under, job[k])]
        if not all(len(u) for u in under):
            return {"open": True}
        ends.append(np.unique(np.concatenate(under)))
    _, piece = connected_components(graph)
    if len(set(piece[np.r_[ends[0], ends[1]]])) != 1:
        return {"open": True}
    part = np.flatnonzero(piece == piece[ends[0][0]])
    volts, amps = np.zeros(total), np.zeros(total)
    amps[ends[0]] += 1 / len(ends[0])
    amps[ends[1]] -= 1 / len(ends[1])
    laplace = (diags(np.asarray(graph.sum(1)).ravel()) - graph).tocsr()
    free = part[1:]  # the first cell is the zero of the voltage
    volts[free] = spsolve(laplace[free][:, free].tocsc(), amps[free])
    drop = float(volts[ends[0]].mean() - volts[ends[1]].mean())
    # Loss at each end's pins: from the pad to the copper 1.5 mm out, where a narrow chip pin shows
    pins = []
    for k, own in zip(("from", "to"), ends):
        ring = np.zeros(total, bool)
        for layer, pad in job[k]:
            xs, ys = [p[0] for p in pad[0]], [p[1] for p in pad[0]]
            gx, gy = x0 + (np.arange(wide) + .5) * step, y0 + (np.arange(high) + .5) * step
            dx = np.maximum(np.maximum(min(xs) - gx, gx - max(xs)), 0)
            dy = np.maximum(np.maximum(min(ys) - gy, gy - max(ys)), 0)
            away = np.hypot(dx[None, :], dy[:, None])
            hit = index[layer][(away >= 1.5) & (away < 1.5 + 1.5 * step)]
            ring[hit[hit >= 0]] = True
        ring &= piece == piece[ends[0][0]]
        pins.append(float(abs(volts[own].mean() - volts[ring].mean())) if ring.any() else 0.0)
    # Hottest spot: the steepest voltage slope outside the pads, on any layer
    where, steep = None, 0
    for n, cells in enumerate(index):
        for a, b, dy, dx in ((cells[:, :-1], cells[:, 1:], .5, 1), (cells[:-1], cells[1:], 1, .5)):
            joined = (a >= 0) & (b >= 0)
            flow = np.where(joined, abs(volts[a] - volts[b]) / job["layers"][n]["sheet"], 0)
            for pad in job["from"] + job["to"]:  # current crowds at every pad, so look elsewhere
                x, y = middle(pad)
                i, j, r = int((y - y0) / step), int((x - x0) / step), int(2 / step)
                flow[max(i - r, 0):i + r, max(j - r, 0):j + r] = 0
            if flow.max() > steep:
                steep = float(flow.max())
                i, j = np.unravel_index(flow.argmax(), flow.shape)
                where = [n, round(float(x0 + (j + dx) * step), 1), round(float(y0 + (i + dy) * step), 1)]
    return {"milliohms": drop, "narrowest": where, "share_per_mm": steep / step, "pins": pins}

