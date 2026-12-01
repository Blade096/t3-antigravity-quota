#!/usr/bin/env node
/**
 * Reproducible builder for the T3 Code Antigravity HTTP Quota theme
 * (`themes/t3-default-antigravity.json`).
 *
 * Generates zero-dependency COLRv0 + CPAL + GSUB OpenType WOFF fonts that turn
 * the 10 Unicode meter blocks (`🟩`/`🟨`/`🟥`/`⬜` + inline pace slot) emitted by
 * `agy-usage-http.py` into T3 Code's signature Antigravity purple (#8c7bd1) pooled
 * progress bars with 135° diagonal hatching and 6px pace cutout, in both light and
 * dark modes, with automatic `:lang(...)` localization matching T3 Code's UI locale.
 */

import fs from "node:fs";
import path from "node:path";
import zlib from "node:zlib";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(__dirname, "..");

function u16(v) { const b = Buffer.alloc(2); b.writeUInt16BE(v & 0xffff, 0); return b; }
function s16(v) { const b = Buffer.alloc(2); b.writeInt16BE(v, 0); return b; }
function u32(v) { const b = Buffer.alloc(4); b.writeUInt32BE(v >>> 0, 0); return b; }
function tagBuf(s) { return Buffer.from(s, "ascii"); }
function pad4(buf) { const r = buf.length % 4; return r === 0 ? buf : Buffer.concat([buf, Buffer.alloc(4 - r)]); }
function checksum(buf) {
  const p = pad4(buf);
  let sum = 0;
  for (let i = 0; i < p.length; i += 4) sum = (sum + p.readUInt32BE(i)) >>> 0;
  return sum;
}

function roundedRectContour(x0, y0, x1, y1, r) {
  const w = x1 - x0;
  const h = y1 - y0;
  if (w <= 0 || h <= 0) return [];
  const rad = Math.max(0, Math.min(r, Math.floor(w / 2), Math.floor(h / 2)));
  if (rad <= 0) return [[x0, y0, 1], [x0, y1, 1], [x1, y1, 1], [x1, y0, 1]];
  return [
    [x0 + rad, y0, 1], [x0, y0, 0], [x0, y0 + rad, 1],
    [x0, y1 - rad, 1], [x0, y1, 0], [x0 + rad, y1, 1],
    [x1 - rad, y1, 1], [x1, y1, 0], [x1, y1 - rad, 1],
    [x1, y0 + rad, 1], [x1, y0, 0], [x1 - rad, y0, 1],
  ];
}

function hatchContours(x0, y0, x1, y1, stripeWidth, pitch) {
  const contours = [];
  const h = y1 - y0;
  const kStart = Math.floor((x0 - h) / pitch) - 1;
  const kEnd = Math.ceil(x1 / pitch) + 1;
  for (let k = kStart; k <= kEnd; k++) {
    const a = k * pitch;
    const b = a + stripeWidth;
    let poly = [[x0, y0], [x0, y1], [x1, y1], [x1, y0]];
    const clip = (pts, insideFn, intersectFn) => {
      const out = [];
      for (let i = 0; i < pts.length; i++) {
        const curr = pts[i];
        const prev = pts[(i + pts.length - 1) % pts.length];
        if (insideFn(curr)) {
          if (!insideFn(prev)) out.push(intersectFn(prev, curr));
          out.push(curr);
        } else if (insideFn(prev)) {
          out.push(intersectFn(prev, curr));
        }
      }
      return out;
    };
    const val = (p) => p[0] - (p[1] - y0);
    const inter = (limit) => (p1, p2) => {
      const v1 = val(p1) - limit;
      const v2 = val(p2) - limit;
      const t = v1 / (v1 - v2);
      return [p1[0] + t * (p2[0] - p1[0]), p1[1] + t * (p2[1] - p1[1])];
    };
    poly = clip(poly, (p) => val(p) >= a, inter(a));
    if (poly.length < 3) continue;
    poly = clip(poly, (p) => val(p) <= b, inter(b));
    if (poly.length < 3) continue;
    const dedup = [];
    for (const [x, y] of poly) {
      const pt = [Math.round(x), Math.round(y), 1];
      const last = dedup[dedup.length - 1];
      if (!last || last[0] !== pt[0] || last[1] !== pt[1]) dedup.push(pt);
    }
    if (dedup.length >= 2 && dedup[0][0] === dedup[dedup.length - 1][0] && dedup[0][1] === dedup[dedup.length - 1][1]) {
      dedup.pop();
    }
    if (dedup.length >= 3) contours.push(dedup);
  }
  return contours;
}

function encodeSimpleGlyph(contours) {
  if (!contours || contours.length === 0) return { buf: Buffer.alloc(0), xMin: 0 };
  let xMin = Infinity, yMin = Infinity, xMax = -Infinity, yMax = -Infinity;
  const endPts = [];
  const allPts = [];
  for (const c of contours) {
    for (const p of c) {
      if (p[0] < xMin) xMin = p[0];
      if (p[0] > xMax) xMax = p[0];
      if (p[1] < yMin) yMin = p[1];
      if (p[1] > yMax) yMax = p[1];
      allPts.push(p);
    }
    endPts.push(allPts.length - 1);
  }
  const flags = [];
  const xs = [];
  const ys = [];
  let px = 0, py = 0;
  for (const [x, y, onCurve] of allPts) {
    const dx = x - px, dy = y - py;
    px = x; py = y;
    let f = onCurve ? 0x01 : 0x00;
    if (dx === 0) f |= 0x10;
    else if (dx >= -255 && dx <= 255) { f |= 0x02 | (dx > 0 ? 0x10 : 0); xs.push(Buffer.from([Math.abs(dx)])); }
    else xs.push(s16(dx));
    if (dy === 0) f |= 0x20;
    else if (dy >= -255 && dy <= 255) { f |= 0x04 | (dy > 0 ? 0x20 : 0); ys.push(Buffer.from([Math.abs(dy)])); }
    else ys.push(s16(dy));
    flags.push(f);
  }
  return {
    buf: pad4(Buffer.concat([
      s16(contours.length), s16(xMin), s16(yMin), s16(xMax), s16(yMax),
      ...endPts.map(u16), u16(0), Buffer.from(flags), ...xs, ...ys,
    ])),
    xMin,
  };
}

