"""Find conservative cell and card boundaries in a document raster."""

from collections import Counter, defaultdict
from dataclasses import dataclass

import cv2
import numpy as np


@dataclass(frozen=True)
class Box:
    x0: int
    y0: int
    x1: int
    y1: int

    @property
    def center(self):
        return (self.x0 + self.x1) / 2

    def contains_x(self, x):
        return self.x0 < x < self.x1

    def crop(self, img):
        return img[self.y0 : self.y1, self.x0 : self.x1]

    def json(self):
        return [self.x0, self.y0, self.x1, self.y1]


def bounds(boxes):
    return Box(
        min(b.x0 for b in boxes),
        min(b.y0 for b in boxes),
        max(b.x1 for b in boxes),
        max(b.y1 for b in boxes),
    )


def colors(img, stride=8):
    sample = img[::stride, ::stride].reshape(-1, 3).tolist()
    return [
        c
        for c, n in Counter(map(tuple, sample)).most_common(15)
        if n / len(sample) >= 0.003
    ]


def rectangles(image, color, minimum_width, minimum_height, fill=0.6):
    mask = cv2.inRange(image, color, color)
    _, _, stats, _ = cv2.connectedComponentsWithStats(mask)
    return [
        Box(int(x), int(y), int(x + w), int(y + h))
        for x, y, w, h, area in stats[1:]
        if w >= minimum_width and h >= minimum_height and area >= fill * w * h
    ]


def by_top(boxes, slop=3):
    rows = []
    for b in sorted(boxes, key=lambda b: (b.y0, b.x0)):
        if not rows or b.y0 - rows[-1][0].y0 > slop:
            rows.append([])
        rows[-1].append(b)
    return [sorted(r, key=lambda b: b.x0) for r in rows]


