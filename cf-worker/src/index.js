// Discord Rich Presence 用: splatoon3.ink のステージ画像2枚を上下に並べた正方形画像を返す
//   GET /v/<ステージA>/<ステージB>.jpg
//   <ステージ> は assets.splatoon3.ink の stage_img/icon/low_resolution/ のファイル名 (拡張子なし)
// サーモンランなど1枚のとき: 高解像度の画像の真ん中を正方形に切り抜いて返す
//   GET /s/<ステージ>.jpg
//   (横長のまま渡すと、Discord が小さく縮めてから正方形に切り抜くのでボケる)
import { PhotonImage, crop, resize, SamplingFilter } from "@cf-wasm/photon";

const SRC = "https://assets.splatoon3.ink/splatnet/v3/stage_img/icon/low_resolution/";
const SRC_HI = "https://assets.splatoon3.ink/splatnet/v3/stage_img/icon/high_resolution/";
const SQ = 512; // 1枚のときの正方形の大きさ
const ID = /^[0-9a-f]{64}_\d+$/; // splatoon3.ink の画像以外は取りに行かない (オープンプロキシにしない)
const W = 400, H = 200; // 1枚の大きさ (元画像も 400x200)
const GAP = 3; // 境目の線の太さ(px)

async function stage(id) {
  const r = await fetch(SRC + id + ".png", { cf: { cacheTtl: 86400 * 30, cacheEverything: true } });
  if (!r.ok) throw new Error("stage " + r.status);
  let img = PhotonImage.new_from_byteslice(new Uint8Array(await r.arrayBuffer()));
  if (img.get_width() !== W || img.get_height() !== H) {
    const fit = resize(img, W, H, SamplingFilter.Lanczos3);
    img.free();
    img = fit;
  }
  const px = img.get_raw_pixels();
  img.free();
  return px;
}

async function compose(a, b) {
  const [top, bottom] = await Promise.all([stage(a), stage(b)]);
  const row = W * 4;
  const out = new Uint8Array(row * H * 2);
  out.set(top, 0);
  out.set(bottom, row * H);
  // 真ん中に濃い線を引いて2枚の境目を分かりやすくする
  for (let y = H - GAP; y < H + GAP; y++) {
    for (let x = 0; x < W; x++) {
      const i = y * row + x * 4;
      out[i] = 20; out[i + 1] = 18; out[i + 2] = 28; out[i + 3] = 255;
    }
  }
  const img = new PhotonImage(out, W, H * 2);
  const jpg = img.get_bytes_jpeg(88);
  img.free();
  return jpg;
}

async function square(id) {
  const r = await fetch(SRC_HI + id + ".png", { cf: { cacheTtl: 86400 * 30, cacheEverything: true } });
  if (!r.ok) throw new Error("stage " + r.status);
  const img = PhotonImage.new_from_byteslice(new Uint8Array(await r.arrayBuffer()));
  const w = img.get_width(), h = img.get_height(), s = Math.min(w, h);
  const x = Math.floor((w - s) / 2), y = Math.floor((h - s) / 2);
  const sq = crop(img, x, y, x + s, y + s);
  img.free();
  let out = sq;
  if (s !== SQ) {
    out = resize(sq, SQ, SQ, SamplingFilter.Lanczos3);
    sq.free();
  }
  const jpg = out.get_bytes_jpeg(90);
  out.free();
  return jpg;
}

export default {
  async fetch(req, env, ctx) {
    const url = new URL(req.url);
    const m = url.pathname.match(/^\/v\/([^/]+)\/([^/]+)\.jpg$/);
    const one = url.pathname.match(/^\/s\/([^/]+)\.jpg$/);
    const ok = m ? ID.test(m[1]) && ID.test(m[2]) : one ? ID.test(one[1]) : false;
    if (req.method !== "GET" || !ok) {
      return new Response("not found", { status: 404 });
    }
    const cache = caches.default;
    const hit = await cache.match(req);
    if (hit) return hit;
    let body;
    try {
      body = m ? await compose(m[1], m[2]) : await square(one[1]);
    } catch (e) {
      return new Response("upstream error", { status: 502 });
    }
    const res = new Response(body, {
      headers: { "Content-Type": "image/jpeg", "Cache-Control": "public, max-age=31536000, immutable" },
    });
    ctx.waitUntil(cache.put(req, res.clone()));
    return res;
  },
};