function buildWoffFont({ familyName, barX0, barX1, barY0, barY1, radius, stripeW, pitch, palette, advanceWidth = 0 }) {
  const UPM = 280;
  const ASCENDER = 235;
  const DESCENDER = -56;
  const glyphs = [];
  const widths = [];
  const addGlyph = (contours, adv = 0) => {
    const id = glyphs.length;
    const { buf, xMin } = encodeSimpleGlyph(contours);
    glyphs.push({ contours, buf, xMin });
    widths.push(adv);
    return id;
  };

  addGlyph([], UPM); // 0 .notdef
  addGlyph([], UPM); // 1 green / █     (U+1F7E9 🟩, U+2588 █)
  addGlyph([], UPM); // 2 yellow        (U+1F7E8 🟨)
  addGlyph([], UPM); // 3 red           (U+1F7E5 🟥)
  addGlyph([], UPM); // 4 empty / ░     (U+2B1C  ⬜, U+2591 ░)
  addGlyph([], UPM); // 5 filled+odd    (U+2B1B  ⬛)  pace = (slot*2 + 1)/20
  addGlyph([], UPM); // 6 filled+even   (U+1F7E6 🟦)  pace = (slot*2 + 2)/20
  addGlyph([], UPM); // 7 empty+odd     (U+1F7EA 🟪)  pace = (slot*2 + 1)/20
  addGlyph([], UPM); // 8 empty+even    (U+1F7EB 🟫)  pace = (slot*2 + 2)/20
  addGlyph([], 0);   // 9 invis odd     (U+200C ZWNJ) pace = (slot*2 + 1)/20 inside █/░
  addGlyph([], 0);   // 10 invis even   (U+200D ZWJ)  pace = (slot*2 + 2)/20 inside █/░
  addGlyph([], 0);   // 11 en-space     (U+2002)      collapsed to 0px in themed bar mode

  const G_TRACK = addGlyph([roundedRectContour(barX0, barY0, barX1, barY1, radius)], advanceWidth);
  // Inset hatch by full radius so diagonals never bleed past rounded corners
  const G_HATCH = addGlyph(
    hatchContours(barX0 + radius, barY0, barX1 - radius, barY1, stripeW, pitch),
    advanceWidth,
  );
  const G_FILLS = [null];
  for (let i = 1; i <= 10; i++) {
    const fx1 = Math.round(barX0 + ((barX1 - barX0) * i) / 10);
    G_FILLS.push(addGlyph([roundedRectContour(barX0, barY0, fx1, barY1, radius)], advanceWidth));
  }

  // Pace marker layer glyphs for 19 steps (5%..95%, step = p / 20)
  // Native PR #22408: 6px cutout (haloHalfW=60 -> 3px each side) + 2px tick (tickHalfW=20 -> 1px each side)
  const isCompact = advanceWidth > 0;
  const haloHalfW = isCompact ? 34 : 60;
  const tickHalfW = isCompact ? 14 : 20;
  const tickInsetY = isCompact ? 18 : 40;
  const tickRad = isCompact ? 14 : 20;
  const G_PACE_HALO = [null];
  const G_PACE_TICK = [null];
  for (let p = 1; p <= 19; p++) {
    const cx = Math.round(barX0 + ((barX1 - barX0) * p) / 20);
    G_PACE_HALO.push(addGlyph([roundedRectContour(cx - haloHalfW, barY0, cx + haloHalfW, barY1, 0)], advanceWidth));
    G_PACE_TICK.push(
      addGlyph([roundedRectContour(cx - tickHalfW, barY0 + tickInsetY, cx + tickHalfW, barY1 - tickInsetY, tickRad)], advanceWidth),
    );
  }

  // Single atomic COLRv0 base glyph per (filled 0..10, pace 0..19) -> 220 base glyphs
  const G_BAR = [];
  for (let filled = 0; filled <= 10; filled++) {
    const row = [];
    for (let pace = 0; pace <= 19; pace++) {
      row.push(addGlyph([], advanceWidth));
    }
    G_BAR.push(row);
  }

  const numGlyphs = glyphs.length;
  const locaParts = [], glyfParts = [];
  let gOff = 0;
  for (const g of glyphs) { locaParts.push(u32(gOff)); glyfParts.push(g.buf); gOff += g.buf.length; }
  locaParts.push(u32(gOff));
  const glyf = Buffer.concat(glyfParts);
  const loca = Buffer.concat(locaParts);

  let maxPts = 0, maxContours = 0;
  for (const g of glyphs) {
    maxContours = Math.max(maxContours, g.contours.length);
    maxPts = Math.max(maxPts, g.contours.reduce((a, c) => a + c.length, 0));
  }
  const maxp = Buffer.concat([
    u32(0x00010000), u16(numGlyphs), u16(maxPts), u16(maxContours),
    u16(0), u16(0), u16(1), u16(0), u16(0), u16(0), u16(0), u16(0), u16(0), u16(0), u16(0),
  ]);

  const head = Buffer.alloc(54);
  head.writeUInt32BE(0x00010000, 0);
  head.writeUInt32BE(0x00010000, 4);
  head.writeUInt32BE(0x5f0f3cf5, 12);
  head.writeUInt16BE(0x000b, 16);
  head.writeUInt16BE(UPM, 18);
  head.writeInt16BE(barX0, 36);
  head.writeInt16BE(barY0, 38);
  head.writeInt16BE(barX1, 40);
  head.writeInt16BE(barY1, 42);
  head.writeUInt16BE(8, 46);
  head.writeInt16BE(2, 48);
  head.writeInt16BE(1, 50);

  const hhea = Buffer.alloc(36);
  hhea.writeUInt32BE(0x00010000, 0);
  hhea.writeInt16BE(ASCENDER, 4);
  hhea.writeInt16BE(DESCENDER, 6);
  hhea.writeUInt16BE(Math.max(UPM, advanceWidth), 10);
  hhea.writeInt16BE(barX0, 12);
  hhea.writeInt16BE(barX1, 16);
  hhea.writeInt16BE(1, 18);
  hhea.writeUInt16BE(numGlyphs, 34);

  // Use exact glyph xMin as lsb so CoreText/DirectWrite never shift glyphs horizontally!
  const hmtx = Buffer.concat(widths.map((w, i) => Buffer.concat([u16(w), s16(glyphs[i].xMin)])));

  const os2 = Buffer.alloc(96);
  os2.writeUInt16BE(4, 0);
  os2.writeInt16BE(UPM, 2);
  os2.writeUInt16BE(400, 4);
  os2.writeUInt16BE(5, 6);
  os2.writeInt16BE(350, 10); os2.writeInt16BE(350, 12);
  os2.writeInt16BE(350, 18); os2.writeInt16BE(350, 20);
  os2.writeInt16BE(25, 26); os2.writeInt16BE(150, 28);
  os2.write("T3AG", 58, "ascii");
  os2.writeUInt16BE(0x0040, 62);
  os2.writeUInt16BE(0x2002, 64);
  os2.writeUInt16BE(0xffff, 66);
  os2.writeInt16BE(ASCENDER, 68);
  os2.writeInt16BE(DESCENDER, 70);
  os2.writeUInt16BE(ASCENDER, 74);
  os2.writeUInt16BE(Math.abs(DESCENDER), 76);
  os2.writeInt16BE(250, 86);
  os2.writeInt16BE(350, 88);

  const post = Buffer.alloc(32);
  post.writeUInt32BE(0x00030000, 0);

  const nameRecords = [[1, familyName], [2, "Regular"], [4, familyName], [6, familyName.replace(/[^A-Za-z0-9]/g, "")]];
  const strBufs = nameRecords.map(([, s]) => {
    const b = Buffer.alloc(s.length * 2);
    for (let i = 0; i < s.length; i++) b.writeUInt16BE(s.charCodeAt(i), i * 2);
    return b;
  });
  let strOff = 0;
  const recBufs = nameRecords.map(([id], i) => {
    const sb = strBufs[i];
    const r = Buffer.concat([u16(3), u16(1), u16(0x0409), u16(id), u16(sb.length), u16(strOff)]);
    strOff += sb.length;
    return r;
  });
  const name = Buffer.concat([u16(0), u16(nameRecords.length), u16(6 + nameRecords.length * 12), ...recBufs, ...strBufs]);

  const groups = [
    [0x2002, 0x2002, 11],
    [0x200c, 0x200c, 9],
    [0x200d, 0x200d, 10],
    [0x2588, 0x2588, 1],
    [0x2591, 0x2591, 4],
    [0x2b1b, 0x2b1b, 5],
    [0x2b1c, 0x2b1c, 4],
    [0x1f7e5, 0x1f7e5, 3],
    [0x1f7e6, 0x1f7e6, 6],
    [0x1f7e8, 0x1f7e8, 2],
    [0x1f7e9, 0x1f7e9, 1],
    [0x1f7ea, 0x1f7ea, 7],
    [0x1f7eb, 0x1f7eb, 8],
  ];
  const fmt12 = Buffer.concat([u16(12), u16(0), u32(16 + groups.length * 12), u32(0), u32(groups.length), ...groups.flatMap(([s, e, g]) => [u32(s), u32(e), u32(g)])]);
  const cmap = Buffer.concat([u16(0), u16(2), u16(0), u16(4), u32(20), u16(3), u16(10), u32(20), fmt12]);

  const hexToBGRA = (hex) => {
    const v = parseInt(hex.replace("#", ""), 16);
    return Buffer.from([v & 0xff, (v >> 8) & 0xff, (v >> 16) & 0xff, 0xff]);
  };
  const cpal = Buffer.concat([u16(0), u16(palette.length), u16(1), u16(palette.length), u32(14), u16(0), ...palette.map(hexToBGRA)]);

  const baseRecs = [], layerRecs = [];
  for (let filled = 0; filled <= 10; filled++) {
    for (let pace = 0; pace <= 19; pace++) {
      const fl = layerRecs.length;
      layerRecs.push([G_TRACK, 0]);
      if (filled < 10) layerRecs.push([G_HATCH, 1]);
      if (filled > 0) layerRecs.push([G_FILLS[filled], 2]);
      if (pace > 0) {
        layerRecs.push([G_PACE_HALO[pace], 3]);
        layerRecs.push([G_PACE_TICK[pace], 4]);
      }
      baseRecs.push([G_BAR[filled][pace], fl, layerRecs.length - fl]);
    }
  }
  baseRecs.sort((a, b) => a[0] - b[0]);
  const colr = Buffer.concat([
    u16(0), u16(baseRecs.length), u32(14), u32(14 + baseRecs.length * 6), u16(layerRecs.length),
    ...baseRecs.flatMap(([g, fl, nl]) => [u16(g), u16(fl), u16(nl)]),
    ...layerRecs.flatMap(([g, pi]) => [u16(g), u16(pi)]),
  ]);

  const l0Cov = Buffer.concat([u16(1), u16(2), u16(2), u16(3)]);
  const l0Subs = [1, 1];
  const l0CovOffset = 6 + l0Subs.length * 2; // SingleSubstFormat2: format(2) + covOff(2) + count(2) + subs(2*N)
  const lookup0 = Buffer.concat([
    u16(1), u16(0), u16(1), u16(8),
    u16(2), u16(l0CovOffset), u16(l0Subs.length), ...l0Subs.map(u16), l0Cov,
  ]);

  const buildLigSet = (ligs) => {
    ligs.sort((a, b) => b[1].length - a[1].length);
    let off = 2 + ligs.length * 2;
    const offs = [], bufs = [];
    for (const [ligGlyph, comps] of ligs) {
      offs.push(u16(off));
      const lb = Buffer.concat([u16(ligGlyph), u16(comps.length + 1), ...comps.map(u16)]);
      bufs.push(lb);
      off += lb.length;
    }
    return Buffer.concat([u16(ligs.length), ...offs, ...bufs]);
  };

  // Lookup 1 (only 4 ligatures!): fold monochrome block + invisible pace marker
  // (█+U+200C -> gid 5, █+U+200D -> gid 6, ░+U+200C -> gid 7, ░+U+200D -> gid 8)
  // so Lookup 2 reuses the exact same 220 10-glyph bar ligatures for BOTH Option A (`bars`) and `theme`!
  const l1bSets = [
    buildLigSet([[5, [9]], [6, [10]]]),
    buildLigSet([[7, [9]], [8, [10]]]),
  ];
  const l1bCov = Buffer.concat([u16(1), u16(2), u16(1), u16(4)]);
  const l1bHdr = 6 + l1bSets.length * 2;
  const l1bSub = Buffer.concat([
    u16(1), u16(l1bHdr), u16(l1bSets.length),
    u16(l1bHdr + l1bCov.length), u16(l1bHdr + l1bCov.length + l1bSets[0].length),
    l1bCov, ...l1bSets,
  ]);
  const lookup1Fold = Buffer.concat([u16(4), u16(0), u16(1), u16(8), l1bSub]);

  const firstGlyphs = [1, 4, 5, 6, 7, 8];
  const ligMap = new Map(firstGlyphs.map((g) => [g, []]));
  for (let filled = 0; filled <= 10; filled++) {
    const base = [...Array(filled).fill(1), ...Array(10 - filled).fill(4)];
    ligMap.get(base[0]).push([G_BAR[filled][0], base.slice(1)]);
    for (let pace = 1; pace <= 19; pace++) {
      const slot = Math.floor((pace - 1) / 2); // 0..9
      const isEven = pace % 2 === 0;
      const isFilledSlot = slot < filled;
      const markerGlyph = isFilledSlot ? (isEven ? 6 : 5) : (isEven ? 8 : 7);
      const seq = [...base];
      seq[slot] = markerGlyph;
      ligMap.get(seq[0]).push([G_BAR[filled][pace], seq.slice(1)]);
    }
  }
  const ligSets = firstGlyphs.map((g) => buildLigSet(ligMap.get(g)));
  const l2Cov = Buffer.concat([u16(1), u16(firstGlyphs.length), ...firstGlyphs.map(u16)]);
  const l2HeaderSize = 6 + ligSets.length * 2;
  let lsOff = l2HeaderSize + l2Cov.length;
  const lsOffs = [];
  for (const ls of ligSets) { lsOffs.push(u16(lsOff)); lsOff += ls.length; }
  const l2Sub = Buffer.concat([u16(1), u16(l2HeaderSize), u16(ligSets.length), ...lsOffs, l2Cov, ...ligSets]);
  const lookup2 = Buffer.concat([u16(4), u16(0), u16(1), u16(8), l2Sub]);

  const scriptList = Buffer.concat([u16(1), tagBuf("DFLT"), u16(8), u16(4), u16(0), u16(0), u16(0xffff), u16(1), u16(0)]);
  const featureList = Buffer.concat([u16(1), tagBuf("liga"), u16(8), u16(0), u16(3), u16(0), u16(1), u16(2)]);
  const llHdr = 2 + 3 * 2;
  const lookupList = Buffer.concat([
    u16(3),
    u16(llHdr),
    u16(llHdr + lookup0.length),
    u16(llHdr + lookup0.length + lookup1Fold.length),
    lookup0, lookup1Fold, lookup2,
  ]);
  const gsub = Buffer.concat([u32(0x00010000), u16(10), u16(10 + scriptList.length), u16(10 + scriptList.length + featureList.length), scriptList, featureList, lookupList]);

  const rawTables = [
    ["COLR", colr], ["CPAL", cpal], ["GSUB", gsub], ["OS/2", os2], ["cmap", cmap],
    ["glyf", glyf], ["head", head], ["hhea", hhea], ["hmtx", hmtx], ["loca", loca],
    ["maxp", maxp], ["name", name], ["post", post],
  ].sort((a, b) => (a[0] < b[0] ? -1 : 1));

  const numT = rawTables.length;
  let searchRange = 16, entrySelector = 0;
  while (searchRange * 2 <= numT * 16) { searchRange *= 2; entrySelector++; }
  const sfntHdr = Buffer.concat([u32(0x00010000), u16(numT), u16(searchRange), u16(entrySelector), u16(numT * 16 - searchRange)]);
  let sfntOff = 12 + numT * 16;
  const dirEntries = [], paddedData = [], tableChecksums = [];
  for (const [tag, data] of rawTables) {
    const csum = checksum(data);
    tableChecksums.push(csum);
    dirEntries.push(Buffer.concat([tagBuf(tag), u32(csum), u32(sfntOff), u32(data.length)]));
    const p = pad4(data); paddedData.push(p); sfntOff += p.length;
  }
  const fullSfnt = Buffer.concat([sfntHdr, ...dirEntries, ...paddedData]);
  head.writeUInt32BE((0xb1b0afba - checksum(fullSfnt)) >>> 0, 8);

  const woffDir = [], woffBlocks = [];
  let woffOff = 44 + numT * 20;
  for (let i = 0; i < rawTables.length; i++) {
    const [tag, data] = rawTables[i];
    const comp = zlib.deflateSync(data, { level: 9 });
    const payload = comp.length < data.length ? comp : data;
    const padded = pad4(payload);
    // Reuse SFNT directory checksum (for `head`, calculated with checkSumAdjustment = 0 per WOFF/OT spec)
    woffDir.push(Buffer.concat([tagBuf(tag), u32(woffOff), u32(payload.length), u32(data.length), u32(tableChecksums[i])]));
    woffBlocks.push(padded);
    woffOff += padded.length;
  }
  const woffHdr = Buffer.alloc(44);
  woffHdr.write("wOFF", 0, "ascii");
  woffHdr.writeUInt32BE(0x00010000, 4);
  woffHdr.writeUInt32BE(woffOff, 8);
  woffHdr.writeUInt16BE(numT, 12);
  woffHdr.writeUInt32BE(fullSfnt.length, 16);
  woffHdr.writeUInt16BE(1, 20);
  return Buffer.concat([woffHdr, ...woffDir, ...woffBlocks]).toString("base64");
}

