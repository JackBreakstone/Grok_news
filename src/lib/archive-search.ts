export type ArchiveHit = {
  markdown: string;
  count: number;
  words: string[];
};

function fold(value: string) {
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

function hasWord(folded: string, word: string) {
  const stem = word.length >= 4 ? word.slice(0, Math.min(5, word.length)) : word;
  const body = stem.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const rest = word.length >= 4 ? "[\\p{L}\\p{N}]*" : "";
  return new RegExp(`(?<![\\p{L}\\p{N}])${body}${rest}(?![\\p{L}\\p{N}])`, "u").test(folded);
}

function hasAll(text: string, words: string[]) {
  const folded = fold(text);
  return words.every((word) => hasWord(folded, word));
}

function blocksOf(markdown: string) {
  if (markdown.startsWith("**Стенограмма")) {
    return markdown
      .split(/\n{2,}/)
      .map((part) => part.trim())
      .filter((part) => part.length > 40);
  }
  return markdown
    .split(/\n(?=### )/)
    .map((part) => part.trim())
    .filter((part) => part.startsWith("### "));
}

export function searchArchiveFiles(
  files: { name: string; markdown: string }[],
  query: string,
  limit = 40,
): ArchiveHit {
  const words = queryWords(query);
  if (!words.length) return { markdown: "", count: 0, words: [] };
  const parts: string[] = [`# Найдено в архиве`, "", `Запрос: ${query.trim()}`, ""];
  let count = 0;
  for (const file of files) {
    const hits = blocksOf(file.markdown).filter((block) => hasAll(block, words));
    if (!hits.length) continue;
    parts.push(`## ${file.name}`, "");
    for (const hit of hits) {
      if (count >= limit) {
        parts.push("Показаны первые 40 фрагментов.", "");
        return { markdown: parts.join("\n"), count, words };
      }
      parts.push(hit, "");
      count += 1;
    }
  }
  if (!count) {
    return { markdown: `# Найдено в архиве\n\nПо запросу «${query.trim()}» фрагментов нет.\n`, count: 0, words };
  }
  return { markdown: parts.join("\n"), count, words };
}
