"use strict";
/* Reading a .zip in the browser, without loading it: used by upload.js for Google Takeout exports (and any zip of
   photos). unzipList(file) reads only the central directory at the end of the zip (Zip64 included: Takeout parts go
   up to 50 GB) and returns its entries; unzipBlob(entry) gives one entry's bytes as a Blob. A stored entry is a slice
   of the zip (no copy); a deflated one goes through the browser's DecompressionStream("deflate-raw"), with its
   CRC-32 and size checked. Nothing is written anywhere: each file is sent on as an upload of its own. */

const UNZIP_CRC = (() => {
  const t = new Uint32Array(256);
  for (let n = 0; n < 256; n++) {
    let c = n;
    for (let k = 0; k < 8; k++) c = c & 1 ? 0xEDB88320 ^ (c >>> 1) : c >>> 1;
    t[n] = c >>> 0;
  }
  return t;
})();

async function unzipRead(file, start, len) {
  if (start < 0 || len < 0 || start + len > file.size) throw new Error("the zip is cut short or damaged");
  return new DataView(await file.slice(start, start + len).arrayBuffer());
}

const unzipU64 = (v, o) => {                         // up to 2^53: plenty for any real zip
  const n = v.getUint32(o + 4, true) * 2 ** 32 + v.getUint32(o, true);
  if (!Number.isSafeInteger(n)) throw new Error("the zip is too big to read");
  return n;
};

/* [{name, path, dir, size, csize, method, crc, lhOffset, date, encrypted, zip}] for the files (folders left out). */
async function unzipList(file) {
  const tailLen = Math.min(file.size, 22 + 0xFFFF);
  if (tailLen < 22) throw new Error("not a zip file");
  const tail = await unzipRead(file, file.size - tailLen, tailLen);
  let eocd = -1;
  for (let i = tailLen - 22; i >= 0; i--) if (tail.getUint32(i, true) === 0x06054b50) { eocd = i; break; }
  if (eocd < 0) throw new Error("not a zip file (or only part of one)");
  let count = tail.getUint16(eocd + 10, true), cdSize = tail.getUint32(eocd + 12, true), cdOff = tail.getUint32(eocd + 16, true);
  if (count === 0xFFFF || cdSize === 0xFFFFFFFF || cdOff === 0xFFFFFFFF) {      // Zip64: its own end record
    const at = file.size - tailLen + eocd - 20;
    const loc = await unzipRead(file, at, 20);
    if (loc.getUint32(0, true) !== 0x07064b50) throw new Error("damaged Zip64 zip");
    const z = await unzipRead(file, unzipU64(loc, 8), 56);
    if (z.getUint32(0, true) !== 0x06064b50) throw new Error("damaged Zip64 zip");
    count = unzipU64(z, 32); cdSize = unzipU64(z, 40); cdOff = unzipU64(z, 48);
  }
  const cd = await unzipRead(file, cdOff, cdSize), utf8 = new TextDecoder("utf-8"), out = [];
  for (let p = 0, k = 0; k < count; k++) {
    if (p + 46 > cd.byteLength || cd.getUint32(p, true) !== 0x02014b50) throw new Error("damaged zip directory");
    const flags = cd.getUint16(p + 8, true), method = cd.getUint16(p + 10, true);
    const time = cd.getUint16(p + 12, true), date = cd.getUint16(p + 14, true), crc = cd.getUint32(p + 16, true);
    let csize = cd.getUint32(p + 20, true), size = cd.getUint32(p + 24, true);
    const nLen = cd.getUint16(p + 28, true), xLen = cd.getUint16(p + 30, true), cLen = cd.getUint16(p + 32, true);
    let lhOffset = cd.getUint32(p + 42, true);
    const path = utf8.decode(new Uint8Array(cd.buffer, cd.byteOffset + p + 46, nLen)).replace(/\\/g, "/");
    for (let x = p + 46 + nLen, end = x + xLen; x + 4 <= end;) {               // Zip64 sizes / offset
      const id = cd.getUint16(x, true), len = cd.getUint16(x + 2, true);
      if (id === 0x0001) {
        let q = x + 4;
        if (size === 0xFFFFFFFF) { size = unzipU64(cd, q); q += 8; }
        if (csize === 0xFFFFFFFF) { csize = unzipU64(cd, q); q += 8; }
        if (lhOffset === 0xFFFFFFFF) { lhOffset = unzipU64(cd, q); }
      }
      x += 4 + len;
    }
    p += 46 + nLen + xLen + cLen;
    if (path.endsWith("/")) continue;
    const parts = path.split("/").filter(s => s && s !== "." && s !== "..");
    const name = parts.pop();
    if (!name) continue;
    const d = new Date(1980 + (date >> 9), ((date >> 5) & 15) - 1, date & 31, time >> 11, (time >> 5) & 63, (time & 31) * 2);
    out.push({ name, path, dir: parts.join("/"), size, csize, method, crc, lhOffset, encrypted: !!(flags & 1),
               date: isNaN(d) ? 0 : d.getTime(), zip: file });
  }
  return out;
}

/* One entry's contents as a Blob. */
async function unzipBlob(e) {
  if (e.encrypted) throw new Error("it is password-protected in the zip");
  const lh = await unzipRead(e.zip, e.lhOffset, 30);
  if (lh.getUint32(0, true) !== 0x04034b50) throw new Error("damaged entry in the zip");
  const start = e.lhOffset + 30 + lh.getUint16(26, true) + lh.getUint16(28, true);
  if (start + e.csize > e.zip.size) throw new Error("the zip is cut short");
  const raw = e.zip.slice(start, start + e.csize);
  if (e.method === 0) return raw;
  if (e.method !== 8) throw new Error(`packed in a way this app can't unpack (zip method ${e.method})`);
  if (typeof DecompressionStream !== "function") throw new Error("this browser can't unpack zips; unzip it first");
  let crc = 0xFFFFFFFF, n = 0;
  const check = new TransformStream({
    transform(chunk, ctl) {
      for (let i = 0; i < chunk.length; i++) crc = UNZIP_CRC[(crc ^ chunk[i]) & 255] ^ (crc >>> 8);
      n += chunk.length;
      ctl.enqueue(chunk);
    },
  });
  const blob = await new Response(raw.stream().pipeThrough(new DecompressionStream("deflate-raw")).pipeThrough(check)).blob();
  if (n !== e.size || ((crc ^ 0xFFFFFFFF) >>> 0) !== e.crc) throw new Error("damaged in the zip (checksum doesn't match)");
  return blob;
}