function buildPillWoff() {
  // Monochrome OpenType GSUB font applied ONLY to `span:last-child` in desktop pooled cards
  // (EN & ZH locales). Collapses redundant prefix/suffix tokens (`100% left`, `剩余 100%`,
  // `resets in`, `后重置`) to zero-width glyphs and turns `·` into Lucide `RotateCcw` (`↻`)
  // with built-in left pill padding, so unused 100% windows hide the pill completely (0px)
  // and active countdown windows show only `↻ 3h 25m` / `↻ 4小时24分钟`.
  const UPM = 1000;
  const ASCENDER = 820;
  const DESCENDER = -200;

  const signedArea2 = (pts) => {
    let a = 0;
    for (let i = 0; i < pts.length; i++) {
      const [x1, y1] = pts[i];
      const [x2, y2] = pts[(i + 1) % pts.length];
      a += x1 * y2 - x2 * y1;
    }
    return a;
  };
  const ensureWinding = (pts, clockwise) => {
    const a = signedArea2(pts);
    // In TrueType y-up coords: clockwise has signedArea2 < 0; counter-clockwise has > 0
    if ((clockwise && a > 0) || (!clockwise && a < 0)) return [...pts].reverse();
    return pts;
  };
  const strokePoly = (pts, w) => {
    const hw = w / 2;
    const left = [], right = [];
    for (let i = 0; i < pts.length; i++) {
      const p = pts[i];
      let dx = 0, dy = 0;
      if (i === 0) {
        dx = pts[1][0] - p[0]; dy = pts[1][1] - p[1];
      } else if (i === pts.length - 1) {
        dx = p[0] - pts[i - 1][0]; dy = p[1] - pts[i - 1][1];
      } else {
        const ax = p[0] - pts[i - 1][0], ay = p[1] - pts[i - 1][1];
        const bx = pts[i + 1][0] - p[0], by = pts[i + 1][1] - p[1];
        const la = Math.hypot(ax, ay) || 1, lb = Math.hypot(bx, by) || 1;
        dx = ax / la + bx / lb; dy = ay / la + by / lb;
        if (Math.hypot(dx, dy) < 1e-3) { dx = ax; dy = ay; }
      }
      const len = Math.hypot(dx, dy) || 1;
      const nx = -dy / len, ny = dx / len;
      left.push([Math.round(p[0] + nx * hw), Math.round(p[1] + ny * hw), 1]);
      right.push([Math.round(p[0] - nx * hw), Math.round(p[1] - ny * hw), 1]);
    }
    return ensureWinding([...left, ...right.reverse()], true);
  };
  const ellipsePts = (cx, cy, rx, ry, a0, a1, steps) => {
    const pts = [];
    for (let i = 0; i <= steps; i++) {
      const a = a0 + ((a1 - a0) * i) / steps;
      pts.push([cx + rx * Math.cos(a), cy + ry * Math.sin(a)]);
    }
    return pts;
  };
  const ringContours = (cx, cy, rx, ry, w, steps = 24) => {
    const hw = w / 2;
    const outer = [], inner = [];
    for (let i = 0; i < steps; i++) {
      const a = (2 * Math.PI * i) / steps;
      outer.push([Math.round(cx + (rx + hw) * Math.cos(a)), Math.round(cy + (ry + hw) * Math.sin(a)), 1]);
      inner.push([Math.round(cx + (rx - hw) * Math.cos(a)), Math.round(cy + (ry - hw) * Math.sin(a)), 1]);
    }
    return [ensureWinding(outer, true), ensureWinding(inner, false)];
  };
  const shiftContours = (contours, dx, dy = 0) =>
    contours.map((c) => c.map(([x, y, f]) => [x + dx, y + dy, f]));

  const W = 78; // matches 11px Inter/system-ui weight 400
  const digContours = {
    "0": ringContours(292, 355, 185, 315, W, 24),
    "1": [
      strokePoly([[315, 0], [315, 710]], W),
      strokePoly([[160, 565], [315, 675]], W),
    ],
    "2": [
      strokePoly([
        ...ellipsePts(292, 520, 188, 152, Math.PI * 0.96, -0.22, 16),
        [110, 42],
      ], W),
      strokePoly([[96, 42], [492, 42]], W),
    ],
    "3": [
      strokePoly([
        ...ellipsePts(284, 530, 174, 142, Math.PI * 0.88, -Math.PI * 0.52, 14),
        [235, 385],
        ...ellipsePts(290, 208, 190, 170, Math.PI * 0.52, -Math.PI * 0.88, 16),
      ], W),
    ],
    "4": [
      strokePoly([[380, 0], [380, 710]], W),
      strokePoly([[380, 680], [92, 222], [505, 222]], W),
    ],
    "5": [
      strokePoly([
        [462, 672], [150, 672], [134, 388],
        ...ellipsePts(292, 228, 186, 190, Math.PI * 0.78, -Math.PI * 0.88, 16),
      ], W),
    ],
    "6": [
      ...ringContours(294, 225, 184, 186, W, 20),
      strokePoly(ellipsePts(336, 392, 228, 280, Math.PI * 1.12, Math.PI * 0.34, 14), W),
    ],
    "7": [
      strokePoly([[98, 672], [478, 672], [220, 0]], W),
    ],
    "8": [
      ...ringContours(292, 535, 164, 138, W, 20),
      ...ringContours(292, 200, 190, 162, W, 20),
    ],
    "9": [
      ...ringContours(290, 485, 184, 186, W, 20),
      strokePoly(ellipsePts(248, 318, 228, 280, Math.PI * 0.12, -Math.PI * 0.66, 14), W),
    ],
  };

  const WL = 76;
  const letterContours = {
    d: [
      ...ringContours(265, 262, 168, 224, WL, 20),
      strokePoly([[445, 0], [445, 740]], WL),
    ],
    h: [
      strokePoly([[112, 0], [112, 740]], WL),
      strokePoly([
        [112, 325],
        ...ellipsePts(284, 325, 172, 166, Math.PI, 0, 14),
        [456, 0],
      ], WL),
    ],
    m: [
      strokePoly([[108, 0], [108, 525]], WL),
      strokePoly([
        [108, 340],
        ...ellipsePts(256, 340, 148, 150, Math.PI, 0, 12),
        [404, 0],
      ], WL),
      strokePoly([
        [404, 340],
        ...ellipsePts(552, 340, 148, 150, Math.PI, 0, 12),
        [700, 0],
      ], WL),
    ],
  };

  // Exact Lucide `RotateCcw` vector (`M3 12a9 9 0 1 0 9-9 9.75 9.75 0 0 0-6.74 2.74L3 8`, `M3 3v5h5`)
  // In y-up font coords: starts at 9 o'clock (π), sweeps CCW 315° through 6, 3, 12 to 10:30 (2.76π) -> (3, 16)
  // Scaled to 650 units height, centered at y=355, left pad 545 (~6px at 11px font size)
  const sc = 650 / 18;
  const ox = 545 - 3 * sc;
  const oy = 355 - 12 * sc;
  const mapSvg = (sx, sy) => [ox + sx * sc, oy + (24 - sy) * sc];
  const refArcPts = [
    ...ellipsePts(ox + 12 * sc, oy + 12 * sc, 9 * sc, 9 * sc, Math.PI, Math.PI * 2.76, 28),
    mapSvg(3, 8),
  ];
  const refContours = [
    strokePoly(refArcPts, 72),
    strokePoly([mapSvg(3, 3), mapSvg(3, 8)], 72),
    strokePoly([mapSvg(3, 8), mapSvg(8, 8)], 72),
  ];

  // Compact `<1m` fallback glyph for imminent resets (`resets now`, `Resets momentarily`, `即将重置`)
  const ltContours = [
    strokePoly([[420, 560], [110, 355], [420, 150]], WL),
    ...shiftContours(digContours["1"], 470),
    ...shiftContours(letterContours.m, 1020),
  ];

  const glyphs = [];
  const widths = [];
  const addGlyph = (contours, adv = 0) => {
    const id = glyphs.length;
    const { buf, xMin } = encodeSimpleGlyph(contours);
    glyphs.push({ contours, buf, xMin });
    widths.push(adv);
    return id;
  };

  addGlyph([], 500); // 0 .notdef
  const G_ZERO = addGlyph([], 0); // 1 zero-width invisible glyph
  const G_RPAD = addGlyph([], 545); // 2 6px right pill padding (matches 545 left pad)
  const G_REF = addGlyph(refContours, 1545); // 3 `·` -> `↻ ` (545 left pad + 650 icon + 350 gap)
  const G_LT1M = addGlyph(ltContours, 2340); // 4 `<1m` with 520 right pad

  const cpToGid = new Map();
  cpToGid.set(0x0020, G_ZERO); // space -> 0px
  cpToGid.set(0x00b7, G_REF);  // middle dot `·` -> `↻ `

  for (let d = 0; d <= 9; d++) {
    cpToGid.set(0x0030 + d, addGlyph(digContours[String(d)], 585));
  }
  // EN units with built-in trailing gap/padding:
  //   `d` always precedes `{h}h` (~3.5px gap);
  //   `h` precedes `{m}m` OR ends `{d}d {h}h` (~4.2px gap/pad);
  //   `m` always ends the string (~5.8px right pad).
  cpToGid.set(0x0064, addGlyph(letterContours.d, 865));  // d
  cpToGid.set(0x0068, addGlyph(letterContours.h, 900));  // h
  cpToGid.set(0x006d, addGlyph(letterContours.m, 1345)); // m

  // Helper characters used ONLY in stripped words / GSUB ligatures (never appear in duration units)
  const hiddenChars = [
    "%", "R", "a", "e", "f", "i", "l", "n", "o", "r", "s", "t", "w", "y",
    "剩", "余", "餘", "后", "後", "重", "置", "即", "将", "將",
  ];
  for (const ch of hiddenChars) {
    const cp = ch.codePointAt(0);
    if (!cpToGid.has(cp)) cpToGid.set(cp, addGlyph([], 0));
  }

  // Build GSUB LigatureSubstFormat1 (longest match first per OpenType spec)
  const ligMap = new Map();
  const addLig = (str, targetGid) => {
    const gids = [...str].map((ch) => cpToGid.get(ch.codePointAt(0)));
    if (gids.some((g) => g === undefined) || gids.length < 2) {
      throw new Error(`Invalid ligature string: ${str}`);
    }
    if (!ligMap.has(gids[0])) ligMap.set(gids[0], []);
    ligMap.get(gids[0]).push([targetGid, gids.slice(1)]);
  };

  for (let n = 100; n >= 0; n--) addLig(`${n}%`, G_ZERO);
  for (const w of ["left", "resets", "Resets", "in", "剩余", "剩餘"]) addLig(w, G_ZERO);
  for (const w of ["后重置", "後重置"]) addLig(w, G_RPAD);
  for (const w of ["now", "momentarily", "即将重置", "即將重置"]) addLig(w, G_LT1M);

  const firstGlyphs = [...ligMap.keys()].sort((a, b) => a - b);
  const buildLigSet = (ligs) => {
    ligs.sort((a, b) => b[1].length - a[1].length);
    let off = 2 + ligs.length * 2;
    const offs = [], bufs = [];
    for (const [ligGlyph, comps] of ligs) {
      offs.push(u16(off));
      const lb = Buffer.concat([u16(ligGlyph), u16(comps.length + 1), ...comps.map(u16)]);
      bufs.push(lb);
      off += lb.length;
    }
    return Buffer.concat([u16(ligs.length), ...offs, ...bufs]);
  };
  const ligSets = firstGlyphs.map((g) => buildLigSet(ligMap.get(g)));
  const l0Cov = Buffer.concat([u16(1), u16(firstGlyphs.length), ...firstGlyphs.map(u16)]);
  const l0HdrSize = 6 + ligSets.length * 2;
  let lsOff = l0HdrSize + l0Cov.length;
  const lsOffs = [];
  for (const ls of ligSets) { lsOffs.push(u16(lsOff)); lsOff += ls.length; }
  const l0Sub = Buffer.concat([u16(1), u16(l0HdrSize), u16(ligSets.length), ...lsOffs, l0Cov, ...ligSets]);
  const lookup0 = Buffer.concat([u16(4), u16(0), u16(1), u16(8), l0Sub]);

  const scriptList = Buffer.concat([u16(1), tagBuf("DFLT"), u16(8), u16(4), u16(0), u16(0), u16(0xffff), u16(1), u16(0)]);
  const featureList = Buffer.concat([u16(1), tagBuf("liga"), u16(8), u16(0), u16(1), u16(0)]);
  const lookupList = Buffer.concat([u16(1), u16(4), lookup0]);
  const gsub = Buffer.concat([
    u32(0x00010000), u16(10), u16(10 + scriptList.length),
    u16(10 + scriptList.length + featureList.length),
    scriptList, featureList, lookupList,
  ]);

  const numGlyphs = glyphs.length;
  const locaParts = [], glyfParts = [];
  let gOff = 0;
  for (const g of glyphs) { locaParts.push(u32(gOff)); glyfParts.push(g.buf); gOff += g.buf.length; }
  locaParts.push(u32(gOff));
  const glyf = Buffer.concat(glyfParts);
  const loca = Buffer.concat(locaParts);

  let maxPts = 0, maxContours = 0;
  let gxMin = 0, gyMin = 0, gxMax = 0, gyMax = 0;
  for (const g of glyphs) {
    maxContours = Math.max(maxContours, g.contours.length);
    maxPts = Math.max(maxPts, g.contours.reduce((a, c) => a + c.length, 0));
    for (const c of g.contours) {
      for (const [x, y] of c) {
        if (x < gxMin) gxMin = x;
        if (y < gyMin) gyMin = y;
        if (x > gxMax) gxMax = x;
        if (y > gyMax) gyMax = y;
      }
    }
  }
  const maxAdv = Math.max(...widths);
  const maxp = Buffer.concat([
    u32(0x00010000), u16(numGlyphs), u16(maxPts), u16(maxContours),
    u16(0), u16(0), u16(1), u16(0), u16(0), u16(0), u16(0), u16(0), u16(0), u16(0), u16(0),
  ]);

  const head = Buffer.alloc(54);
  head.writeUInt32BE(0x00010000, 0);
  head.writeUInt32BE(0x00010000, 4);
  head.writeUInt32BE(0x5f0f3cf5, 12);
  head.writeUInt16BE(0x000b, 16);
  head.writeUInt16BE(UPM, 18);
  head.writeInt16BE(gxMin, 36);
  head.writeInt16BE(gyMin, 38);
  head.writeInt16BE(gxMax, 40);
  head.writeInt16BE(gyMax, 42);
  head.writeUInt16BE(8, 46);
  head.writeInt16BE(2, 48);
  head.writeInt16BE(1, 50);

  const hhea = Buffer.alloc(36);
  hhea.writeUInt32BE(0x00010000, 0);
  hhea.writeInt16BE(ASCENDER, 4);
  hhea.writeInt16BE(DESCENDER, 6);
  hhea.writeUInt16BE(maxAdv, 10);
  hhea.writeInt16BE(gxMin, 12);
  hhea.writeInt16BE(gxMax, 16);
  hhea.writeInt16BE(1, 18);
  hhea.writeUInt16BE(numGlyphs, 34);

  const hmtx = Buffer.concat(widths.map((w, i) => Buffer.concat([u16(w), s16(glyphs[i].xMin)])));

  const sortedCps = [...cpToGid.keys()].sort((a, b) => a - b);
  const os2 = Buffer.alloc(96);
  os2.writeUInt16BE(4, 0);
  os2.writeInt16BE(585, 2);
  os2.writeUInt16BE(400, 4);
  os2.writeUInt16BE(5, 6);
  os2.writeInt16BE(650, 10); os2.writeInt16BE(600, 12);
  os2.writeInt16BE(650, 18); os2.writeInt16BE(600, 20);
  os2.writeInt16BE(50, 26); os2.writeInt16BE(300, 28);
  os2.write("T3AG", 58, "ascii");
  os2.writeUInt16BE(0x0040, 62);
  os2.writeUInt16BE(sortedCps[0], 64);
  os2.writeUInt16BE(sortedCps[sortedCps.length - 1], 66);
  os2.writeInt16BE(ASCENDER, 68);
  os2.writeInt16BE(DESCENDER, 70);
  os2.writeUInt16BE(ASCENDER, 74);
  os2.writeUInt16BE(Math.abs(DESCENDER), 76);
  os2.writeInt16BE(525, 86);
  os2.writeInt16BE(710, 88);

  const post = Buffer.alloc(32);
  post.writeUInt32BE(0x00030000, 0);

  const familyName = "T3AGVPill";
  const nameRecords = [[1, familyName], [2, "Regular"], [4, familyName], [6, familyName]];
  const strBufs = nameRecords.map(([, s]) => {
    const b = Buffer.alloc(s.length * 2);
    for (let i = 0; i < s.length; i++) b.writeUInt16BE(s.charCodeAt(i), i * 2);
    return b;
  });
  let strOff = 0;
  const recBufs = nameRecords.map(([id], i) => {
    const sb = strBufs[i];
    const r = Buffer.concat([u16(3), u16(1), u16(0x0409), u16(id), u16(sb.length), u16(strOff)]);
    strOff += sb.length;
    return r;
  });
  const name = Buffer.concat([u16(0), u16(nameRecords.length), u16(6 + nameRecords.length * 12), ...recBufs, ...strBufs]);

  const groups = sortedCps.map((cp) => [cp, cp, cpToGid.get(cp)]);
  const fmt12 = Buffer.concat([
    u16(12), u16(0), u32(16 + groups.length * 12), u32(0), u32(groups.length),
    ...groups.flatMap(([s, e, g]) => [u32(s), u32(e), u32(g)]),
  ]);
  const cmap = Buffer.concat([u16(0), u16(2), u16(0), u16(4), u32(20), u16(3), u16(10), u32(20), fmt12]);

  const rawTables = [
    ["GSUB", gsub], ["OS/2", os2], ["cmap", cmap], ["glyf", glyf], ["head", head],
    ["hhea", hhea], ["hmtx", hmtx], ["loca", loca], ["maxp", maxp], ["name", name], ["post", post],
  ].sort((a, b) => (a[0] < b[0] ? -1 : 1));

  const numT = rawTables.length;
  let searchRange = 16, entrySelector = 0;
  while (searchRange * 2 <= numT * 16) { searchRange *= 2; entrySelector++; }
  const sfntHdr = Buffer.concat([u32(0x00010000), u16(numT), u16(searchRange), u16(entrySelector), u16(numT * 16 - searchRange)]);
  let sfntOff = 12 + numT * 16;
  const dirEntries = [], paddedData = [], tableChecksums = [];
  for (const [tag, data] of rawTables) {
    const csum = checksum(data);
    tableChecksums.push(csum);
    dirEntries.push(Buffer.concat([tagBuf(tag), u32(csum), u32(sfntOff), u32(data.length)]));
    const p = pad4(data); paddedData.push(p); sfntOff += p.length;
  }
  const fullSfnt = Buffer.concat([sfntHdr, ...dirEntries, ...paddedData]);
  head.writeUInt32BE((0xb1b0afba - checksum(fullSfnt)) >>> 0, 8);

  const woffDir = [], woffBlocks = [];
  let woffOff = 44 + numT * 20;
  for (let i = 0; i < rawTables.length; i++) {
    const [tag, data] = rawTables[i];
    const comp = zlib.deflateSync(data, { level: 9 });
    const payload = comp.length < data.length ? comp : data;
    const padded = pad4(payload);
    woffDir.push(Buffer.concat([tagBuf(tag), u32(woffOff), u32(payload.length), u32(data.length), u32(tableChecksums[i])]));
    woffBlocks.push(padded);
    woffOff += padded.length;
  }
  const woffHdr = Buffer.alloc(44);
  woffHdr.write("wOFF", 0, "ascii");
  woffHdr.writeUInt32BE(0x00010000, 4);
  woffHdr.writeUInt32BE(woffOff, 8);
  woffHdr.writeUInt16BE(numT, 12);
  woffHdr.writeUInt32BE(fullSfnt.length, 16);
  woffHdr.writeUInt16BE(1, 20);

  // Build compact CSS unicode-range string from sorted codepoints
  const ranges = [];
  let rStart = sortedCps[0], rEnd = sortedCps[0];
  const hex4 = (cp) => cp.toString(16).toUpperCase().padStart(4, "0");
  for (let i = 1; i < sortedCps.length; i++) {
    if (sortedCps[i] === rEnd + 1) rEnd = sortedCps[i];
    else {
      ranges.push(rStart === rEnd ? `U+${hex4(rStart)}` : `U+${hex4(rStart)}-${hex4(rEnd)}`);
      rStart = rEnd = sortedCps[i];
    }
  }
  ranges.push(rStart === rEnd ? `U+${hex4(rStart)}` : `U+${hex4(rStart)}-${hex4(rEnd)}`);

  return {
    base64: Buffer.concat([woffHdr, ...woffDir, ...woffBlocks]).toString("base64"),
    unicodeRange: ranges.join(", "),
  };
}

