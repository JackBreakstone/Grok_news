import { createServerFn } from "@tanstack/react-start";

const RUNS = "/workspace/news_agent/data/runs";

type RunStatus = {
  id: string;
  status: "running" | "done" | "error";
  pid?: number;
  done: number;
  total: number;
  source: string;
  items: number;
  message: string;
  empty: boolean;
  statements: number;
  dropped: number;
  checked: number;
  failed: number;
  markdown: string;
  error: string;
  since?: string;
  until?: string;
};

function period(input: unknown): { since: string; until: string } {
  if (!input || typeof input !== "object") {
    throw new Error("Нужен период");
  }
  const since = (input as { since?: string }).since || "";
  const until = (input as { until?: string }).until || "";
  if (!/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}/.test(since) || !/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}/.test(until)) {
    throw new Error("Период должен быть в московском времени");
  }
  if (since >= until) {
    throw new Error("Начало периода должно быть раньше конца");
  }
  return { since, until };
}

function periodFromMarkdown(markdown: string): { since: string; until: string } | null {
  const match = markdown.match(
    /# Обзор \[(\d{2}):(\d{2}); (\d{2})\.(\d{2})\.(\d{4}) - (\d{2}):(\d{2}); (\d{2})\.(\d{2})\.(\d{4})\]/,
  );
  if (!match) return null;
  const [, sh, sm, sd, smo, sy, uh, um, ud, umo, uy] = match;
  return { since: `${sy}-${smo}-${sd}T${sh}:${sm}`, until: `${uy}-${umo}-${ud}T${uh}:${um}` };
}

function isRunId(id: string): boolean {
  return /^[a-f0-9]{16}$/.test(id);
}

async function loadStatus(id: string): Promise<RunStatus> {
  const { existsSync, readFileSync } = await import("node:fs");
  const path = await import("node:path");
  const raw = JSON.parse(readFileSync(path.join(RUNS, `${id}.json`), "utf8")) as RunStatus;
  raw.id = id;
  if (raw.pid) {
    try {
      const parts = readFileSync(`/proc/${raw.pid}/cmdline`, "utf8").split("\0");
      const sinceAt = parts.indexOf("--since");
      const untilAt = parts.indexOf("--until");
      if (!raw.since && sinceAt >= 0) raw.since = (parts[sinceAt + 1] || "").slice(0, 16);
      if (!raw.until && untilAt >= 0) raw.until = (parts[untilAt + 1] || "").slice(0, 16);
    } catch {
      // The process has already exited. The status file is enough.
    }
  }
  if (raw.status === "running" && raw.pid && !existsSync(`/proc/${raw.pid}`)) {
    raw.status = "error";
    raw.error = raw.error || "Прогон оборвался до записи файла.";
  }
  if ((!raw.since || !raw.until) && raw.markdown) {
    const parsed = periodFromMarkdown(raw.markdown);
    if (parsed) {
      raw.since = raw.since || parsed.since;
      raw.until = raw.until || parsed.until;
    }
  }
  return raw;
}

function childEnv(): NodeJS.ProcessEnv {
  const env: NodeJS.ProcessEnv = {};
  for (const [key, value] of Object.entries(process.env)) {
    if (typeof value === "string") env[key] = value;
  }
  env.PYTHONPATH = "/workspace/news_agent/src";
  env.PYTHONUNBUFFERED = "1";
  env.NEWS_AGENT_LLM_API_KEY = process.env.NEWS_AGENT_LLM_API_KEY || process.env.XAI_API_KEY || "";
  env.NEWS_AGENT_LLM_BASE_URL = process.env.NEWS_AGENT_LLM_BASE_URL || "https://api.x.ai/v1";
  return env;
}

export const startAgentRun = createServerFn({ method: "POST" })
  .inputValidator(period)
  .handler(async ({ data }): Promise<{ id: string }> => {
    const { randomBytes } = await import("node:crypto");
    const { existsSync, mkdirSync, readFileSync, writeFileSync, openSync } = await import("node:fs");
    const path = await import("node:path");
    const { spawn } = await import("node:child_process");
    mkdirSync(RUNS, { recursive: true });
    const currentPath = path.join(RUNS, "current");
    if (existsSync(currentPath)) {
      const existing = readFileSync(currentPath, "utf8").trim();
      const existingFile = path.join(RUNS, `${existing}.json`);
      if (isRunId(existing) && existsSync(existingFile)) {
        const current = JSON.parse(readFileSync(existingFile, "utf8")) as RunStatus;
        const alive = current.status === "running" && current.pid && existsSync(`/proc/${current.pid}`);
        if (alive) return { id: existing };
      }
    }
    const id = randomBytes(8).toString("hex");
    const file = path.join(RUNS, `${id}.json`);
    const initial: RunStatus = {
      id,
      status: "running",
      done: 0,
      total: 0,
      source: "",
      items: 0,
      message: "Запуск просмотра источников",
      empty: false,
      statements: 0,
      dropped: 0,
      checked: 0,
      failed: 0,
      markdown: "",
      error: "",
      since: data.since.slice(0, 16),
      until: data.until.slice(0, 16),
    };
    writeFileSync(file, JSON.stringify(initial));
    writeFileSync(currentPath, id);
    const log = openSync(path.join(RUNS, `${id}.log`), "a");
    const child = spawn(
      "python3",
      [
        "-m",
        "news_agent.job",
        "--since",
        data.since,
        "--until",
        data.until,
        "--status",
        file,
        "--database",
        "/workspace/news_agent/data/live.sqlite",
      ],
      {
        cwd: "/workspace/news_agent",
        env: childEnv(),
        detached: true,
        stdio: ["ignore", log, log],
      },
    );
    child.unref();
    return { id };
  });

