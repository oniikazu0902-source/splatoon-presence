// Discord Rich Presence 用: splatoon3.ink のステージ画像2枚を上下に並べた正方形画像を返す
//   GET /v/<ステージA>/<ステージB>.jpg
//   <ステージ> は assets.splatoon3.ink の stage_img/icon/low_resolution/ のファイル名 (拡張子なし)
import { PhotonImage, resize, SamplingFilter } from "@cf-wasm/photon";

const SRC = "https://assets.splatoon3.ink/splatnet/v3/stage_img/icon/low_resolution/";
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

export default {
  async fetch(req, env, ctx) {
    const url = new URL(req.url);
    const m = url.pathname.match(/^\/v\/([^/]+)\/([^/]+)\.jpg$/);
    if (req.method !== "GET" || !m || !ID.test(m[1]) || !ID.test(m[2])) {
      return new Response("not found", { status: 404 });
    }
    const cache = caches.default;
    const hit = await cache.match(req);
    if (hit) return hit;
    let body;
    try {
      body = await compose(m[1], m[2]);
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