function buildPctWoff() {
  // Monochrome OpenType GSUB font (`T3 Antigravity Pct`, U+2062-2064) used ONLY in
  // desktop pooled cards (`>= 716px`). Turns invisible metadata embedded in Option A
  // (`--style bars`) labels into:
  //   - U+2062 U+2062 -> 180px invisible wrap spacer forcing Line 2 break at U+200B
  //   - 4-bit binary codes over {U+2063, U+2064} -> crisp 30px semi-bold `0-9` and `%`
  // On iOS / stock T3 (without custom theme), U+2060/U+2062/U+200B/U+2063/U+2064 are 0px invisible.
  const UPM = 1000;
  const ASCENDER = 820;
  const DESCENDER = -200;

  const signedArea2 = (pts) => {
    let a = 0;
    for (let i = 0; i < pts.length; i++) {
      const [x1, y1] = pts[i];
      const [x2, y2] = pts[(i + 1) % pts.length];
      a += x1 * y2 - x2 * y1;
    }
    return a;
  };
  const ensureWinding = (pts, clockwise) => {
    const a = signedArea2(pts);
    if ((clockwise && a > 0) || (!clockwise && a < 0)) return [...pts].reverse();
    return pts;
  };
  const strokePoly = (pts, w) => {
    const hw = w / 2;
    const left = [], right = [];
    for (let i = 0; i < pts.length; i++) {
      const p = pts[i];
      let dx = 0, dy = 0;
      if (i === 0) {
        dx = pts[1][0] - p[0]; dy = pts[1][1] - p[1];
      } else if (i === pts.length - 1) {
        dx = p[0] - pts[i - 1][0]; dy = p[1] - pts[i - 1][1];
      } else {
        const ax = p[0] - pts[i - 1][0], ay = p[1] - pts[i - 1][1];
        const bx = pts[i + 1][0] - p[0], by = pts[i + 1][1] - p[1];
        const la = Math.hypot(ax, ay) || 1, lb = Math.hypot(bx, by) || 1;
        dx = ax / la + bx / lb; dy = ay / la + by / lb;
        if (Math.hypot(dx, dy) < 1e-3) { dx = ax; dy = ay; }
      }
      const len = Math.hypot(dx, dy) || 1;
      const nx = -dy / len, ny = dx / len;
      left.push([Math.round(p[0] + nx * hw), Math.round(p[1] + ny * hw), 1]);
      right.push([Math.round(p[0] - nx * hw), Math.round(p[1] - ny * hw), 1]);
    }
    return ensureWinding([...left, ...right.reverse()], true);
  };
  const ellipsePts = (cx, cy, rx, ry, a0, a1, steps) => {
    const pts = [];
    for (let i = 0; i <= steps; i++) {
      const a = a0 + ((a1 - a0) * i) / steps;
      pts.push([cx + rx * Math.cos(a), cy + ry * Math.sin(a)]);
    }
    return pts;
  };
  const ringContours = (cx, cy, rx, ry, w, steps = 28) => {
    const hw = w / 2;
    const outer = [], inner = [];
    for (let i = 0; i < steps; i++) {
      const a = (2 * Math.PI * i) / steps;
      outer.push([Math.round(cx + (rx + hw) * Math.cos(a)), Math.round(cy + (ry + hw) * Math.sin(a)), 1]);
      inner.push([Math.round(cx + (rx - hw) * Math.cos(a)), Math.round(cy + (ry - hw) * Math.sin(a)), 1]);
    }
    return [ensureWinding(outer, true), ensureWinding(inner, false)];
  };

  // Semi-bold (`weight 600`) geometric Inter-style numerals at UPM 1000
  const W = 112;
  const symContours = {
    "0": ringContours(300, 360, 195, 304, W, 28),
    "1": [
      strokePoly([[335, 0], [335, 720]], W),
      strokePoly([[145, 558], [335, 676]], W),
    ],
    "2": [
      strokePoly([
        ...ellipsePts(300, 520, 188, 146, Math.PI * 0.96, -0.22, 18),
        [118, 56],
      ], W),
      strokePoly([[98, 56], [510, 56]], W),
    ],
    "3": [
      strokePoly([
        ...ellipsePts(292, 535, 174, 134, Math.PI * 0.88, -Math.PI * 0.52, 16),
        [240, 392],
        ...ellipsePts(298, 212, 192, 160, Math.PI * 0.52, -Math.PI * 0.88, 18),
      ], W),
    ],
    "4": [
      strokePoly([[395, 0], [395, 720]], W),
      strokePoly([[395, 682], [95, 226]], W),
      strokePoly([[95, 226], [525, 226]], W),
    ],
    "5": [
      strokePoly([[485, 664], [148, 664]], W),
      strokePoly([
        [152, 664], [136, 392],
        ...ellipsePts(300, 232, 188, 180, Math.PI * 0.78, -Math.PI * 0.88, 18),
      ], W),
    ],
    "6": [
      ...ringContours(302, 228, 186, 176, W, 24),
      strokePoly(ellipsePts(346, 392, 232, 272, Math.PI * 1.12, Math.PI * 0.34, 16), W),
    ],
    "7": [
      strokePoly([[96, 664], [500, 664]], W),
      strokePoly([[482, 664], [220, 0]], W),
    ],
    "8": [
      ...ringContours(300, 540, 164, 128, W, 24),
      ...ringContours(300, 206, 192, 152, W, 24),
    ],
    "9": [
      ...ringContours(298, 492, 186, 176, W, 24),
      strokePoly(ellipsePts(254, 328, 232, 272, Math.PI * 0.12, -Math.PI * 0.66, 16), W),
    ],
    "%": [
      ...ringContours(235, 548, 118, 122, 86, 24),
      ...ringContours(630, 174, 118, 122, 86, 24),
      strokePoly([[200, 20], [665, 700]], 88),
    ],
  };

  const glyphs = [];
  const widths = [];
  const addGlyph = (contours, adv = 0) => {
    const id = glyphs.length;
    const { buf, xMin } = encodeSimpleGlyph(contours);
    glyphs.push({ contours, buf, xMin });
    widths.push(adv);
    return id;
  };

  addGlyph([], 500); // 0 .notdef
  const G_SPACER_IN = addGlyph([], 0);      // 1 U+2062
  const G_SPACER_OUT = addGlyph([], 12857); // 2 180px @ 14px ::first-line -> forces Line 2 wrap at U+200B

  const symbols = ["0", "1", "2", "3", "4", "5", "6", "7", "8", "9", "%"];
  const inGids = [];
  const symGids = [];
  for (const s of symbols) {
    inGids.push(addGlyph([], 0));
    symGids.push(addGlyph(symContours[s], s === "%" ? 865 : 600));
  }

  // Self-doubled Variation Selector pairs (U+FE00+i repeated twice -> digit/%)
  // Disjoint first-glyph per symbol so HarfBuzz Default_Ignorable skipping can never cross symbols!
  const ligMap = new Map([[G_SPACER_IN, [[G_SPACER_OUT, [G_SPACER_IN]]]]]);
  for (let i = 0; i < symbols.length; i++) {
    ligMap.set(inGids[i], [[symGids[i], [inGids[i]]]]);
  }

  const firstGlyphs = [...ligMap.keys()].sort((a, b) => a - b);
  const buildLigSet = (ligs) => {
    ligs.sort((a, b) => b[1].length - a[1].length);
    let off = 2 + ligs.length * 2;
    const offs = [], bufs = [];
    for (const [ligGlyph, comps] of ligs) {
      offs.push(u16(off));
      const lb = Buffer.concat([u16(ligGlyph), u16(comps.length + 1), ...comps.map(u16)]);
      bufs.push(lb);
      off += lb.length;
    }
    return Buffer.concat([u16(ligs.length), ...offs, ...bufs]);
  };
  const ligSets = firstGlyphs.map((g) => buildLigSet(ligMap.get(g)));
  const l0Cov = Buffer.concat([u16(1), u16(firstGlyphs.length), ...firstGlyphs.map(u16)]);
  const l0HdrSize = 6 + ligSets.length * 2;
  let lsOff = l0HdrSize + l0Cov.length;
  const lsOffs = [];
  for (const ls of ligSets) { lsOffs.push(u16(lsOff)); lsOff += ls.length; }
  const l0Sub = Buffer.concat([u16(1), u16(l0HdrSize), u16(ligSets.length), ...lsOffs, l0Cov, ...ligSets]);
  const lookup0 = Buffer.concat([u16(4), u16(0), u16(1), u16(8), l0Sub]);

  const scriptList = Buffer.concat([u16(1), tagBuf("DFLT"), u16(8), u16(4), u16(0), u16(0), u16(0xffff), u16(1), u16(0)]);
  const featureList = Buffer.concat([u16(1), tagBuf("liga"), u16(8), u16(0), u16(1), u16(0)]);
  const lookupList = Buffer.concat([u16(1), u16(4), lookup0]);
  const gsub = Buffer.concat([
    u32(0x00010000), u16(10), u16(10 + scriptList.length),
    u16(10 + scriptList.length + featureList.length),
    scriptList, featureList, lookupList,
  ]);

  const numGlyphs = glyphs.length;
  const locaParts = [], glyfParts = [];
  let gOff = 0;
  for (const g of glyphs) { locaParts.push(u32(gOff)); glyfParts.push(g.buf); gOff += g.buf.length; }
  locaParts.push(u32(gOff));
  const glyf = Buffer.concat(glyfParts);
  const loca = Buffer.concat(locaParts);

  let maxPts = 0, maxContours = 0;
  let gxMin = 0, gyMin = 0, gxMax = 0, gyMax = 0;
  for (const g of glyphs) {
    maxContours = Math.max(maxContours, g.contours.length);
    maxPts = Math.max(maxPts, g.contours.reduce((a, c) => a + c.length, 0));
    for (const c of g.contours) {
      for (const [x, y] of c) {
        if (x < gxMin) gxMin = x;
        if (y < gyMin) gyMin = y;
        if (x > gxMax) gxMax = x;
        if (y > gyMax) gyMax = y;
      }
    }
  }
  const maxAdv = Math.max(...widths);
  const maxp = Buffer.concat([
    u32(0x00010000), u16(numGlyphs), u16(maxPts), u16(maxContours),
    u16(0), u16(0), u16(1), u16(0), u16(0), u16(0), u16(0), u16(0), u16(0), u16(0), u16(0),
  ]);

  const head = Buffer.alloc(54);
  head.writeUInt32BE(0x00010000, 0);
  head.writeUInt32BE(0x00010000, 4);
  head.writeUInt32BE(0x5f0f3cf5, 12);
  head.writeUInt16BE(0x000b, 16);
  head.writeUInt16BE(UPM, 18);
  head.writeInt16BE(gxMin, 36);
  head.writeInt16BE(gyMin, 38);
  head.writeInt16BE(gxMax, 40);
  head.writeInt16BE(gyMax, 42);
  head.writeUInt16BE(8, 46);
  head.writeInt16BE(2, 48);
  head.writeInt16BE(1, 50);

  const hhea = Buffer.alloc(36);
  hhea.writeUInt32BE(0x00010000, 0);
  hhea.writeInt16BE(ASCENDER, 4);
  hhea.writeInt16BE(DESCENDER, 6);
  hhea.writeUInt16BE(maxAdv, 10);
  hhea.writeInt16BE(gxMin, 12);
  hhea.writeInt16BE(gxMax, 16);
  hhea.writeInt16BE(1, 18);
  hhea.writeUInt16BE(numGlyphs, 34);

  const hmtx = Buffer.concat(widths.map((w, i) => Buffer.concat([u16(w), s16(glyphs[i].xMin)])));

  const os2 = Buffer.alloc(96);
  os2.writeUInt16BE(4, 0);
  os2.writeInt16BE(600, 2);
  os2.writeUInt16BE(600, 4);
  os2.writeUInt16BE(5, 6);
  os2.writeInt16BE(650, 10); os2.writeInt16BE(600, 12);
  os2.writeInt16BE(650, 18); os2.writeInt16BE(600, 20);
  os2.writeInt16BE(50, 26); os2.writeInt16BE(300, 28);
  os2.write("T3AG", 58, "ascii");
  os2.writeUInt16BE(0x0040, 62);
  os2.writeUInt16BE(0x2062, 64);
  os2.writeUInt16BE(0xfe0a, 66);
  os2.writeInt16BE(ASCENDER, 68);
  os2.writeInt16BE(DESCENDER, 70);
  os2.writeUInt16BE(ASCENDER, 74);
  os2.writeUInt16BE(Math.abs(DESCENDER), 76);
  os2.writeInt16BE(525, 86);
  os2.writeInt16BE(720, 88);

  const post = Buffer.alloc(32);
  post.writeUInt32BE(0x00030000, 0);

  const familyName = "T3AGVPct";
  const nameRecords = [[1, familyName], [2, "SemiBold"], [4, familyName], [6, familyName]];
  const strBufs = nameRecords.map(([, s]) => {
    const b = Buffer.alloc(s.length * 2);
    for (let i = 0; i < s.length; i++) b.writeUInt16BE(s.charCodeAt(i), i * 2);
    return b;
  });
  let strOff = 0;
  const recBufs = nameRecords.map(([id], i) => {
    const sb = strBufs[i];
    const r = Buffer.concat([u16(3), u16(1), u16(0x0409), u16(id), u16(sb.length), u16(strOff)]);
    strOff += sb.length;
    return r;
  });
  const name = Buffer.concat([u16(0), u16(nameRecords.length), u16(6 + nameRecords.length * 12), ...recBufs, ...strBufs]);

  const groups = [
    [0x2062, 0x2062, G_SPACER_IN],
    ...inGids.map((g, i) => [0xfe00 + i, 0xfe00 + i, g]),
  ];
  const fmt12 = Buffer.concat([
    u16(12), u16(0), u32(16 + groups.length * 12), u32(0), u32(groups.length),
    ...groups.flatMap(([s, e, g]) => [u32(s), u32(e), u32(g)]),
  ]);
  const cmap = Buffer.concat([u16(0), u16(2), u16(0), u16(4), u32(20), u16(3), u16(10), u32(20), fmt12]);

  const rawTables = [
    ["GSUB", gsub], ["OS/2", os2], ["cmap", cmap], ["glyf", glyf], ["head", head],
    ["hhea", hhea], ["hmtx", hmtx], ["loca", loca], ["maxp", maxp], ["name", name], ["post", post],
  ].sort((a, b) => (a[0] < b[0] ? -1 : 1));

  const numT = rawTables.length;
  let searchRange = 16, entrySelector = 0;
  while (searchRange * 2 <= numT * 16) { searchRange *= 2; entrySelector++; }
  const sfntHdr = Buffer.concat([u32(0x00010000), u16(numT), u16(searchRange), u16(entrySelector), u16(numT * 16 - searchRange)]);
  let sfntOff = 12 + numT * 16;
  const dirEntries = [], paddedData = [], tableChecksums = [];
  for (const [tag, data] of rawTables) {
    const csum = checksum(data);
    tableChecksums.push(csum);
    dirEntries.push(Buffer.concat([tagBuf(tag), u32(csum), u32(sfntOff), u32(data.length)]));
    const p = pad4(data); paddedData.push(p); sfntOff += p.length;
  }
  const fullSfnt = Buffer.concat([sfntHdr, ...dirEntries, ...paddedData]);
  head.writeUInt32BE((0xb1b0afba - checksum(fullSfnt)) >>> 0, 8);

  const woffDir = [], woffBlocks = [];
  let woffOff = 44 + numT * 20;
  for (let i = 0; i < rawTables.length; i++) {
    const [tag, data] = rawTables[i];
    const comp = zlib.deflateSync(data, { level: 9 });
    const payload = comp.length < data.length ? comp : data;
    const padded = pad4(payload);
    woffDir.push(Buffer.concat([tagBuf(tag), u32(woffOff), u32(payload.length), u32(data.length), u32(tableChecksums[i])]));
    woffBlocks.push(padded);
    woffOff += padded.length;
  }
  const woffHdr = Buffer.alloc(44);
  woffHdr.write("wOFF", 0, "ascii");
  woffHdr.writeUInt32BE(0x00010000, 4);
  woffHdr.writeUInt32BE(woffOff, 8);
  woffHdr.writeUInt16BE(numT, 12);
  woffHdr.writeUInt32BE(fullSfnt.length, 16);
  woffHdr.writeUInt16BE(1, 20);

  return {
    base64: Buffer.concat([woffHdr, ...woffDir, ...woffBlocks]).toString("base64"),
    unicodeRange: "U+2062, U+FE00-FE0A",
  };
}