export type StoredReview = {
  id: string;
  since: string;
  until: string;
  markdown: string;
  name: string;
};

const REVIEWS = "/workspace/news_agent/reviews";

function reviewDirectories(path: typeof import("node:path")): string[] {
  const dirs = [REVIEWS, path.join(process.cwd(), "news_agent/reviews")];
  return dirs.filter((dir, index) => dirs.indexOf(dir) === index);
}

function reviewRecord(
  id: string,
  markdown: string,
  mtime: number,
): StoredReview & { mtime: number } {
  const parsed = periodFromMarkdown(markdown);
  const until = parsed?.until || "";
  return {
    id,
    since: parsed?.since || "",
    until,
    markdown,
    name: storedName(id, markdown, until),
    mtime,
  };
}

export const listReviews = createServerFn({ method: "POST" })
  .inputValidator((input: unknown) => input)
  .handler(async (): Promise<StoredReview[]> => {
    const { existsSync, mkdirSync, readdirSync, readFileSync, statSync, writeFileSync } = await import("node:fs");
    const path = await import("node:path");
    const { spawnSync } = await import("node:child_process");
    const byId = new Map<string, StoredReview & { mtime: number }>();
    let wrote = false;
    try {
      if (existsSync(RUNS)) {
        mkdirSync(REVIEWS, { recursive: true });
        for (const name of readdirSync(RUNS)) {
          if (!name.endsWith(".json")) continue;
          const id = name.slice(0, -5);
          const target = path.join(REVIEWS, `${id}.md`);
          if (existsSync(target)) continue;
          try {
            const raw = JSON.parse(readFileSync(path.join(RUNS, name), "utf8")) as { status?: string; markdown?: string };
            if (raw.status !== "done" || !raw.markdown?.startsWith("# Обзор")) continue;
            writeFileSync(target, raw.markdown);
            wrote = true;
          } catch {
            // A broken status file does not hide the reviews already saved.
          }
        }
      }
    } catch {
      // The published host has no sandbox disk. Bundled copies still load below.
    }
    if (wrote) {
      const git = (args: string[]) => spawnSync("git", ["-C", "/workspace", ...args], { encoding: "utf8" });
      git(["add", "--", "news_agent/reviews"]);
      const staged = git(["diff", "--cached", "--quiet", "--", "news_agent/reviews"]);
      if (staged.status !== 0) {
        git(["commit", "-m", "Сохранить проведенные обзоры."]);
        git(["push", "origin", "main"]);
      }
    }
    for (const dir of reviewDirectories(path)) {
      if (!existsSync(dir)) continue;
      for (const name of readdirSync(dir)) {
        if (!name.endsWith(".md")) continue;
        const id = name.slice(0, -3);
        if (byId.has(id)) continue;
        const full = path.join(dir, name);
        byId.set(id, reviewRecord(id, readFileSync(full, "utf8"), statSync(full).mtimeMs));
      }
    }
    try {
      const { bundledReviews } = await import("./bundled-reviews.server");
      for (const [file, markdown] of Object.entries(bundledReviews)) {
        const id = (file.split("/").pop() || "").replace(/\.md$/, "");
        if (!id || byId.has(id) || typeof markdown !== "string") continue;
        byId.set(id, reviewRecord(id, markdown, 0));
      }
    } catch {
      // A dev server without the baked copies still has the disk folder.
    }
    const items = [...byId.values()];
    items.sort((left, right) => {
      if (left.until !== right.until) {
        if (!left.until) return 1;
        if (!right.until) return -1;
        return left.until < right.until ? 1 : -1;
      }
      return right.mtime - left.mtime;
    });
    return items.map(({ mtime: _mtime, ...item }) => item);
  });

