// The lexicon's matching rules, as in eurus/lexicon.py: used to show which words of a headline or lead
// made Eurus count an article under a framing or topic. Kept free of browser APIs so the test-suite can
// check that Python and the browser agree.

const W = "[\\p{L}\\p{N}_]";                 // Python's \w
const isWord = (ch) => /[\p{L}\p{N}_]/u.test(ch);
const esc = (s) => s.replace(/[\\^$.*+?()[\]{}|/]/g, "\\$&");

// Characters that web pages carry invisibly inside or between words, and unusual spaces: as INVISIBLE and
// SPACES in eurus/lexicon.py (dropped, and matched as plain spaces). Note \u0307 (combining dot above).
const INVISIBLE = /[\u00ad\u0301\u0307\u180e\u200b\u200c\u200d\u2060\ufeff]/g;
const SPACES = /[\x1c-\x1f\x85\xa0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000]/g;
const clean = (s) => s.replace(/I\u0307/g, "İ").replace(INVISIBLE, "").replace(SPACES, " ");

/** Python's normalize(): Turkish-aware or English lower case, circumflexes folded, unified spaces and dashes. */
export function normalize(s, lang = "en") {
  let r = String(s).replace(/İ/g, "i");
  if (lang === "tr") r = r.replace(/I/g, "ı");
  return r
    .replace(/[Ââ]/g, "a")
    .replace(/[Îî]/g, "i")
    .replace(/[Ûû]/g, "u")
    .toLowerCase()
    .replace(/\u0307/g, "")
    .replace(/\u00a0/g, " ")
    .replace(/[‑‐]/g, "-");
}

/** The matching form of a pattern or of context text (lex_normalize). */
export const lexNormalize = (s, lang = "en") => normalize(clean(s), lang);

/** normalize() one UTF-16 unit at a time, so that offsets stay valid in the original text. */
export function normSameLength(s, lang = "en") {
  const whole = normalize(s, lang);
  if (whole.length === s.length) return whole;  // as Python: nearly always
  let out = "";
  for (let i = 0; i < s.length; i++) {
    const n = normalize(s[i], lang);
    out += n.length === 1 ? n : s[i];
  }
  return out;
}

/** The text to match in, and where each of its units is in s (null: at the same offset): Python's prepare(). */
export function prepare(s, lang = "en") {
  const t = clean(s);
  if (t.length === s.length) return [normSameLength(t, lang), null];
  const where = [];
  for (let i = 0; i < s.length; i++) {
    INVISIBLE.lastIndex = 0;
    if (!INVISIBLE.test(s[i])) where.push(i);
  }
  return [normSameLength(t, lang), where];
}

const back = ([a, b], where) => (where ? [where[a], where[b - 1] + 1] : [a, b]);

/** A pattern as a regular expression: * is any ending, ~ up to three words, plus Turkish apostrophe suffixes. */
export function patternSource(pattern, lang = "en") {
  const words = lexNormalize(pattern, lang).split(/\s+/).filter(Boolean);
  const apos = lang === "tr" ? `(?:['’]${W}+)?` : "";
  let src = "";
  words.forEach((w, i) => {
    if (w === "~") {
      src += "(?:\\S+\\s+){0,3}[^\\p{L}\\p{N}_\\s]*";
      return;
    }
    src += w.endsWith("*")
      ? `${esc(w.slice(0, -1))}${W}*(?:['’]${W}+)?`
      : `${esc(w)}${apos}`;
    if (i < words.length - 1) src += "[\\s ]+";
  });
  const tail = words[words.length - 1].endsWith("*") ? "" : `(?!${W})`;
  return `(?<!${W})${src}${tail}`;
}

const alternation = (patterns, flags = "gu", lang = "en") => (patterns && patterns.length
  ? new RegExp(patterns.map((p) => `(?:${patternSource(p, lang)})`).join("|"), flags) : null);

function windowEdge(t, i, limit, left) {
  i = Math.max(0, Math.min(t.length, i));
  if (left) while (i > 0 && i < limit && isWord(t[i - 1])) i++;
  else while (i > limit && i < t.length && isWord(t[i])) i--;
  return i;
}

class Group {
  constructor(match, ctx = [], not = [], lang = "en") {
    this.rx = alternation(match, "gu", lang);
    this.ctx = alternation(ctx, "u", lang);  // only tested, never iterated: no global state
    this.not = alternation(not, "gu", lang);
  }

  /** Every counted match in the normalised text t: [[start, end], …]. */
  all(t, extra, window, firstOnly = false) {
    const out = [];
    const excl = this.not ? [...t.matchAll(this.not)].map((m) => [m.index, m.index + m[0].length]) : [];
    for (const m of t.matchAll(this.rx)) {
      const a = m.index, b = a + m[0].length;
      if (excl.some(([c, d]) => c <= a && b <= d)) continue;
      if (this.ctx) {
        let around = t.slice(0, a) + " ".repeat(b - a) + t.slice(b);
        if (window !== null && window !== undefined) {
          around = around.slice(windowEdge(t, a - window, a, true), windowEdge(t, b + window, b, false));
        }
        if (!this.ctx.test(around) && !(extra && this.ctx.test(extra))) continue;
      }
      out.push([a, b]);
      if (firstOnly) break;
    }
    return out;
  }
}

/**
 * Compile the narratives of meta.json: {tr: [[id, [Group…]], …], en: …}.
 * Context names in `with` are resolved against meta.contexts (which include the topics).
 */
export function compileLexicon(narratives, contexts = {}) {
  const out = { tr: [], en: [] };
  for (const lang of ["tr", "en"]) {
    for (const n of narratives) {
      const pats = (n.patterns && n.patterns[lang]) || [];
      const plain = pats.filter((p) => typeof p === "string");
      const groups = plain.length ? [new Group(plain, [], [], lang)] : [];
      for (const p of pats) {
        if (typeof p === "string") continue;
        const ctx = (p.with || []).flatMap((c) => (contexts[c] && contexts[c][lang]) || []);
        groups.push(new Group(p.match, ctx, p.not || [], lang));
      }
      if (groups.length) out[lang].push([n.id, groups]);
    }
  }
  return out;
}

/** narrative id → [start, end] of its first counted occurrence (the Python Lexicon.find). */
export function find(lex, text, lang, extra = "", window = null) {
  const hits = {};
  if (!text) return hits;
  const [t, where] = prepare(text, lang);
  const e = extra ? lexNormalize(extra, lang) : "";
  for (const [id, groups] of lex[lang] || []) {
    let best = null;
    for (const g of groups) {
      const [span] = g.all(t, e, window, true);
      if (span && (!best || span[0] < best[0])) best = span;
    }
    if (best) hits[id] = back(best, where);
  }
  return hits;
}

/** Every counted occurrence of one narrative in text, for highlighting: [[start, end], …] in order. */
export function spans(lex, text, lang, id, extra = "") {
  if (!text) return [];
  const entry = (lex[lang] || []).find(([nid]) => nid === id);
  if (!entry) return [];
  const [t, where] = prepare(text, lang);
  const e = extra ? lexNormalize(extra, lang) : "";
  return entry[1].flatMap((g) => g.all(t, e, null)).sort((x, y) => x[0] - y[0]).map((s) => back(s, where));
}