// Antigravity brand color from T3 Code's usageProviders.ts: #8c7bd1
// Palette indices: 0=track, 1=hatch, 2=fill, 3=pace-halo, 4=pace-tick
const LIGHT_PALETTE = ["#f4f4f6", "#e0dbf2", "#d4cef0", "#ffffff", "#18181b"];
const DARK_PALETTE  = ["#141417", "#2b273c", "#3e3858", "#0b0b0d", "#f4f4f5"];

// Geometry at 14px ::first-line (UPM = 280 -> exact 1px = 20 font units):
// T3 UsagePage uses WorkspacePageContainer width="wide" (max-w-5xl = 1024px, minus 48px padding = 976px card).
// Native PoolWindowCard (2-line card, e.g. Codex Monthly):
//   height = 94px (p-4 32px + 2px border + 20px label + 4px gap + 36px text-3xl), bar h-8 = 32px centered at y = 47px.
//   left bar edge: 1px border + 16px pad + 11rem (176px) + gap-x-6 (24px) = 217px (200px from span x=0 -> barX0 = 4000).
//   right bar edge: cardWidth - 17px (cardWidth - 34px from span x=0).
// In our AGV row (height: 94px; padding: 16px; span line-height: 30px -> 2 lines = 60px -> exact 94px card):
//   Line 1 baseline ~ y=36px, bar center = 47px (11px below baseline -> -220 units).
//   Bar height = 32px (±320 units) -> barY0 = -540, barY1 = +100.
// 4 responsive tiers covering 716px..976px cards:
//   Med  (716..799px): bar ends at 700px (barX1 = 13660)
//   Mid  (800..879px): bar ends at 784px (barX1 = 15340)
//   Wide (880..959px): bar ends at 864px (barX1 = 16940)
//   XL   (>= 960px):   bar ends at 959px (barX1 = 18840) — exact 16px right inset on 976px wide desktop card!
const fonts = {
  compactLight: buildWoffFont({ familyName: "T3AGVCompact",     barX0: 0,    barX1: 1960,  barY0: 22,   barY1: 180, radius: 56,  stripeW: 20, pitch: 120, palette: LIGHT_PALETTE, advanceWidth: 2120 }),
  compactDark:  buildWoffFont({ familyName: "T3AGVCompactDark", barX0: 0,    barX1: 1960,  barY0: 22,   barY1: 180, radius: 56,  stripeW: 20, pitch: 120, palette: DARK_PALETTE,  advanceWidth: 2120 }),
  medLight:     buildWoffFont({ familyName: "T3AGVMed",         barX0: 4000, barX1: 13660, barY0: -600, barY1: 40,  radius: 120, stripeW: 20, pitch: 120, palette: LIGHT_PALETTE }),
  medDark:      buildWoffFont({ familyName: "T3AGVMedDark",     barX0: 4000, barX1: 13660, barY0: -600, barY1: 40,  radius: 120, stripeW: 20, pitch: 120, palette: DARK_PALETTE }),
  midLight:     buildWoffFont({ familyName: "T3AGVMid",         barX0: 4000, barX1: 15340, barY0: -600, barY1: 40,  radius: 120, stripeW: 20, pitch: 120, palette: LIGHT_PALETTE }),
  midDark:      buildWoffFont({ familyName: "T3AGVMidDark",     barX0: 4000, barX1: 15340, barY0: -600, barY1: 40,  radius: 120, stripeW: 20, pitch: 120, palette: DARK_PALETTE }),
  wideLight:    buildWoffFont({ familyName: "T3AGVWide",        barX0: 4000, barX1: 16940, barY0: -600, barY1: 40,  radius: 120, stripeW: 20, pitch: 120, palette: LIGHT_PALETTE }),
  wideDark:     buildWoffFont({ familyName: "T3AGVWideDark",    barX0: 4000, barX1: 16940, barY0: -600, barY1: 40,  radius: 120, stripeW: 20, pitch: 120, palette: DARK_PALETTE }),
  xlLight:      buildWoffFont({ familyName: "T3AGVXl",          barX0: 4000, barX1: 18840, barY0: -600, barY1: 40,  radius: 120, stripeW: 20, pitch: 120, palette: LIGHT_PALETTE }),
  xlDark:       buildWoffFont({ familyName: "T3AGVXlDark",      barX0: 4000, barX1: 18840, barY0: -600, barY1: 40,  radius: 120, stripeW: 20, pitch: 120, palette: DARK_PALETTE }),
};
const pillFont = buildPillWoff();
const pctFont = buildPctWoff();
const BAR_UNICODE_RANGE = "U+1F7E5-1F7EB, U+2B1B-2B1C, U+2588, U+2591, U+2002, U+200C-200D";

