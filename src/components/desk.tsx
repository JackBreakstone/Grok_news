import { useEffect, useMemo, useState, type ReactNode } from "react";
import { Calendar, ChevronDown } from "lucide-react";
import reviewJson from "@/data/review.json";
import emptyJson from "@/data/empty.json";

type Block = {
  anchor: string;
  author: string;
  headline: string;
  time: string;
  stamp: string;
  reliability: string;
  type: string;
  topic: string;
  description: string;
  rank: number;
  country: string;
  archive: boolean;
  speech?: string;
  original?: string;
  language?: string;
  service?: string;
  event?: string;
  refs?: string[];
};

type Group = {
  header: string | null;
  event_title: string;
  blocks: Block[];
};

type Extra = {
  author: string;
  headline: string;
  reason: string;
  description: string;
  time: string;
  quote?: string;
  link?: string;
};

type ReviewFile = {
  title: string;
  empty: boolean;
  empty_phrase: string;
  highlights: { time: string; text: string }[];
  groups: Group[];
  additional: Extra[];
  markdown: string;
  dropped: string[];
  truncated_context: number;
};

type Generated = {
  id: string;
  name: string;
  since: string;
  until: string;
  markdown: string;
  empty: boolean;
};

type Preset = "1" | "3" | "8" | "prev" | null;

const review = reviewJson as ReviewFile;
const emptyReview = emptyJson as ReviewFile;

const FIXTURE_SINCE = "2026-11-03T15:00";
const FIXTURE_UNTIL = "2026-11-04T15:00";

function pad(value: number) {
  return String(value).padStart(2, "0");
}

function wallToMs(wall: string) {
  return Date.parse(`${wall}:00+03:00`);
}

function msToWall(ms: number) {
  const shifted = new Date(ms + 3 * 60 * 60 * 1000);
  return `${shifted.getUTCFullYear()}-${pad(shifted.getUTCMonth() + 1)}-${pad(shifted.getUTCDate())}T${pad(shifted.getUTCHours())}:${pad(shifted.getUTCMinutes())}`;
}

function nowWall() {
  return msToWall(Date.now());
}

function addHours(wall: string, hours: number) {
  return msToWall(wallToMs(wall) + hours * 60 * 60 * 1000);
}

function spaced(wall: string) {
  const [date, time] = wall.split("T");
  const [year, month, day] = date.split("-");
  const [hour, minute] = time.split(":");
  return `${day} . ${month} . ${year} ,  ${hour} : ${minute}`;
}

function dotted(wall: string) {
  const [date, time] = wall.split("T");
  const [year, month, day] = date.split("-");
  return `${day}.${month}.${year} ${time}`;
}

function fmtBound(wall: string) {
  const [date, time] = wall.split("T");
  const [year, month, day] = date.split("-");
  return `${time}; ${day}.${month}.${year}`;
}

function fileName(until: string) {
  const [date, time] = until.split("T");
  const [year, month, day] = date.split("-");
  return `обзор_${time.replace(":", ".")}_${day}.${month}.${year}`;
}

function hoursLabel(since: string, until: string) {
  const hours = (wallToMs(until) - wallToMs(since)) / 3600000;
  if (!Number.isFinite(hours) || hours < 0) return "0.0";
  return (Math.round(hours * 10) / 10).toFixed(1);
}

function parseRuStamp(stamp: string) {
  const match = stamp.match(/(\d{2}):(\d{2}),\s*(\d{2})\.(\d{2})\.(\d{4})/);
  if (!match) return Number.NaN;
  const [, hour, minute, day, month, year] = match;
  return Date.parse(`${year}-${month}-${day}T${hour}:${minute}:00+03:00`);
}

function sameMinute(left: string, right: string) {
  return left.slice(0, 16) === right.slice(0, 16);
}

function quoteSpeech(block: Block) {
  if (block.type === "В" || !block.speech) return false;
  return !block.speech.startsWith("Цитата") && !block.speech.startsWith("ПЕРЕВОД");
}