def filled_tables(img):
    """Require truly recurring body columns and overlapping filled header boxes."""
    h, w = img.shape[:2]
    palette = colors(img)
    gray = [c for c in palette if max(c) - min(c) <= 12 and 175 <= min(c) <= 247]
    dark = [c for c in palette if max(c) - min(c) >= 55 and min(c) <= 110]
    if not gray or not dark:
        return None
    candidates = []
    for color in gray:
        body = [
            r
            for r in by_top(rectangles(img, color, w // 48, h // 115))
            if len(r) >= 5 and r[-1].x1 - r[0].x0 >= w * 0.40
        ]
        templates = defaultdict(list)
        for r in body:
            templates[len(r)].append(r)
        for rows in templates.values():
            first = rows[0]
            rows = [
                r
                for r in rows
                if all(
                    abs(a.x0 - b.x0) <= 4 and abs(a.x1 - b.x1) <= 4
                    for a, b in zip(r, first)
                )
            ]
            if len(rows) < 3:
                continue
            if any(b[0].y0 - a[0].y1 > h * 0.025 for a, b in zip(rows, rows[1:])):
                continue
            for header_color in dark:
                header = [
                    b
                    for b in rectangles(img, header_color, w // 50, h // 125)
                    if first[0].y0 - h * 0.26 < b.y0 < b.y1 <= first[0].y0
                    and first[0].x0 - 4 <= b.x0 < b.x1 <= first[-1].x1 + 4
                ]
                if not header or first[0].y0 - max(b.y1 for b in header) > h * 0.015:
                    continue
                paths = [
                    sorted(
                        [p for p in header if p.contains_x(b.center)],
                        key=lambda p: p.y0,
                    )
                    for b in first[1:]
                ]
                if any(
                    not path or any(a.y1 > b.y0 + 3 for a, b in zip(path, path[1:]))
                    for path in paths
                ):
                    continue
                if any(abs(path[-1].y1 - first[0].y0) > h * 0.018 for path in paths):
                    continue
                if any(
                    any(
                        not any(
                            abs(edge - x) <= 5
                            for col in first
                            for x in (col.x0, col.x1)
                        )
                        for edge in (b.x0, b.x1)
                    )
                    for b in header
                ):
                    continue
                candidates.append((rows, paths))
    return candidates[0] if len(candidates) == 1 else None


def groups(img):
    """Require several filled panels with white child cards visibly inside them."""
    h, w = img.shape[:2]
    scaled = np.ascontiguousarray(img[::4, ::4])
    palette = colors(scaled, 2)
    panels = []
    for color in palette:
        if not (170 <= min(color) <= 244 and max(color) - min(color) >= 6):
            continue
        boxes = rectangles(scaled, color, max(12, w // 32), max(12, h // 50), fill=0.16)
        panels.extend(
            Box(b.x0 * 4, b.y0 * 4, b.x1 * 4, b.y1 * 4)
            for b in boxes
            if (b.x1 - b.x0) * 4 <= w * 0.72 and (b.y1 - b.y0) * 4 <= h * 0.48
        )
    result = []
    for b in panels:
        crop = b.crop(img)
        white = cv2.inRange(crop, (250, 250, 250), (255, 255, 255))
        _, _, stats, _ = cv2.connectedComponentsWithStats(white)
        cards = [
            Box(
                int(b.x0 + x + 2),
                int(b.y0 + y + 2),
                int(b.x0 + x + cw - 2),
                int(b.y0 + y + ch - 2),
            )
            for x, y, cw, ch, area in stats[1:]
            if x >= 4
            and y >= 4
            and x + cw <= crop.shape[1] - 4
            and y + ch <= crop.shape[0] - 4
            and cw >= 0.50 * crop.shape[1]
            and ch >= 12
            and area >= 0.57 * cw * ch
        ]
        cards.sort(key=lambda c: c.y0)
        if (
            not cards
            or len(cards) > 8
            or any(a.y1 >= b.y0 for a, b in zip(cards, cards[1:]))
        ):
            continue
        label = Box(b.x0 + 5, b.y0 + 3, b.x1 - 5, cards[0].y0 - 6)
        if label.y1 - label.y0 >= 15:
            result.append((label, cards))
    if len(result) < 3 or sum(len(cards) for _, cards in result) < 6:
        return []
    return sorted(result, key=lambda x: (x[0].y0, x[0].x0))


def ruled_tables(img):
    """Detect a tall ruled header over alternating body bands with shared columns."""
    h, w = img.shape[:2]
    # Vertical and horizontal rulings must physically cross. Keep the ruling hue
    # and reject small decorations or a repeated single divider.
    lo = img.min(2)
    sat = img.max(2) - lo
    ink = ((lo < 170) & (sat > 43)).astype("uint8")
    verts = cv2.morphologyEx(ink, cv2.MORPH_OPEN, np.ones((h // 5, 1), np.uint8))
    horiz = cv2.morphologyEx(ink, cv2.MORPH_OPEN, np.ones((1, w // 3), np.uint8))

    def line_boxes(mask, is_horizontal):
        _, _, stats, _ = cv2.connectedComponentsWithStats(mask)
        boxes = []
        for x, y, width, height, _ in stats[1:]:
            if is_horizontal:
                fits = height <= 12 and width >= w * 0.45
            else:
                fits = width <= 12 and height >= h * 0.27
            if fits:
                boxes.append(Box(int(x), int(y), int(x + width), int(y + height)))
        return boxes

    hs = sorted(line_boxes(horiz, True), key=lambda b: b.y0)
    vs = sorted(line_boxes(verts, False), key=lambda b: b.x0)
    for top in hs:
        cols = [
            v
            for v in vs
            if abs(v.y0 - top.y0) <= 5 and top.x0 - 5 <= v.x0 <= top.x1 + 5
        ]
        if (
            len(cols) < 7
            or abs(cols[0].x0 - top.x0) > 5
            or abs(cols[-1].x1 - top.x1) > 5
        ):
            continue
        floor = min(v.y1 for v in cols)
        bottom = [
            b.y0
            for b in hs
            if abs(b.y0 - floor) <= 5
            and abs(b.x0 - top.x0) <= 5
            and abs(b.x1 - top.x1) <= 5
        ]
        if len(bottom) != 1:
            continue
        if max(v.y1 for v in cols) - floor > 5:
            continue
        headers = [
            b
            for b in hs
            if b.y0 > top.y0 + h * 0.06
            and b.y1 < floor - h * 0.08
            and abs(b.x0 - top.x0) <= 5
            and abs(b.x1 - top.x1) <= 5
        ]
        if not headers:
            continue
        border = headers[0]
        strips = [(a.x1, b.x0) for a, b in zip(cols, cols[1:])]
        if min(b - a for a, b in strips) < 14:
            continue
        # Verify each physical background band along whitespace inside row labels.
        x = strips[0][0] + int((strips[0][1] - strips[0][0]) * 0.78)
        shade = (
            np.median(
                img[border.y1 : bottom[0], x - 3 : x + 4].astype(int), axis=(1, 2)
            )
            < 238
        )
        edges = np.flatnonzero(np.r_[True, shade[:-1] != shade[1:], True]) + border.y1
        if len(edges) < 7:
            continue
        heights = np.diff(edges)
        median = np.median(heights)
        if median < 10 or np.any(np.abs(heights - median) > max(3, median * 0.19)):
            continue
        heads = [Box(a, top.y1, b, border.y0) for a, b in strips]
        rows = [
            [Box(a, int(y0), b, int(y1)) for a, b in strips]
            for y0, y1 in zip(edges, edges[1:])
        ]
        return heads, rows
    return None


def glyphs(img, box, *, light=False, rotation=False):
    crop = box.crop(img)
    if rotation:
        crop = cv2.rotate(crop, cv2.ROTATE_90_CLOCKWISE)
    gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
    if light:
        gray = 255 - gray
    ink = gray < 135
    ink[:2] = False
    ink[-2:] = False
    ink[:, :2] = False
    ink[:, -2:] = False
    present = ink.sum(1) >= max(2, round(crop.shape[1] * 0.007))
    cuts = np.flatnonzero(np.diff(np.r_[False, present, False]))
    result = []
    for y0, y1 in zip(cuts[::2], cuts[1::2]):
        xs = np.flatnonzero(ink[y0:y1].any(0))
        if y1 - y0 < 5 or not len(xs):
            continue
        # Isolated text lines avoid running page OCR and reading adjacent cells.
        segment = gray[y0:y1, xs[0] : xs[-1] + 1]
        segment = cv2.copyMakeBorder(
            segment, 3, 3, 3, 3, cv2.BORDER_CONSTANT, value=255
        )
        result.append(cv2.cvtColor(segment, cv2.COLOR_GRAY2BGR))
    return result