// Minimal crisp Antigravity gradient A-mark SVG data URL (clean vector, ~450 bytes!)
const AGV_SVG_DATA_URL =
  "data:image/svg+xml," +
  encodeURIComponent(
    `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none">` +
      `<defs><linearGradient id="g" x1="3" y1="21" x2="21" y2="3" gradientUnits="userSpaceOnUse">` +
      `<stop offset="0%" stop-color="#4285F4"/><stop offset="50%" stop-color="#8C7BD1"/><stop offset="100%" stop-color="#34A853"/>` +
      `</linearGradient></defs>` +
      `<path d="M4.5 20L10.6 4.6C11.1 3.4 12.9 3.4 13.4 4.6L19.5 20C19.8 20.8 19.1 21.5 18.3 21.1L12.7 17.9C12.3 17.7 11.7 17.7 11.3 17.9L5.7 21.1C4.9 21.5 4.2 20.8 4.5 20Z" fill="url(#g)"/>` +
    `</svg>`,
  );

// Matches BOTH Option A grouped Antigravity HTTP cards (`Gemini` / `Claude & GPT`, default)
// AND flat 1-account `?style=theme` cards (any 2+ windows in the first account group).
const CARD_SEL = `section.space-y-3.rounded-xl.border.p-4:has(> h2 + div.space-y-1 > h3 + div.flex.justify-between.gap-3.text-sm.text-muted-foreground + div.flex.justify-between.gap-3.text-sm.text-muted-foreground)`;
const ROW_SEL = `${CARD_SEL} > div.space-y-1 > h3 ~ div.flex.justify-between.gap-3.text-sm.text-muted-foreground`;