function blockMarkdown(block: Block, archive: boolean) {
  const speech = block.speech?.trim() ?? "";
  const spoken = !speech
    ? "ЦИТАТА НЕ ПРИВОДИТСЯ: фрагмент не подтверждён текстом источника."
    : quoteSpeech(block)
      ? `«${speech}»`
      : speech;
  const service = archive
    ? [block.service && block.service !== "—" ? block.service : "", "АРХИВ: высказывание вне периода обзора"]
        .filter(Boolean)
        .join("; ")
    : block.service || "—";
  const lines = [
    `### [${block.stamp}] — ${block.author} — ${block.headline}`,
    "",
    `**Событие:** ${block.event || "—"}`,
    "",
    `**Тема:** ${block.topic}`,
    "",
    `**Тип материала:** ${block.type}`,
    "",
    `**Достоверность:** ${block.reliability}`,
    "",
    `**Описание:** ${block.description}`,
    "",
    "**ПРЯМАЯ РЕЧЬ (перевод):**",
    "",
    spoken,
    "",
  ];
  if (block.original && block.language && block.language !== "ru" && quoteSpeech(block)) {
    lines.push("<details><summary>ПРЯМАЯ РЕЧЬ (оригинал)</summary>", "", block.original, "", "</details>", "");
  }
  lines.push("**Отсылки:**", "");
  if (block.refs?.length) {
    for (const url of block.refs) lines.push(`- ${url}`);
  } else {
    lines.push("- источник не указан");
  }
  lines.push("", `**Служебное:** ${service}`, "");
  return lines.join("\n");
}

function buildMarkdown(since: string, until: string) {
  if (sameMinute(since, FIXTURE_SINCE) && sameMinute(until, FIXTURE_UNTIL)) {
    return { markdown: review.markdown, empty: false };
  }
  const from = wallToMs(since);
  const to = wallToMs(until);
  const title = `Обзор [${fmtBound(since)} - ${fmtBound(until)}]`;
  const keptGroups: Group[] = [];
  const archive: Block[] = [];
  for (const group of review.groups) {
    const blocks = group.blocks.filter((block) => {
      const time = parseRuStamp(block.stamp);
      return time >= from && time <= to;
    });
    for (const block of group.blocks) {
      const time = parseRuStamp(block.stamp);
      if (time < from) archive.push(block);
    }
    if (blocks.length) keptGroups.push({ ...group, blocks });
  }
  const context = review.additional.filter((item) => {
    const time = parseRuStamp(item.time);
    return time >= from && time <= to;
  });
  if (!keptGroups.length && !context.length) {
    const phrase = emptyReview.empty_phrase.replace(
      /\[[^\]]+\]/,
      `[${fmtBound(since)} - ${fmtBound(until)}]`,
    );
    return { markdown: `# ${title}\n\n${phrase}\n`, empty: true };
  }
  const main = keptGroups.flatMap((group) => group.blocks);
  const highlights = [...main].sort(
    (left, right) => left.rank - right.rank || parseRuStamp(left.stamp) - parseRuStamp(right.stamp),
  );
  const shown = highlights.slice(0, 10);
  const parts = [`# ${title}`, ""];
  if (shown.length) {
    parts.push("## Главное за период", "");
    for (const item of shown) {
      parts.push(`- [${item.time}] — ${item.description}`);
    }
    parts.push("");
  }
  keptGroups.forEach((group) => {
    if (group.blocks.length >= 2 && group.header) {
      parts.push(group.header, "");
    }
    for (const block of group.blocks) parts.push(blockMarkdown(block, false));
  });
  if (archive.length && (main.length || context.length)) {
    parts.push("> Архив: высказывания того же корпуса вне выбранного периода.", "");
    for (const block of archive) parts.push(blockMarkdown(block, true));
  }
  if (context.length) {
    parts.push("## Дополнительный контекст", "");
    for (const item of context) {
      parts.push(
        `### [${item.time}] — ${item.author} — ${item.headline}`,
        "",
        `**Причина включения:** ${item.reason}`,
        "",
        `**Описание:** ${item.description}`,
        "",
        `**Цитата (если есть):** ${item.quote ? `«${item.quote}»` : "—"}`,
        "",
        `**Ссылка:** ${item.link || "источник не указан"}`,
        "",
      );
    }
  }
  return { markdown: parts.join("\n").trim() + "\n", empty: false };
}

