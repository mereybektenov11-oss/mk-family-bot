// Runs inside the video page: every frame is drawn by seek(), converted to BT.709 limited range, encoded to
// H.264 by the browser and written as a plain MP4 with the index in front (so it starts before it has loaded).
window.encode = async (fps = 30) => {
  const canvas = document.querySelector('canvas'), ctx = canvas.getContext('2d');
  const W = canvas.width, H = canvas.height, count = Math.round(DURATION * fps);
  const colorSpace = {primaries: 'bt709', transfer: 'bt709', matrix: 'bt709', fullRange: false};
  const samples = [], keys = [];
  let avcC, failure;
  const encoder = new VideoEncoder({
    output: (chunk, meta) => {
      if (meta?.decoderConfig?.description) avcC = new Uint8Array(meta.decoderConfig.description);
      const data = new Uint8Array(chunk.byteLength);
      chunk.copyTo(data);
      samples.push(data);
      if (chunk.type === 'key') keys.push(samples.length);
    },
    error: e => { failure = e; },
  });
  encoder.configure({codec: 'avc1.640028', width: W, height: H, bitrate: 5_000_000, framerate: fps, avc: {format: 'avc'}});

  const yuv = new Uint8Array(W * H * 3 / 2);
  for (let frame = 0; frame < count; frame++) {
    window.seek(frame / fps);
    const rgb = ctx.getImageData(0, 0, W, H).data;
    for (let y = 0; y < H; y += 2) for (let x = 0; x < W; x += 2) {
      let r = 0, g = 0, b = 0;
      for (const [dx, dy] of [[0, 0], [1, 0], [0, 1], [1, 1]]) {
        const p = ((y + dy) * W + x + dx) * 4, R = rgb[p], G = rgb[p + 1], B = rgb[p + 2];
        yuv[(y + dy) * W + x + dx] = ((47 * R + 157 * G + 16 * B + 128) >> 8) + 16;
        r += R; g += G; b += B;
      }
      const c = (y / 2) * (W / 2) + x / 2;
      yuv[W * H + c] = ((-26 * r - 87 * g + 112 * b + 512) >> 10) + 128;
      yuv[W * H * 5 / 4 + c] = ((112 * r - 102 * g - 10 * b + 512) >> 10) + 128;
    }
    const picture = new VideoFrame(yuv, {format: 'I420', codedWidth: W, codedHeight: H, timestamp: Math.round(frame * 1e6 / fps), colorSpace});
    encoder.encode(picture, {keyFrame: frame % (fps * 2) === 0});
    picture.close();
    while (encoder.encodeQueueSize > 4) await new Promise(done => setTimeout(done, 5));
    if (failure) throw failure;
  }
  await encoder.flush();
  if (failure) throw failure;

  const bytes = (...parts) => {
    const out = new Uint8Array(parts.reduce((n, p) => n + p.length, 0));
    let at = 0;
    for (const p of parts) { out.set(p, at); at += p.length; }
    return out;
  };
  const u32 = (...values) => bytes(...values.map(v => new Uint8Array([v >>> 24, v >>> 16, v >>> 8, v])));
  const u16 = (...values) => bytes(...values.map(v => new Uint8Array([v >>> 8, v])));
  const str = s => new TextEncoder().encode(s);
  const box = (type, ...parts) => { const body = bytes(...parts); return bytes(u32(body.length + 8), str(type), body); };
  const matrix = u32(0x10000, 0, 0, 0, 0x10000, 0, 0, 0, 0x40000000);

  const avc1 = box('avc1', u32(0), u16(0, 1), u32(0, 0, 0, 0), u16(W, H), u32(0x480000, 0x480000, 0), u16(1),
    new Uint8Array(32), u16(24, 0xffff), box('avcC', avcC), box('colr', str('nclx'), u16(1, 1, 1), new Uint8Array([0])));
  const moov = offset => box('moov',
    box('mvhd', u32(0, 0, 0, fps, count, 0x10000), u16(0x100, 0), u32(0, 0), matrix, u32(0, 0, 0, 0, 0, 0, 2)),
    box('trak',
      box('tkhd', u32(3, 0, 0, 1, 0, count, 0, 0), u16(0, 0, 0, 0), matrix, u32(W << 16, H << 16)),
      box('mdia',
        box('mdhd', u32(0, 0, 0, fps, count), u16(0x55c4, 0)),
        box('hdlr', u32(0, 0), str('vide'), u32(0, 0, 0), str('video\0')),
        box('minf',
          box('vmhd', u32(1), u16(0, 0, 0, 0)),
          box('dinf', box('dref', u32(0, 1), box('url ', u32(1)))),
          box('stbl',
            box('stsd', u32(0, 1), avc1),
            box('stts', u32(0, 1, count, 1)),
            box('stss', u32(0, keys.length, ...keys)),
            box('stsc', u32(0, 1, 1, count, 1)),
            box('stsz', u32(0, 0, count, ...samples.map(s => s.length))),
            box('stco', u32(0, 1, offset)))))));
  const ftyp = box('ftyp', str('isom'), u32(0x200), str('isomiso2avc1mp41'));
  const index = moov(ftyp.length + moov(0).length + 8);
  const media = samples.reduce((n, s) => n + s.length, 0);
  const blob = new Blob([ftyp, index, u32(media + 8), str('mdat'), ...samples]);
  const url = await new Promise(done => { const r = new FileReader(); r.onload = () => done(r.result); r.readAsDataURL(blob); });
  window.__video = url.slice(url.indexOf(',') + 1);
  return {length: window.__video.length, frames: samples.length, expected: count};
};