function buildCss() {
  const LANG_SUFFIXES = [
    ["zh", " 剩余"],
    ["zh-TW", " 剩餘"],
    ["zh-HK", " 剩餘"],
    ["zh-Hant", " 剩餘"],
    ["ja", " 残り"],
    ["ko", " 남음"],
    ["de", " übrig"],
    ["es", " restante"],
    ["fr", " restant"],
    ["pt", " restante"],
    ["ru", " осталось"],
    ["sv", " kvar"],
  ];
  const langRules = [
    `:root { --t3-agv-left: " left"; }`,
    ...LANG_SUFFIXES.map(([lang, suffix]) => `:root:lang(${lang}) { --t3-agv-left: "${suffix}"; }`),
  ].join("\n");

  return `/* Antigravity HTTP quota — modeled after T3 UsageLimitsPooled (#8c7bd1) */
${langRules}
@font-face {
  font-family: "T3 Antigravity Compact";
  src: url("data:font/woff;base64,${fonts.compactLight}") format("woff");
  unicode-range: ${BAR_UNICODE_RANGE};
}
@font-face {
  font-family: "T3 Antigravity Compact Dark";
  src: url("data:font/woff;base64,${fonts.compactDark}") format("woff");
  unicode-range: ${BAR_UNICODE_RANGE};
}
@font-face {
  font-family: "T3 Antigravity Pooled Med";
  src: url("data:font/woff;base64,${fonts.medLight}") format("woff");
  unicode-range: ${BAR_UNICODE_RANGE};
}
@font-face {
  font-family: "T3 Antigravity Pooled Med Dark";
  src: url("data:font/woff;base64,${fonts.medDark}") format("woff");
  unicode-range: ${BAR_UNICODE_RANGE};
}
@font-face {
  font-family: "T3 Antigravity Pooled Mid";
  src: url("data:font/woff;base64,${fonts.midLight}") format("woff");
  unicode-range: ${BAR_UNICODE_RANGE};
}
@font-face {
  font-family: "T3 Antigravity Pooled Mid Dark";
  src: url("data:font/woff;base64,${fonts.midDark}") format("woff");
  unicode-range: ${BAR_UNICODE_RANGE};
}
@font-face {
  font-family: "T3 Antigravity Pooled Wide";
  src: url("data:font/woff;base64,${fonts.wideLight}") format("woff");
  unicode-range: ${BAR_UNICODE_RANGE};
}
@font-face {
  font-family: "T3 Antigravity Pooled Wide Dark";
  src: url("data:font/woff;base64,${fonts.wideDark}") format("woff");
  unicode-range: ${BAR_UNICODE_RANGE};
}
@font-face {
  font-family: "T3 Antigravity Pooled XL";
  src: url("data:font/woff;base64,${fonts.xlLight}") format("woff");
  unicode-range: ${BAR_UNICODE_RANGE};
}
@font-face {
  font-family: "T3 Antigravity Pooled XL Dark";
  src: url("data:font/woff;base64,${fonts.xlDark}") format("woff");
  unicode-range: ${BAR_UNICODE_RANGE};
}
@font-face {
  font-family: "T3 Antigravity Pct";
  src: url("data:font/woff;base64,${pctFont.base64}") format("woff");
  unicode-range: ${pctFont.unicodeRange};
}
@font-face {
  font-family: "T3 Antigravity Pill";
  src: url("data:font/woff;base64,${pillFont.base64}") format("woff");
  unicode-range: ${pillFont.unicodeRange};
}

/* Narrow fallback (< 716px) */
${ROW_SEL} > span:first-child {
  font-family: "T3 Antigravity Compact", var(--font-sans, system-ui);
  font-variant-emoji: normal;
  font-variant-ligatures: common-ligatures;
}
.dark ${ROW_SEL} > span:first-child {
  font-family: "T3 Antigravity Compact Dark", var(--font-sans, system-ui);
}

/* Match T3 native UsageLimitsPooled section (flat window cards under Antigravity header) */
${CARD_SEL} {
  container: t3-antigravity / inline-size;
  display: flex;
  flex-direction: column;
  gap: 12px;
  border: none !important;
  padding: 0 !important;
  background: transparent !important;
  border-radius: 0 !important;
  box-shadow: none !important;
}
${CARD_SEL} > * {
  margin-top: 0 !important;
}
${CARD_SEL} > h2 {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 14px;
  font-weight: 500;
  color: var(--foreground);
}
${CARD_SEL} > h2::before {
  content: "";
  width: 16px;
  height: 16px;
  flex-shrink: 0;
  background: url("${AGV_SVG_DATA_URL}") center / contain no-repeat;
}
${CARD_SEL} > div.space-y-1 > h3 {
  font-size: 13px;
  font-weight: 500;
  line-height: 18px;
  color: var(--muted-foreground);
  padding-top: 2px;
}
${CARD_SEL} > h2 + div.space-y-1:last-child > h3 {
  display: none !important;
}

@container t3-antigravity (min-width: 716px) {
  ${CARD_SEL} > div.space-y-1 {
    display: flex;
    flex-direction: column;
    gap: 12px;
  }
  ${CARD_SEL} > div.space-y-1 > * {
    margin-top: 0 !important;
  }
  ${ROW_SEL} {
    position: relative;
    display: grid;
    grid-template-columns: minmax(0, 1fr);
    align-content: center;
    justify-items: start;
    height: 94px;
    min-height: 94px;
    --t3-agv-quota-row-padding: 16px;
    padding: var(--t3-agv-quota-row-padding);
    border: 1px solid color-mix(in srgb, var(--border) 60%, transparent);
    border-radius: 8px;
    overflow: hidden;
  }
  ${ROW_SEL} > span:first-child {
    grid-area: 1 / 1;
    align-self: first baseline;
    display: block;
    width: 176px;
    overflow: visible;
    white-space: pre-wrap;
    word-break: keep-all;
    font-family: "T3 Antigravity Pooled Med", "T3 Antigravity Pct", var(--font-sans, system-ui);
    font-size: 30px;
    font-weight: 600;
    line-height: 36px;
    letter-spacing: 0;
    font-variant-numeric: tabular-nums;
    font-variant-emoji: normal;
    font-variant-ligatures: common-ligatures;
    color: var(--foreground);
  }
  .dark ${ROW_SEL} > span:first-child {
    font-family: "T3 Antigravity Pooled Med Dark", "T3 Antigravity Pct", var(--font-sans, system-ui);
  }
  ${ROW_SEL} > span:first-child::first-line {
    font-size: 14px;
    font-weight: 500;
    line-height: 20px;
    letter-spacing: 0;
  }
  ${ROW_SEL} > span:first-child::after {
    content: var(--t3-agv-left, " left");
    padding-inline-start: 4px;
    font-size: 14px;
    font-weight: 400;
    letter-spacing: 0;
    color: var(--muted-foreground);
  }
  ${ROW_SEL} > span:last-child {
    grid-area: 1 / 1;
    align-self: first baseline;
    position: relative;
    inset-inline-start: 691px;
    transform: translate(calc(-100% - var(--t3-agv-quota-row-padding)), 18px);
    max-width: 440px;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    padding: 2px 6px;
    border-radius: 4px;
    background: color-mix(in srgb, var(--background) 85%, transparent);
    color: var(--foreground);
    font-size: 11px;
    line-height: 16px;
    font-variant-numeric: tabular-nums;
  }
  :root:is(:not([lang]), :lang(en), :lang(zh)) ${ROW_SEL} > span:last-child {
    padding: 2px 0;
    font-family: "T3 Antigravity Pill", var(--font-sans, system-ui);
    font-variant-ligatures: common-ligatures;
  }
}

@container t3-antigravity (min-width: 800px) {
  ${ROW_SEL} > span:first-child {
    font-family: "T3 Antigravity Pooled Mid", "T3 Antigravity Pct", var(--font-sans, system-ui);
  }
  .dark ${ROW_SEL} > span:first-child {
    font-family: "T3 Antigravity Pooled Mid Dark", "T3 Antigravity Pct", var(--font-sans, system-ui);
  }
  ${ROW_SEL} > span:last-child {
    inset-inline-start: 775px;
    max-width: 520px;
  }
}

@container t3-antigravity (min-width: 880px) {
  ${ROW_SEL} > span:first-child {
    font-family: "T3 Antigravity Pooled Wide", "T3 Antigravity Pct", var(--font-sans, system-ui);
  }
  .dark ${ROW_SEL} > span:first-child {
    font-family: "T3 Antigravity Pooled Wide Dark", "T3 Antigravity Pct", var(--font-sans, system-ui);
  }
  ${ROW_SEL} > span:last-child {
    inset-inline-start: 855px;
    max-width: 600px;
  }
}

@container t3-antigravity (min-width: 960px) {
  ${ROW_SEL} > span:first-child {
    font-family: "T3 Antigravity Pooled XL", "T3 Antigravity Pct", var(--font-sans, system-ui);
  }
  .dark ${ROW_SEL} > span:first-child {
    font-family: "T3 Antigravity Pooled XL Dark", "T3 Antigravity Pct", var(--font-sans, system-ui);
  }
  ${ROW_SEL} > span:last-child {
    inset-inline-start: 950px;
    max-width: 680px;
  }
}`;
}

