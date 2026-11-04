import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { ChevronDown } from "lucide-react";
import reviewJson from "@/data/review.json";
import { listReviews, readAgentRun, readCurrentAgentRun, readTranscript, startAgentRun, startTranscript, type StoredReview } from "@/lib/agent-run";
import { matchingReviews, wordPattern } from "@/lib/archive-search";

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
  sample?: boolean;
  transcript?: boolean;
  marks?: string[];
};

type Preset = "1" | "3" | "8" | "prev" | null;

const review = reviewJson as ReviewFile;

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

function periodFromMarkdown(markdown: string) {
  const match = markdown.match(
    /# Обзор \[(\d{2}):(\d{2}); (\d{2})\.(\d{2})\.(\d{4}) - (\d{2}):(\d{2}); (\d{2})\.(\d{2})\.(\d{4})\]/,
  );
  if (!match) return null;
  const since = textToWall(`${match[3]}.${match[4]}.${match[5]} ${match[1]}:${match[2]}`);
  const until = textToWall(`${match[8]}.${match[9]}.${match[10]} ${match[6]}:${match[7]}`);
  if (!since || !until) return null;
  return { since, until };
}

function textToWall(text: string) {
  const compact = text.replace(/\s+/g, " ").trim();
  const local = compact.match(/^(\d{1,2})[./-](\d{1,2})[./-](\d{4})[,\s]+(\d{1,2}):(\d{2})$/);
  const iso = compact.match(/^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})$/);
  if (local) return validWall(local[3], local[2], local[1], local[4], local[5]);
  if (iso) return validWall(iso[1], iso[2], iso[3], iso[4], iso[5]);
  return null;
}

function validWall(year: string, month: string, day: string, hour: string, minute: string) {
  const y = Number(year);
  const m = Number(month);
  const d = Number(day);
  const h = Number(hour);
  const min = Number(minute);
  if (m < 1 || m > 12 || d < 1 || d > 31 || h > 23 || min > 59) return null;
  const probe = new Date(Date.UTC(y, m - 1, d));
  if (probe.getUTCFullYear() !== y || probe.getUTCMonth() !== m - 1 || probe.getUTCDate() !== d) return null;
  return `${y}-${pad(m)}-${pad(d)}T${pad(h)}:${pad(min)}`;
}

function dotted(wall: string) {
  const [date, time] = wall.split("T");
  const [year, month, day] = date.split("-");
  return `${day}.${month}.${year} ${time}`;
}

function wallToText(wall: string) {
  return dotted(wall);
}

function knownBounds(status: { since?: string; until?: string; markdown?: string }) {
  const parsed = periodFromMarkdown(status.markdown || "");
  return {
    since: (status.since || parsed?.since || "").slice(0, 16),
    until: (status.until || parsed?.until || "").slice(0, 16),
  };
}

