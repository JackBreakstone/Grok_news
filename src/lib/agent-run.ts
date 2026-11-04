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

function isRunId(id: string): boolean {
  return /^[a-f0-9]{16}$/.test(id);
}

function childEnv(): NodeJS.ProcessEnv {
  const env: NodeJS.ProcessEnv = {};
  for (const [key, value] of Object.entries(process.env)) {
    if (typeof value === "string") env[key] = value;
  }
  env.PYTHONPATH = "/workspace/news_agent/src";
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

export const readAgentRun = createServerFn({ method: "POST" })
  .inputValidator((input: unknown) => {
    const id = (input as { id?: string } | null)?.id || "";
    if (!isRunId(id)) throw new Error("Неизвестный прогон");
    return { id };
  })
  .handler(async ({ data }): Promise<RunStatus> => {
    const { existsSync, readFileSync } = await import("node:fs");
    const path = await import("node:path");
    const file = path.join(RUNS, `${data.id}.json`);
    const raw = JSON.parse(readFileSync(file, "utf8")) as RunStatus;
    raw.id = data.id;
    if (raw.status === "running" && raw.pid && !existsSync(`/proc/${raw.pid}`)) {
      raw.status = "error";
      raw.error = raw.error || "Прогон оборвался до записи файла.";
    }
    return raw;
  });
