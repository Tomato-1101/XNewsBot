// スマホ通知の鍵を1組作って標準出力へ(初回に1度だけ。作り直すと全端末の登録が無効になる)。
//   node scripts/make-vapid.mjs | npx wrangler secret put VAPID_PRIVATE_JWK
const { privateKey } = await crypto.subtle.generateKey({ name: "ECDSA", namedCurve: "P-256" }, true, ["sign", "verify"]);
const { kty, crv, x, y, d } = await crypto.subtle.exportKey("jwk", privateKey);
process.stdout.write(JSON.stringify({ kty, crv, x, y, d }));
