// Text rules shared with the Python index builder (eurus/textproc.py, eurus/build.py).
// Kept free of browser APIs so the test-suite can check both sides agree.

export const norm = (s) =>
  String(s)
    .replace(/İ/g, "i")
    .replace(/[Ââ]/g, "a")
    .replace(/[Îî]/g, "i")
    .replace(/[Ûû]/g, "u")
    .toLowerCase()
    .replace(/\u0307/g, "");

export const normTr = (s) =>
  String(s)
    .replace(/İ/g, "i")
    .replace(/I/g, "ı")
    .replace(/[Ââ]/g, "a")
    .replace(/[Îî]/g, "i")
    .replace(/[Ûû]/g, "u")
    .toLowerCase()
    .replace(/\u0307/g, "");

/** Word tokens: letters/digits, numbers only with 2–4 digits, words of 2+ characters. */
export function tokenize(s, lang = "en") {
  const n = lang === "tr" ? normTr(s) : norm(s);
  return (n.match(/[\p{L}\p{N}]+/gu) || [])
    .filter((w) => (/^\d+$/.test(w) ? w.length >= 2 && w.length <= 4 : w.length >= 2));
}

/** Index shard of a word: hash of its first four characters, modulo the number of shards. */
export function bucket(s, nb) {
  let h = 0;
  for (const ch of s.slice(0, 4)) h = (Math.imul(h, 31) + ch.charCodeAt(0)) >>> 0;
  return h % nb;
}