function fileName(until: string) {
  const [date, time] = until.split("T");
  const [year, month, day] = date.split("-");
  return `обзор_${time.replace(":", ".")}_${day}.${month}.${year}`;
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

function toGenerated(row: StoredReview): Generated {
  const until = (row.until || "").slice(0, 16);
  const since = (row.since || "").slice(0, 16);
  const transcript = row.markdown.startsWith("**Стенограмма") || row.id.startsWith("stenogramma_");
  return {
    id: row.id,
    name: row.name || (until ? fileName(until) : row.id),
    since,
    until,
    markdown: row.markdown,
    empty: !row.markdown.trim(),
    transcript,
  };
}

function mergeReviews(current: Generated[], archived: Generated[]) {
  const known = new Set(archived.map((item) => item.id));
  const fresh = current.filter((item) => !item.sample && !known.has(item.id));
  const sample = current.filter((item) => item.sample);
  return [...archived, ...fresh, ...(sample.length ? sample : [seeded])];
}

const seeded: Generated = {
  id: "fixture",
  name: fileName(FIXTURE_UNTIL),
  since: FIXTURE_SINCE,
  until: FIXTURE_UNTIL,
  markdown: review.markdown,
  empty: false,
  sample: true,
};

export function Desk() {
  const [since, setSince] = useState(FIXTURE_SINCE);
  const [until, setUntil] = useState(FIXTURE_UNTIL);
  const [preset, setPreset] = useState<Preset>(null);
  const [previousEnd, setPreviousEnd] = useState(FIXTURE_UNTIL);
  const [running, setRunning] = useState(false);
  const [files, setFiles] = useState<Generated[]>([seeded]);
  const [selectedId, setSelectedId] = useState(seeded.id);
  const [statusLine, setStatusLine] = useState("Ожидание");
  const [failed, setFailed] = useState(false);
  const [videoUrl, setVideoUrl] = useState("");
  const [transcriptRunning, setTranscriptRunning] = useState(false);
  const [transcriptLine, setTranscriptLine] = useState("");
  const [archiveQuery, setArchiveQuery] = useState("");
  const [archiveLine, setArchiveLine] = useState("");
  const [archiveHits, setArchiveHits] = useState<Generated[]>([]);
  const [archivePick, setArchivePick] = useState("");
  const [archiveMarks, setArchiveMarks] = useState<string[]>([]);
  const transcriptPoll = useRef<number | null>(null);
  const pollRef = useRef<number | null>(null);
  const sinceRef = useRef(since);
  const untilRef = useRef(until);
  sinceRef.current = since;
  untilRef.current = until;

  function stopPolling() {
    if (pollRef.current) window.clearInterval(pollRef.current);
    pollRef.current = null;
  }

  function showFinished(id: string, status: Awaited<ReturnType<typeof readAgentRun>>) {
    stopPolling();
    setRunning(false);
    if (status.status === "error") {
      setFailed(true);
      setStatusLine(status.error || status.message || "Прогон остановился с ошибкой");
      return;
    }
    const known = knownBounds(status);
    const runSince = known.since || sinceRef.current;
    const runUntil = known.until || untilRef.current;
    const next: Generated = {
      id,
      name: fileName(runUntil),
      since: runSince,
      until: runUntil,
      markdown: status.markdown || "",
      empty: status.empty,
    };
    setFiles((current) => [next, ...current.filter((file) => file.id !== next.id)]);
    setSelectedId(next.id);
    if (known.until) setPreviousEnd(known.until);
    setPreset("prev");
    setStatusLine("Готово");
    document.getElementById("file-view")?.scrollIntoView({
      behavior: window.matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth",
      block: "start",
    });
  }

  function watch(id: string) {
    stopPolling();
    let misses = 0;
    const tick = () => {
      void readAgentRun({ data: { id } })
        .then((status) => {
          misses = 0;
          if (status.status === "running") {
            setRunning(true);
            setFailed(false);
            setStatusLine(status.total ? `Идёт отбор · ${status.done} из ${status.total}` : "Идёт отбор");
            return;
          }
          showFinished(id, status);
        })
        .catch(() => {
          misses += 1;
          if (misses >= 4) {
            stopPolling();
            setRunning(false);
            setFailed(true);
            setStatusLine("Не удалось прочитать статус прогона");
          }
        });
    };
    tick();
    pollRef.current = window.setInterval(tick, 2000);
  }

  useEffect(() => {
    let alive = true;
    const end = nowWall();
    setUntil(end);
    setSince(addHours(end, -24));
    void listReviews({ data: {} }).then((rows) => {
      if (!alive) return;
      const archived = rows.map(toGenerated);
      setFiles((current) => mergeReviews(current, archived));
      if (archived[0]) {
        setSelectedId((currentId) => (currentId === seeded.id ? archived[0].id : currentId));
      }
      const latestUntil = archived.reduce((best, item) => (item.until > best ? item.until : best), "");
      if (latestUntil) setPreviousEnd((current) => (latestUntil > current ? latestUntil : current));
    });
    void readCurrentAgentRun({ data: {} }).then((status) => {
      if (!alive || !status) return;
      const known = knownBounds(status);
      if (known.since) setSince(known.since);
      if (known.until) {
        setPreviousEnd((current) => (known.until! > current ? known.until! : current));
        setUntil(known.until);
      }
      if (status.status === "running") {
        setRunning(true);
        setFailed(false);
        setStatusLine(status.message || "Идёт отбор");
        watch(status.id);
        return;
      }
      if (status.status === "done" && status.markdown) showFinished(status.id, status);
    });
    return () => {
      alive = false;
      stopPolling();
      if (transcriptPoll.current !== null) {
        window.clearInterval(transcriptPoll.current);
        transcriptPoll.current = null;
      }
    };
    // Resume once. Later clicks use launch().
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const selected = files.find((file) => file.id === selectedId) ?? files[0];
  const invalid = wallToMs(since) >= wallToMs(until);

  function choosePreset(next: Exclude<Preset, null>) {
    if (next === "prev") {
      setSince(previousEnd);
      setUntil(nowWall());
      setPreset(next);
      return;
    }
    const end = until;
    if (next === "1") setSince(addHours(end, -1));
    if (next === "3") setSince(addHours(end, -3));
    if (next === "8") setSince(addHours(end, -8));
    setPreset(next);
  }

  function stopTranscript() {
    if (transcriptPoll.current !== null) {
      window.clearInterval(transcriptPoll.current);
      transcriptPoll.current = null;
    }
  }

  function watchTranscript(id: string) {
    stopTranscript();
    const tick = () => {
      void readTranscript({ data: { id } })
        .then((status) => {
          setTranscriptLine(status.message || "");
          if (status.status === "running") return;
          stopTranscript();
          setTranscriptRunning(false);
          if (status.status === "done" && status.markdown) {
            const file: Generated = {
              id: status.file_id || id,
              name: status.name || `стенограмма_${id}`,
              since: "",
              until: "",
              markdown: status.markdown,
              empty: false,
              transcript: true,
            };
            setFiles((current) => [file, ...current.filter((item) => item.id !== file.id)]);
            setSelectedId(file.id);
            setTranscriptLine("Стенограмма готова");
            return;
          }
          setTranscriptLine(status.error || status.message || "стенограмма отсутствует");
        })
        .catch((error: unknown) => {
          stopTranscript();
          setTranscriptRunning(false);
          setTranscriptLine(error instanceof Error ? error.message : "Не удалось прочитать стенограмму");
        });
    };
    tick();
    transcriptPoll.current = window.setInterval(tick, 2000);
  }

  function makeTranscript() {
    const url = videoUrl.trim();
    if (transcriptRunning) return;
    if (!/(?:youtu\.be\/|youtube\.com\/)/.test(url) && !/^[A-Za-z0-9_-]{11}$/.test(url)) {
      setTranscriptLine("Нужна ссылка на видео YouTube");
      return;
    }
    setTranscriptRunning(true);
    setTranscriptLine("Беру субтитры YouTube");
    void startTranscript({ data: { url } })
      .then((started) => watchTranscript(started.id))
      .catch((error: unknown) => {
        setTranscriptRunning(false);
        setTranscriptLine(error instanceof Error ? error.message : "Не удалось начать стенограмму");
      });
  }

  function openArchive(id: string) {
    setArchivePick(id);
    setSelectedId(id);
    document.getElementById("file-view")?.scrollIntoView({
      behavior: window.matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth",
      block: "start",
    });
  }

  function searchStored() {
    const query = archiveQuery.trim();
    if (!query) {
      setArchiveLine("Введите слова для поиска");
      setArchiveHits([]);
      setArchivePick("");
      setArchiveMarks([]);
      return;
    }
    const found = matchingReviews(files, query);
    const hits = files.filter((file) => found.files.some((item) => item.id === file.id));
    setArchiveMarks(found.words);
    setArchiveHits(hits);
    setArchiveLine(hits.length ? `Найдено обзоров: ${hits.length}` : "Ничего не найдено");
    if (hits[0]) openArchive(hits[0].id);
    else setArchivePick("");
  }

  function launch() {
    if (running || invalid) return;
    setRunning(true);
    setFailed(false);
    setStatusLine("Запускаю просмотр реестра…");
    void startAgentRun({ data: { since, until } })
      .then((started) => watch(started.id))
      .catch((error: unknown) => {
        setRunning(false);
        setFailed(true);
        setStatusLine(error instanceof Error ? error.message : "Не удалось запустить агента");
      });
  }

  return (
    <div className="min-h-screen bg-night text-ink">
      <main className="mx-auto flex w-full max-w-6xl flex-col gap-6 px-4 py-8 sm:py-12">
        <div className="grid items-start gap-6 lg:grid-cols-2">
        <section className="panel-shadow w-full rounded-card bg-card px-4 py-6 sm:px-6">
          <div className="mb-5 text-center">
            <h1 className="flex items-center justify-center gap-2 text-2xl font-semibold tracking-tight">
              <span className="status-led" />
              Новостной агент
            </h1>
            <p className="mt-2 text-center text-sm leading-snug text-muted">
              Заявления европейских официальных лиц
              <br />
              о ситуации вокруг Украины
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

          <button
            type="button"
            className="launch-btn mt-3 min-h-12 w-full rounded-2xl text-base font-semibold"
            onClick={launch}
            disabled={running || invalid}
          >
            {running ? "Идёт отбор…" : "Запустить агента"}
          </button>

          <div className="mt-3 rounded-2xl border border-line bg-sheet px-3 py-3 text-sm">
            <span className={failed ? "text-ink" : running ? "text-muted" : "text-ok"}>{statusLine}</span>
          </div>
        </section>

        <div className="flex flex-col gap-6">
        <section className="panel-shadow rounded-card bg-sand px-4 py-5 sm:px-5">
          <p className="mb-3 text-xs font-semibold tracking-wide text-muted">ССЫЛКА НА ВИДЕО</p>
          <input
            type="url"
            inputMode="url"
            autoComplete="off"
            spellCheck={false}
            placeholder="https://www.youtube.com/watch?v=..."
            aria-label="Ссылка на видео YouTube"
            className="min-h-12 w-full rounded-2xl border border-line bg-sheet px-3 text-sm outline-none"
            value={videoUrl}
            onChange={(event) => setVideoUrl(event.target.value)}
          />
          <button
            type="button"
            className="launch-btn mt-3 min-h-12 w-full rounded-2xl text-base font-semibold"
            onClick={makeTranscript}
            disabled={transcriptRunning}
          >
            {transcriptRunning ? "Готовлю стенограмму…" : "Стенограмма из видео с субтитрами"}
          </button>
          {transcriptLine ? <p className="mt-3 text-sm text-ink">{transcriptLine}</p> : null}
        </section>

        <section className="panel-shadow rounded-card bg-mint px-4 py-5 sm:px-5">
          <h2 className="mb-4 flex items-center justify-center gap-2 text-xl font-semibold">
            <span className="status-led" />
            Архивариус
          </h2>
          <input
            type="text"
            autoComplete="off"
            spellCheck={false}
            placeholder="Слова: санкции Венгрия"
            aria-label="Слова для поиска в архиве"
            className="min-h-12 w-full rounded-2xl border border-line bg-sheet px-3 text-sm outline-none"
            value={archiveQuery}
            onChange={(event) => setArchiveQuery(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === "Enter") searchStored();
            }}
          />
          <button
            type="button"
            className="launch-btn mt-3 min-h-12 w-full rounded-2xl text-base font-semibold"
            onClick={searchStored}
          >
            Найти в архиве
          </button>
          {archiveLine ? <p className="mt-3 text-sm text-ink">{archiveLine}</p> : null}
          {archiveHits.length ? (
            <div className="mt-3 flex items-center gap-3 rounded-2xl border border-line bg-sheet px-3 py-2">
              <span className="shrink-0 text-xs font-semibold tracking-wide text-muted">ФАЙЛ</span>
              <div className="relative min-w-0 flex-1">
                <select
                  className="w-full appearance-none bg-transparent py-2 pr-8 text-sm outline-none"
                  value={archivePick}
                  aria-label="Найденные обзоры"
                  onChange={(event) => openArchive(event.target.value)}
                >
                  {archiveHits.map((item) => (
                    <option key={item.id} value={item.id}>
                      {item.name}
                    </option>
                  ))}
                </select>
                <ChevronDown className="pointer-events-none absolute top-1/2 right-0 h-4 w-4 -translate-y-1/2 text-muted" />
              </div>
            </div>
          ) : null}
        </section>
        </div>
        </div>

        <FileWindow
          files={files}
          selectedId={selectedId}
          onSelect={setSelectedId}
          file={selected}
          marks={archiveHits.some((item) => item.id === selected.id) ? archiveMarks : []}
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
  const [text, setText] = useState(wallToText(value));
  const [focused, setFocused] = useState(false);

  useEffect(() => {
    if (!focused) setText(wallToText(value));
  }, [value, focused]);

  return (
    <label className="block" style={{ containerType: "inline-size" }}>
      <span className="mb-1 block text-center text-xs font-semibold tracking-wide text-muted">{label}</span>
      <input
        type="text"
        inputMode="numeric"
        autoComplete="off"
        spellCheck={false}
        placeholder="ДД.ММ.ГГГГ ЧЧ:ММ"
        className="min-h-14 w-full rounded-2xl border border-line bg-sheet px-1 text-center font-semibold tabular-nums shadow-sm outline-none"
        style={{ fontSize: "8.6cqi", lineHeight: 1.2 }}
        value={text}
        aria-label={label === "С" ? "Начало периода, московское время" : "Конец периода, московское время"}
        onFocus={() => setFocused(true)}
        onChange={(event) => {
          const next = event.target.value;
          setText(next);
          const parsed = textToWall(next);
          if (parsed) onChange(parsed);
        }}
        onBlur={() => {
          setFocused(false);
          const parsed = textToWall(text);
          if (!parsed) {
            setText(wallToText(value));
            return;
          }
          onChange(parsed);
          setText(wallToText(parsed));
        }}
      />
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
  marks,
}: {
  files: Generated[];
  selectedId: string;
  onSelect: (id: string) => void;
  file: Generated;
  marks: string[];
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
            {files.map((item) => (
              <option key={item.id} value={item.id}>
                {item.sample
                  ? "Учебный пример"
                  : item.id === files.find((file) => !file.sample)?.id
                    ? `Последний — ${item.name}`
                    : item.name}
              </option>
            ))}
          </select>
          <ChevronDown className="pointer-events-none absolute top-1/2 right-0 h-4 w-4 -translate-y-1/2 text-muted" />
        </div>
      </div>

      <div className="mt-4 flex flex-col gap-2 px-1 sm:flex-row sm:items-baseline sm:justify-between">
        <p className="text-base font-semibold">{file.name}</p>
        <p className="text-sm text-muted">
          {file.since && file.until ? (
            <>
              {dotted(file.since)} – {dotted(file.until)} мск{" "}
            </>
          ) : null}
          {!file.sample && !file.id.startsWith("search-") ? (
            <a
              href={`https://github.com/JackBreakstone/Grok_news/blob/main/news_agent/reviews/${file.id}.md`}
              target="_blank"
              rel="noreferrer"
              className="font-semibold text-accent"
            >
              на GitHub
            </a>
          ) : null}{" "}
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
        {marks.length
          ? "Этот обзор из архива. Найденные слова выделены жёлтым во всех падежах."
          : file.transcript
          ? "Стенограмма по субтитрам YouTube. Роли стоят только там, где говорящий назван. Своих слов в тексте нет."
          : file.sample
          ? "Учебный корпус. Цитаты из фикстур и не являются живыми новостями."
          : "Живой прогон. В файл попали только высказывания, которые прошли правила отбора. Цитата есть лишь если она дословно есть в тексте источника."}
      </p>

      <div className="mt-3 max-h-[70vh] overflow-y-auto rounded-2xl border border-line bg-sheet">
        <MarkdownDoc source={file.markdown} marks={marks} />
      </div>
    </section>
  );
}

function MarkdownDoc({ source, marks }: { source: string; marks: string[] }) {
  const nodes = useMemo(() => renderMarkdown(source, marks), [source, marks]);
  return <article className="px-4 py-6 sm:px-8">{nodes}</article>;
}

function renderMarkdown(source: string, marks: string[] = []): ReactNode[] {
  const lines = source.replace(/\r\n/g, "\n").split("\n");
  const nodes: ReactNode[] = [];
  let index = 0;
  let key = 0;
  let pendingId = "";

  while (index < lines.length) {
    const line = lines[index];
    const anchor = line.trim().match(/^<a id="([^"]+)"><\/a>$/);
    if (anchor) {
      pendingId = anchor[1];
      index += 1;
      continue;
    }
    if (!line.trim()) {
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
                <Inline text={row} marks={marks} />
              </p>
            ))}
          </div>
        </details>,
      );
      key += 1;
      continue;
    }
    if (line.startsWith("# ")) {
      const id = pendingId;
      pendingId = "";
      nodes.push(
        <h2 key={key} id={id || undefined} className="mt-2 mb-4 text-center text-xl font-semibold">
          <Inline text={line.slice(2)} marks={marks} />
        </h2>,
      );
      key += 1;
      index += 1;
      continue;
    }
    if (line.startsWith("## ")) {
      const id = pendingId;
      pendingId = "";
      nodes.push(
        <h3 key={key} id={id || undefined} className="mt-6 mb-3 text-lg font-semibold">
          <Inline text={line.slice(3)} marks={marks} />
        </h3>,
      );
      key += 1;
      index += 1;
      continue;
    }
    if (line.startsWith("### ")) {
      const id = pendingId;
      pendingId = "";
      nodes.push(
        <h4 key={key} id={id || undefined} className="mt-5 mb-2 scroll-mt-4 text-base font-semibold">
          <Inline text={line.slice(4)} marks={marks} />
        </h4>,
      );
      key += 1;
      index += 1;
      continue;
    }
    if (line.startsWith("> ")) {
      nodes.push(
        <blockquote key={key} className="my-3 border-l-4 border-accent pl-3 text-sm font-semibold">
          <Inline text={line.slice(2)} marks={marks} />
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
              <Inline text={item} marks={marks} />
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
        <Inline text={paragraph.join("\n")} marks={marks} />
      </p>,
    );
    key += 1;
  }
  return nodes;
}