export const readAgentRun = createServerFn({ method: "POST" })
  .inputValidator((input: unknown) => {
    const id = (input as { id?: string } | null)?.id || "";
    if (!isRunId(id)) throw new Error("Неизвестный прогон");
    return { id };
  })
  .handler(async ({ data }): Promise<RunStatus> => loadStatus(data.id));

export const readCurrentAgentRun = createServerFn({ method: "POST" })
  .inputValidator((input: unknown) => input)
  .handler(async (): Promise<RunStatus | null> => {
    const { existsSync, readFileSync } = await import("node:fs");
    const path = await import("node:path");
    const currentPath = path.join(RUNS, "current");
    if (!existsSync(currentPath)) return null;
    const id = readFileSync(currentPath, "utf8").trim();
    if (!isRunId(id) || !existsSync(path.join(RUNS, `${id}.json`))) return null;
    return loadStatus(id);
  });

const TRANSCRIPTS = "/workspace/news_agent/data/transcripts";

export type TranscriptStatus = {
  id: string;
  status: "running" | "done" | "error";
  message: string;
  markdown: string;
  name: string;
  file_id: string;
  error: string;
};

function storedName(id: string, markdown: string, until: string) {
  if (markdown.startsWith("**Стенограмма") || id.startsWith("stenogramma_")) {
    return `стенограмма_${id.replace(/^stenogramma_/, "")}`;
  }
  if (until) {
    const [date, time] = until.slice(0, 16).split("T");
    if (date && time) {
      const [year, month, day] = date.split("-");
      return `обзор_${time.replace(":", ".")}_${day}.${month}.${year}`;
    }
  }
  return id;
}

function youtubeUrl(input: unknown) {
  const url = ((input as { url?: string } | null)?.url || "").trim();
  if (!/(?:youtu\.be\/|youtube\.com\/|youtube-nocookie\.com\/)/.test(url) && !/^[A-Za-z0-9_-]{11}$/.test(url)) {
    throw new Error("Нужна ссылка на видео YouTube");
  }
  return { url };
}

export const startTranscript = createServerFn({ method: "POST" })
  .inputValidator(youtubeUrl)
  .handler(async ({ data }): Promise<{ id: string }> => {
    const { randomBytes } = await import("node:crypto");
    const { existsSync, mkdirSync, readFileSync, writeFileSync, openSync } = await import("node:fs");
    const path = await import("node:path");
    const { spawn } = await import("node:child_process");
    mkdirSync(TRANSCRIPTS, { recursive: true });
    const currentPath = path.join(TRANSCRIPTS, "current");
    if (existsSync(currentPath)) {
      const existing = readFileSync(currentPath, "utf8").trim();
      const existingFile = path.join(TRANSCRIPTS, `${existing}.json`);
      if (isRunId(existing) && existsSync(existingFile)) {
        const current = JSON.parse(readFileSync(existingFile, "utf8")) as TranscriptStatus & { pid?: number };
        const alive = current.status === "running" && current.pid && existsSync(`/proc/${current.pid}`);
        if (alive) return { id: existing };
      }
    }
    const id = randomBytes(8).toString("hex");
    const file = path.join(TRANSCRIPTS, `${id}.json`);
    const initial: TranscriptStatus = {
      id,
      status: "running",
      message: "Беру субтитры YouTube",
      markdown: "",
      name: "",
      file_id: "",
      error: "",
    };
    writeFileSync(file, JSON.stringify(initial));
    writeFileSync(currentPath, id);
    const log = openSync(path.join(TRANSCRIPTS, `${id}.log`), "a");
    const child = spawn("python3", ["-m", "news_agent.stenogramma_job", "--url", data.url, "--status", file], {
      cwd: "/workspace/news_agent",
      env: childEnv(),
      detached: true,
      stdio: ["ignore", log, log],
    });
    child.unref();
    return { id };
  });

export const readTranscript = createServerFn({ method: "POST" })
  .inputValidator((input: unknown) => {
    const id = (input as { id?: string } | null)?.id || "";
    if (!isRunId(id)) throw new Error("Неизвестная стенограмма");
    return { id };
  })
  .handler(async ({ data }): Promise<TranscriptStatus> => {
    const { existsSync, readFileSync } = await import("node:fs");
    const path = await import("node:path");
    const file = path.join(TRANSCRIPTS, `${data.id}.json`);
    if (!existsSync(file)) throw new Error("Стенограмма не найдена");
    const raw = JSON.parse(readFileSync(file, "utf8")) as TranscriptStatus & { pid?: number };
    if (raw.status === "running" && raw.pid && !existsSync(`/proc/${raw.pid}`)) {
      raw.status = "error";
      raw.error = raw.error || "Стенограмма оборвалась до записи файла.";
      raw.message = raw.error;
    }
    return raw;
  });