function downloadMarkdown(markdown: string, filename: string) {
  const blob = new Blob([markdown], { type: "text/markdown;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  link.click();
  URL.revokeObjectURL(url);
}

const seeded: Generated = {
  id: "fixture",
  name: fileName(FIXTURE_UNTIL),
  since: FIXTURE_SINCE,
  until: FIXTURE_UNTIL,
  markdown: review.markdown,
  empty: false,
};

export function Desk() {
  const [since, setSince] = useState(FIXTURE_SINCE);
  const [until, setUntil] = useState(FIXTURE_UNTIL);
  const [preset, setPreset] = useState<Preset>(null);
  const [previousEnd, setPreviousEnd] = useState(FIXTURE_UNTIL);
  const [running, setRunning] = useState(false);
  const [files, setFiles] = useState<Generated[]>([seeded]);
  const [selectedId, setSelectedId] = useState(seeded.id);
  const [statusName, setStatusName] = useState(seeded.name);

  useEffect(() => {
    const now = nowWall();
    if (wallToMs(now) > wallToMs(FIXTURE_UNTIL)) {
      setUntil(now);
      setSince(FIXTURE_UNTIL);
      setPreset("prev");
    } else {
      setSince(FIXTURE_SINCE);
      setUntil(FIXTURE_UNTIL);
      setPreset(null);
    }
  }, []);

  const selected = files.find((file) => file.id === selectedId) ?? files[0];
  const invalid = wallToMs(since) >= wallToMs(until);

  function choosePreset(next: Exclude<Preset, null>) {
    const end = until;
    if (next === "prev") setSince(previousEnd);
    if (next === "1") setSince(addHours(end, -1));
    if (next === "3") setSince(addHours(end, -3));
    if (next === "8") setSince(addHours(end, -8));
    setPreset(next);
  }

  function launch() {
    if (running || invalid) return;
    setRunning(true);
    window.setTimeout(() => {
      const built = buildMarkdown(since, until);
      const next: Generated = {
        id: crypto.randomUUID(),
        name: fileName(until),
        since,
        until,
        markdown: built.markdown,
        empty: built.empty,
      };
      setFiles((current) => [next, ...current]);
      setSelectedId(next.id);
      setStatusName(next.name);
      setPreviousEnd(until);
      setPreset("prev");
      setRunning(false);
      document.getElementById("file-view")?.scrollIntoView({
        behavior: window.matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth",
        block: "start",
      });
    }, 420);
  }

  return (
    <div className="min-h-screen bg-night text-ink">
      <main className="mx-auto flex w-full max-w-3xl flex-col gap-6 px-4 py-8 sm:py-12">
        <section className="panel-shadow mx-auto w-full max-w-md rounded-card bg-card px-4 py-6 sm:px-6">
          <div className="mb-5 text-center">
            <h1 className="flex items-center justify-center gap-2 text-2xl font-semibold tracking-tight">
              <span className="status-led" />
              Новостной агент
            </h1>
            <p className="mx-auto mt-2 max-w-xs text-sm text-muted">
              Заявления европейских официальных лиц о ситуации вокруг Украины
            </p>
          </div>

          <p className="mb-3 text-xs font-semibold tracking-wide text-muted">ПЕРИОД ПОИСКА · МСК</p>
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <DateField
              label="С"
              value={since}
              onChange={(value) => {
                setSince(value);
                setPreset(null);
              }}
            />
            <DateField
              label="ПО"
              value={until}
              onChange={(value) => {
                setUntil(value);
                setPreset(null);
              }}
            />
          </div>

          <div className="mt-3 grid grid-cols-2 gap-2 sm:grid-cols-4">
            <PresetButton active={preset === "1"} onClick={() => choosePreset("1")}>
              1 час
            </PresetButton>
            <PresetButton active={preset === "3"} onClick={() => choosePreset("3")}>
              3 часа
            </PresetButton>
            <PresetButton active={preset === "8"} onClick={() => choosePreset("8")}>
              8 часов
            </PresetButton>
            <PresetButton active={preset === "prev"} onClick={() => choosePreset("prev")}>
              С прошлого
              <br />
              обзора*
            </PresetButton>
          </div>
          <p className="mt-2 text-xs text-muted">* с конца периода предыдущего обзора</p>

          <div className="mt-3 rounded-2xl border border-line bg-sheet px-3 py-3 text-sm">
            {dotted(since)} – {dotted(until)} мск · {hoursLabel(since, until)} ч
          </div>

          <button
            type="button"
            className="launch-btn mt-3 min-h-12 w-full rounded-2xl text-base font-semibold"
            onClick={launch}
            disabled={running || invalid}
          >
            {running ? "Идёт отбор…" : "Запустить агента"}
          </button>

          <div className="mt-3 rounded-2xl border border-line bg-sheet px-3 py-3 text-sm">
            {running ? (
              <span className="text-muted">Отбор высказываний…</span>
            ) : (
              <span className="text-ok">Готово: {statusName}</span>
            )}
          </div>
        </section>

        <FileWindow
          files={files}
          selectedId={selectedId}
          onSelect={setSelectedId}
          file={selected}
        />
      </main>
    </div>
  );
}

function DateField({
  label,
  value,
  onChange,
}: {
  label: string;
  value: string;
  onChange: (value: string) => void;
}) {
  return (
    <label className="block">
      <span className="mb-1 block text-xs font-semibold tracking-wide text-muted">{label}</span>
      <span className="relative flex min-h-12 items-center rounded-2xl border border-line bg-sheet px-3 shadow-sm">
        <span className="pointer-events-none pr-6 text-sm tracking-wide">{spaced(value)}</span>
        <Calendar className="pointer-events-none absolute right-3 h-4 w-4 text-muted" aria-hidden />
        <input
          type="datetime-local"
          className="absolute inset-0 cursor-pointer opacity-0"
          value={value}
          onChange={(event) => {
            if (event.target.value) onChange(event.target.value);
          }}
          aria-label={label === "С" ? "Начало периода, московское время" : "Конец периода, московское время"}
        />
      </span>
    </label>
  );
}

function PresetButton({
  active,
  onClick,
  children,
}: {
  active: boolean;
  onClick: () => void;
  children: ReactNode;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      className={`min-h-12 rounded-2xl border bg-sheet px-2 text-sm font-semibold leading-tight shadow-sm ${
        active ? "border-accent text-accent" : "border-line text-ink"
      }`}
    >
      {children}
    </button>
  );
}

function FileWindow({
  files,
  selectedId,
  onSelect,
  file,
}: {
  files: Generated[];
  selectedId: string;
  onSelect: (id: string) => void;
  file: Generated;
}) {
  return (
    <section id="file-view" className="panel-shadow rounded-card bg-card px-3 py-4 sm:px-5">
      <div className="flex items-center gap-3 rounded-2xl border border-line bg-sheet px-3 py-2">
        <span className="shrink-0 text-xs font-semibold tracking-wide text-muted">ФАЙЛ</span>
        <div className="relative min-w-0 flex-1">
          <select
            className="w-full appearance-none bg-transparent py-2 pr-8 text-sm outline-none"
            value={selectedId}
            onChange={(event) => onSelect(event.target.value)}
            aria-label="Файл обзора"
          >
            {files.map((item, index) => (
              <option key={item.id} value={item.id}>
                {index === 0 ? "Последний файл (обзор или стенограмма)" : item.name}
              </option>
            ))}
          </select>
          <ChevronDown className="pointer-events-none absolute top-1/2 right-0 h-4 w-4 -translate-y-1/2 text-muted" />
        </div>
      </div>

      <div className="mt-4 flex flex-col gap-2 px-1 sm:flex-row sm:items-baseline sm:justify-between">
        <p className="text-base font-semibold">{file.name}</p>
        <p className="text-sm text-muted">
          {dotted(file.since)} – {dotted(file.until)} мск{" "}
          <button
            type="button"
            className="font-semibold text-accent"
            onClick={() => downloadMarkdown(file.markdown, `${file.name}.md`)}
          >
            скачать
          </button>
        </p>
      </div>
      <p className="px-1 pt-1 text-xs text-muted">
        Учебный корпус. Цитаты из фикстур и не являются живыми новостями.
      </p>

      <div className="mt-3 max-h-[70vh] overflow-y-auto rounded-2xl border border-line bg-sheet">
        <MarkdownDoc source={file.markdown} />
      </div>
    </section>
  );
}

function MarkdownDoc({ source }: { source: string }) {
  const nodes = useMemo(() => renderMarkdown(source), [source]);
  return <article className="px-4 py-6 sm:px-8">{nodes}</article>;
}

function renderMarkdown(source: string): ReactNode[] {
  const lines = source.replace(/\r\n/g, "\n").split("\n");
  const nodes: ReactNode[] = [];
  let index = 0;
  let key = 0;

  while (index < lines.length) {
    const line = lines[index];
    if (!line.trim() || /^<a id=/.test(line.trim())) {
      index += 1;
      continue;
    }
    if (line.trim() === "<details><summary>Оглавление</summary>" || line.startsWith("<details>")) {
      const summary = line.includes("<summary>")
        ? line.replace(/.*<summary>/, "").replace(/<\/summary>.*/, "")
        : "Подробнее";
      const body: string[] = [];
      index += 1;
      while (index < lines.length && lines[index].trim() !== "</details>") {
        body.push(lines[index]);
        index += 1;
      }
      index += 1;
      nodes.push(
        <details key={key} className="my-3 text-sm">
          <summary className="cursor-pointer font-semibold">{summary || "Подробнее"}</summary>
          <div className="mt-2 border-l border-line pl-3 text-muted">
            {body.filter((row) => row.trim()).map((row, rowIndex) => (
              <p key={`${key}-${rowIndex}`} className="my-1">
                <Inline text={row} />
              </p>
            ))}
          </div>
        </details>,
      );
      key += 1;
      continue;
    }
    if (line.startsWith("# ")) {
      nodes.push(
        <h2 key={key} className="mt-2 mb-4 text-center text-xl font-semibold">
          {line.slice(2)}
        </h2>,
      );
      key += 1;
      index += 1;
      continue;
    }
    if (line.startsWith("## ")) {
      nodes.push(
        <h3 key={key} className="mt-6 mb-3 text-lg font-semibold">
          {line.slice(3)}
        </h3>,
      );
      key += 1;
      index += 1;
      continue;
    }
    if (line.startsWith("### ")) {
      nodes.push(
        <h4 key={key} className="mt-5 mb-2 text-base font-semibold">
          {line.slice(4)}
        </h4>,
      );
      key += 1;
      index += 1;
      continue;
    }
    if (line.startsWith("> ")) {
      nodes.push(
        <blockquote key={key} className="my-3 border-l-4 border-accent pl-3 text-sm font-semibold">
          {line.slice(2)}
        </blockquote>,
      );
      key += 1;
      index += 1;
      continue;
    }
    if (line.startsWith("- ") || /^\d+\.\s/.test(line)) {
      const items: string[] = [];
      const ordered = /^\d+\.\s/.test(line);
      while (index < lines.length && (lines[index].startsWith("- ") || /^\d+\.\s/.test(lines[index]))) {
        items.push(lines[index].replace(/^- /, "").replace(/^\d+\.\s/, ""));
        index += 1;
      }
      const List = ordered ? "ol" : "ul";
      nodes.push(
        <List key={key} className={`my-2 space-y-1 pl-5 text-sm ${ordered ? "list-decimal" : "list-disc"}`}>
          {items.map((item, itemIndex) => (
            <li key={`${key}-${itemIndex}`}>
              <Inline text={item} />
            </li>
          ))}
        </List>,
      );
      key += 1;
      continue;
    }
    const paragraph: string[] = [line];
    index += 1;
    while (
      index < lines.length &&
      lines[index].trim() &&
      !lines[index].startsWith("#") &&
      !lines[index].startsWith(">") &&
      !lines[index].startsWith("- ") &&
      !/^\d+\.\s/.test(lines[index]) &&
      !lines[index].startsWith("<")
    ) {
      paragraph.push(lines[index]);
      index += 1;
    }
    nodes.push(
      <p key={key} className="my-2 text-sm">
        <Inline text={paragraph.join("\n")} />
      </p>,
    );
    key += 1;
  }
  return nodes;
}

function Inline({ text }: { text: string }) {
  const pieces: ReactNode[] = [];
  const pattern = /\*\*([^*]+)\*\*|\[([^\]]+)\]\((https?:\/\/[^)\s]+)\)|(https?:\/\/\S+)/g;
  let last = 0;
  let match: RegExpExecArray | null;
  let piece = 0;
  while ((match = pattern.exec(text))) {
    if (match.index > last) pieces.push(text.slice(last, match.index));
    if (match[1]) {
      pieces.push(
        <strong key={piece} className="font-semibold">
          {match[1]}
        </strong>,
      );
    } else {
      const href = match[3] || match[4];
      const label = match[2] || match[4];
      pieces.push(
        <a key={piece} href={href} className="break-all text-accent underline" target="_blank" rel="noreferrer">
          {label}
        </a>,
      );
    }
    last = match.index + match[0].length;
    piece += 1;
  }
  if (last < text.length) pieces.push(text.slice(last));
  return <>{pieces}</>;
}
