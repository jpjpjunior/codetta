// Timed lyrics: reading LRC (with word timings when it has them) and working out which word is being sung.

const STAMP = /\[(\d{1,3}):(\d{2})(?:[.:](\d{1,3}))?\]/g;
const WORD_STAMP = /<(\d{1,3}):(\d{2})(?:[.:](\d{1,3}))?>/g;
const seconds = (m) => Number(m[1]) * 60 + Number(m[2]) + (m[3] ? Number(`0.${m[3]}`) : 0);
// Scripts written without spaces: each character is sung by itself.
const NO_SPACES = /[぀-ヿ㐀-鿿가-힯฀-๿]/;

/** The words of a line that times each one: "<00:12.00>Hel<00:12.40>lo <00:13.00>" -> [{t, text}] and when the line ends. */
function timedWords(body, lineStart, offset) {
  const words = [];
  let last = 0, at = lineStart, end = null;
  const push = (text, t) => { if (text) words.push({ t, text }); };
  for (const m of body.matchAll(WORD_STAMP)) {
    push(body.slice(last, m.index), at);
    at = Math.max(0, seconds(m) - offset);
    last = m.index + m[0].length;
  }
  const rest = body.slice(last);
  if (rest.trim()) push(rest, at); else end = at; // a stamp after the last word says when the line ends
  // Spaces belong to the word before them, so a word never starts with one.
  const out = [];
  for (const w of words) {
    if (!w.text.trim() && out.length) out[out.length - 1].text += w.text;
    else if (w.text.trim()) out.push({ t: w.t, text: w.text.replace(/^\s+/, "") });
  }
  return { words: out, end };
}

/** A line with no word timings, cut into the pieces a singer would sing one after another. */
function pieces(text) {
  if (NO_SPACES.test(text)) return [...text].reduce((out, ch) => {
    if (/\s/.test(ch) && out.length) out[out.length - 1] += ch; else out.push(ch);
    return out;
  }, []);
  return text.match(/\S+\s*/g) || [];
}

/** How long a piece takes to sing, roughly: longer words take longer. */
const weight = (piece) => 0.22 + 0.06 * Math.min(12, piece.trim().length);

/** "[01:23.45] line" (several stamps per line allowed; [offset:+250] honoured) -> sorted
 *  [{t, end, text, words: [{t, end, text}], exact}]. ``exact``: the lyrics time each word themselves
 *  (enhanced LRC); otherwise the words are spread over the line, which is close but not exact. */
export function parseLrc(text) {
  let offset = 0;
  const lines = [];
  for (const raw of text.split(/\r?\n/)) {
    const off = /^\[offset:\s*([+-]?\d+)\]/i.exec(raw);
    if (off) { offset = Number(off[1]) / 1000; continue; }
    const stamps = [...raw.matchAll(STAMP)];
    if (!stamps.length) continue;
    const body = raw.replace(/\[[^\]]*\]/g, "").trim();
    const exact = stamps.length === 1 && WORD_STAMP.test(body);
    WORD_STAMP.lastIndex = 0;
    const plain = body.replace(WORD_STAMP, "").replace(/\s+/g, " ").trim();
    for (const m of stamps) {
      const t = Math.max(0, seconds(m) - offset);
      const timed = exact ? timedWords(body, t, offset) : null;
      lines.push({ t, text: plain, exact: !!timed?.words.length, words: timed?.words || [], end: timed?.end ?? null });
    }
  }
  lines.sort((a, b) => a.t - b.t);
  lines.forEach((line, i) => {
    const next = lines[i + 1]?.t ?? Infinity;
    if (line.exact) {
      const last = line.words[line.words.length - 1];
      const end = line.end != null && line.end > last.t ? line.end : Math.min(next, last.t + weight(last.text) * 2);
      line.words.forEach((w, k) => { w.end = line.words[k + 1]?.t ?? end; });
      line.end = end;
      return;
    }
    // No word timings: spread the words over the line. A long gap before the next line is the
    // band playing, not the singer holding the last word, so the line is given a natural length.
    const parts = pieces(line.text);
    const natural = parts.reduce((sum, p) => sum + weight(p), 0);
    const length = Math.min(Math.max(0.2, next - line.t - 0.05), natural * 1.4);
    let at = line.t;
    line.words = parts.map((p) => {
      const w = { t: at, text: p };
      at += length * (weight(p) / (natural || 1));
      w.end = at;
      return w;
    });
    line.end = line.t + length;
  });
  return lines;
}

/** The line being sung at ``t`` (-1 before the first). */
export function lineAt(lines, t) {
  let lo = 0, hi = lines.length - 1, idx = -1;
  while (lo <= hi) { const mid = (lo + hi) >> 1; if (lines[mid].t <= t) { idx = mid; lo = mid + 1; } else hi = mid - 1; }
  return idx;
}

/** Where the singing is within a line: {word: index of the word being sung (words.length once
 *  they're all sung), part: how much of that word, 0 to 1}. */
export function wordAt(line, t) {
  const ws = line.words;
  for (let i = 0; i < ws.length; i++) {
    if (t < ws[i].t) return { word: i, part: 0 };
    if (t < ws[i].end) return { word: i, part: (t - ws[i].t) / Math.max(0.05, ws[i].end - ws[i].t) };
  }
  return { word: ws.length, part: 0 };
}

function formatStamp(totalSec) {
  const clamped = Math.max(0, totalSec);
  const cs = Math.round(clamped * 100);
  const mins = Math.floor(cs / 6000);
  const secs = Math.floor((cs % 6000) / 100);
  const hund = cs % 100;
  return `${String(mins).padStart(2, "0")}:${String(secs).padStart(2, "0")}.${String(hund).padStart(2, "0")}`;
}

/** Shift every [mm:ss.xx] line stamp and <mm:ss.xx> word stamp in ``text`` by ``deltaSec`` seconds (clamped >= 0). */
export function shiftLrc(text, deltaSec) {
  if (!text || !deltaSec) return text;
  const shift = (open, close) => (_, m, s, f) => {
    const t = Number(m) * 60 + Number(s) + (f ? Number(`0.${f}`) : 0) + deltaSec;
    return `${open}${formatStamp(t)}${close}`;
  };
  return text.replace(STAMP, shift("[", "]")).replace(WORD_STAMP, shift("<", ">"));
}