const BASE_COLORS = {
  searchMatchBackground: "#ffde8b",
  searchMatchForeground: "#21180a",
  searchMatchActiveBackground: "#eea52b",
  searchMatchActiveForeground: "#21180a",
  canvas: "oklch(0.992 0 0)",
  chrome: "oklch(0.992 0 0)",
  toolbar: "oklch(0.992 0 0)",
  toolbarForeground: "oklch(0.21 0.006 285.885)",
  toolbarBorder: "oklch(0.92 0.004 286.32)",
  toolbarControl: "rgb(255, 255, 255)",
  toolbarControlForeground: "oklch(0.21 0.006 285.885)",
  toolbarControlHover: "oklch(0.967 0.001 286.375)",
  surface: "rgb(255, 255, 255)",
  surfaceRaised: "color(srgb 1 1 1 / 0.2)",
  surfaceOverlay: "rgb(255, 255, 255)",
  text: "oklch(0.21 0.006 285.885)",
  textMuted: "#71717b",
  border: "oklch(0.92 0.004 286.32)",
  input: "oklch(0.871 0.006 286.286)",
  focus: "oklch(0.488 0.217 264)",
  accent: "#1b4ed8",
  accentForeground: "#ffffff",
  secondary: "oklch(0.985 0 none)",
  secondaryForeground: "oklch(0.274 0.006 286.033)",
  muted: "oklch(0.985 0 none)",
  mutedForeground: "oklch(0.552 0.016 285.938)",
  placeholder: "oklch(0.552 0.016 285.938)",
  secondaryLabel: "oklch(0.552 0.016 285.938)",
  iconMuted: "oklch(0.552 0.016 285.938)",
  error: "oklch(0.637 0.237 25.331)",
  errorForeground: "oklch(0.505 0.213 27.518)",
  errorSurface: "color(srgb 0.982613 0.171874 0.213126 / 0.08)",
  warning: "oklch(0.769 0.188 70.08)",
  warningForeground: "oklch(0.555 0.163 48.998)",
  warningSurface: "color(srgb 0.994197 0.602133 -0.217475 / 0.08)",
  update: "oklch(0.488 0.217 264)",
  updateForeground: "oklch(0.488 0.217 264)",
  updateSurface: "#e0e6f7",
  accentSurface: "oklch(0.967 0.001 286.375)",
  accentSurfaceForeground: "oklch(0.21 0.006 285.885)",
  messageSurface: "color(srgb 0.922215 0.922385 0.930152)",
  messageForeground: "oklch(0.21 0.006 285.885)",
  messageAction: "oklch(0.488 0.217 264)",
  messageActionForeground: "rgb(255, 255, 255)",
  messageActionHover: "color(srgb 0.192689 0.375398 0.860666)",
  codeBackground: "color(srgb 0.998933 0.998951 0.998953)",
  codeForeground: "oklch(0.21 0.006 285.885)",
  sidebar: "oklch(0.985 0 none)",
  sidebarForeground: "oklch(0.21 0.006 285.885)",
  sidebarMutedForeground: "oklch(0.552 0.016 285.938)",
  sidebarControlSurface: "oklch(0.967 0.001 286.375)",
  sidebarRowHover: "oklch(0.992 0 0)",
  sidebarRowActive: "rgb(255, 255, 255)",
  sidebarRowSelected: "rgb(255, 255, 255)",
  sidebarBorder: "oklch(0.92 0.004 286.32)",
  terminalBackground: "oklch(0.992 0 0)",
  terminalForeground: "oklch(0.21 0.006 285.885)",
  terminalCursor: "rgb(38, 56, 78)",
  terminalSelection: "rgba(37, 63, 99, 0.2)",
  terminalScrollbar: "#d6d6d6",
  terminalScrollbarHover: "#bdbdbd",
};

const DARK_COLORS = {
  searchMatchBackground: "#8c6c1f",
  searchMatchForeground: "#f5f5f5",
  searchMatchActiveBackground: "#eea52b",
  searchMatchActiveForeground: "#21180a",
  canvas: "rgb(0, 0, 0)",
  chrome: "rgb(0, 0, 0)",
  toolbar: "rgb(0, 0, 0)",
  toolbarForeground: "oklch(0.97 0 none)",
  toolbarBorder: "oklab(0.999994 0.0000455678 0.0000200868 / 0.08)",
  toolbarControl: "color(srgb 0.0681953 0.0682112 0.0682127)",
  toolbarControlForeground: "oklch(0.97 0 none)",
  toolbarControlHover: "oklab(0.999994 0.0000455678 0.0000200868 / 0.04)",
  surface: "color(srgb 0.0681953 0.0682112 0.0682127)",
  surfaceRaised: "color(srgb 0.0681953 0.0682112 0.0682127)",
  surfaceOverlay: "color(srgb 0.0681953 0.0682112 0.0682127)",
  text: "oklch(0.97 0 none)",
  textMuted: "#818181",
  border: "oklab(0.999994 0.0000455678 0.0000200868 / 0.08)",
  input: "oklab(0.999994 0.0000455678 0.0000200868 / 0.11)",
  focus: "oklch(0.571 0.21 264)",
  accent: "#346bf1",
  accentForeground: "#ffffff",
  secondary: "oklab(0.999994 0.0000455678 0.0000200868 / 0.03)",
  secondaryForeground: "oklch(0.97 0 none)",
  muted: "oklab(0.999994 0.0000455678 0.0000200868 / 0.03)",
  mutedForeground: "oklch(0.708 0 none)",
  placeholder: "oklch(0.708 0 none)",
  secondaryLabel: "oklch(0.708 0 none)",
  iconMuted: "oklch(0.708 0 none)",
  error: "color(srgb 0.984352 0.254686 0.291814)",
  errorForeground: "oklch(0.704 0.191 22.216)",
  errorSurface: "color(srgb 0.984352 0.254686 0.291814 / 0.16)",
  warning: "oklch(0.769 0.188 70.08)",
  warningForeground: "oklch(0.828 0.189 84.429)",
  warningSurface: "color(srgb 0.994197 0.602133 -0.217475 / 0.16)",
  update: "oklch(0.571 0.21 264)",
  updateForeground: "oklch(0.707 0.165 254.624)",
  updateSurface: "#121b34",
  accentSurface: "oklab(0.999994 0.0000455678 0.0000200868 / 0.04)",
  accentSurfaceForeground: "oklch(0.97 0 none)",
  messageSurface: "color(srgb 0.116226 0.116242 0.116243)",
  messageForeground: "oklch(0.97 0 none)",
  messageAction: "oklch(0.571 0.21 264)",
  messageActionForeground: "rgb(255, 255, 255)",
  messageActionHover: "color(srgb 0.183863 0.377825 0.850486)",
  codeBackground: "color(srgb 0.0613758 0.0613901 0.0613914)",
  codeForeground: "oklch(0.97 0 none)",
  sidebar: "color(srgb 0.0681953 0.0682112 0.0682127)",
  sidebarForeground: "oklch(0.97 0 none)",
  sidebarMutedForeground: "oklch(0.708 0 none)",
  sidebarControlSurface: "oklab(0.999994 0.0000455678 0.0000200868 / 0.03)",
  sidebarRowHover: "oklab(0.999994 0.0000455678 0.0000200868 / 0.04)",
  sidebarRowActive: "oklab(0.999994 0.0000455678 0.0000200868 / 0.04)",
  sidebarRowSelected: "oklab(0.999994 0.0000455678 0.0000200868 / 0.03)",
  sidebarBorder: "oklab(0.999994 0.0000455678 0.0000200868 / 0.08)",
  terminalBackground: "rgb(0, 0, 0)",
  terminalForeground: "oklch(0.97 0 none)",
  terminalCursor: "rgb(180, 203, 255)",
  terminalSelection: "rgba(180, 203, 255, 0.25)",
  terminalScrollbar: "#222222",
  terminalScrollbarHover: "#363636",
};

fs.mkdirSync(path.join(ROOT, "themes"), { recursive: true });

const theme = {
  version: 1,
  name: "T3 Default · Antigravity",
  appearance: "light",
  colors: BASE_COLORS,
  variants: { dark: DARK_COLORS },
  css: buildCss(),
};
const outPath = path.join(ROOT, "themes", "t3-default-antigravity.json");
fs.writeFileSync(outPath, JSON.stringify(theme, null, 2) + "\n", "utf8");
console.log("Wrote", path.relative(ROOT, outPath), `(${theme.css.length} chars CSS)`);