function paint(text: string, marks: string[]) {
  const pattern = wordPattern(marks);
  if (!pattern) return [text];
  const nodes: ReactNode[] = [];
  let last = 0;
  let match: RegExpExecArray | null;
  let piece = 0;
  while ((match = pattern.exec(text))) {
    if (match.index > last) nodes.push(text.slice(last, match.index));
    nodes.push(
      <mark key={piece} className="rounded-sm bg-[#ffe566] px-0.5 text-ink">
        {match[0]}
      </mark>,
    );
    last = match.index + match[0].length;
    piece += 1;
    if (!match[0]) pattern.lastIndex += 1;
  }
  if (last < text.length) nodes.push(text.slice(last));
  return nodes;
}

function Inline({ text, marks = [] }: { text: string; marks?: string[] }) {
  const pieces: ReactNode[] = [];
  const pattern = /\*\*([^*]+)\*\*|\[([^\]]+)\]\(([^)\s]+)\)|(https?:\/\/\S+)/g;
  let last = 0;
  let match: RegExpExecArray | null;
  let piece = 0;
  while ((match = pattern.exec(text))) {
    if (match.index > last) pieces.push(<span key={piece}>{paint(text.slice(last, match.index), marks)}</span>);
    piece += 1;
    if (match[1]) {
      pieces.push(
        <strong key={piece} className="font-semibold">
          {paint(match[1], marks)}
        </strong>,
      );
    } else {
      const href = match[3] || match[4];
      const label = match[2] || match[4];
      const external = /^https?:\/\//i.test(href);
      pieces.push(
        <a
          key={piece}
          href={href}
          className="break-all text-accent underline"
          target={external ? "_blank" : undefined}
          rel={external ? "noreferrer" : undefined}
          onClick={
            href.startsWith("#")
              ? (event) => {
                  event.preventDefault();
                  document.getElementById(href.slice(1))?.scrollIntoView({ behavior: "smooth", block: "start" });
                }
              : undefined
          }
        >
          {paint(label, marks)}
        </a>,
      );
    }
    last = match.index + match[0].length;
    piece += 1;
  }
  if (last < text.length) pieces.push(<span key={piece}>{paint(text.slice(last), marks)}</span>);
  return <>{pieces}</>;
}
