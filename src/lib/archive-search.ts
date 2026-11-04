export type ArchiveFile = {
  id: string;
  name: string;
};

const ENDINGS = [
  "иями",
  "ами",
  "ями",
  "ого",
  "ему",
  "ому",
  "ыми",
  "ими",
  "ах",
  "ях",
  "ом",
  "ем",
  "ой",
  "ей",
  "ий",
  "ый",
  "ая",
  "яя",
  "ое",
  "ее",
  "ую",
  "юю",
  "ые",
  "ие",
  "ов",
  "ев",
  "ам",
  "ям",
  "ии",
  "ия",
  "а",
  "я",
  "у",
  "ю",
  "е",
  "о",
  "ы",
  "и",
  "ь",
];

export function fold(value: string) {
  return value.toLowerCase().replace(/ё/g, "е");
}

export function queryWords(query: string) {
  const seen = new Set<string>();
  const words: string[] = [];
  for (const token of fold(query).split(/[^\p{L}\p{N}]+/u)) {
    if (token.length < 2 || seen.has(token)) continue;
    seen.add(token);
    words.push(token);
  }
  return words;
}

export function stemOf(word: string) {
  const folded = fold(word);
  for (const ending of ENDINGS) {
    if (folded.endsWith(ending) && folded.length - ending.length >= 3) {
      return folded.slice(0, -ending.length);
    }
  }
  return folded;
}

export function wordPattern(words: string[]) {
  const body = words
    .map((word) => {
      const stem = stemOf(word);
      const letters = [...stem]
        .map((ch) => (ch === "е" ? "[её]" : ch.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")))
        .join("");
      return stem.length >= 3 ? `${letters}[\\p{L}\\p{N}]*` : letters;
    })
    .filter(Boolean);
  if (!body.length) return null;
  return new RegExp(`(?<![\\p{L}\\p{N}])(?:${body.join("|")})(?![\\p{L}\\p{N}])`, "giu");
}

export function reviewHasWords(markdown: string, words: string[]) {
  if (!words.length) return false;
  const pattern = wordPattern(words);
  if (!pattern) return false;
  const folded = fold(markdown);
  return words.every((word) => {
    const one = wordPattern([word]);
    return one ? one.test(folded) : false;
  });
}

export function matchingReviews(
  files: { id: string; name: string; markdown: string; sample?: boolean; transcript?: boolean }[],
  query: string,
) {
  const words = queryWords(query);
  const hits = files.filter(
    (file) =>
      !file.sample &&
      !file.transcript &&
      file.markdown.startsWith("# Обзор") &&
      reviewHasWords(file.markdown, words),
  );
  return { words, files: hits.map((file) => ({ id: file.id, name: file.name })) };
}
