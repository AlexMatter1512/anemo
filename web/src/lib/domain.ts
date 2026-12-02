export type Project = { id: string; name: string; created_at: string };
export type Video = {
  id: string;
  project_id?: string | null;
  name: string | null;
  status: string | null;
  width: number | null;
  height: number | null;
  frame_count: number | null;
  duration: number | null;
  created_at: string | null;
  job_id?: string | null;
  error?: string | null;
  has_motion_analysis?: boolean;
  has_detection?: boolean;
};
export type Model = {
  id: string;
  name: string;
  origin?: "builtin" | "imported" | "trained";
  group: "custom" | "base" | "detection";
  format: "pt" | "onnx";
  classes: string[];
  parent_model_id?: string | null;
  dataset_ids?: string[];
  metrics?: Record<string, unknown>;
  validation?: string;
};
export type Dataset = {
  id: string;
  name: string;
  video_id: string | null;
  dataset_ids?: string[];
  created_at: string;
  frame_count: number;
};
export type Label = { id: string; name: string };
export type WorkerRole = "cpu" | "ml" | "control" | "provider";
export type WorkerInventory = Record<WorkerRole, number | null> & {
  busy?: Record<WorkerRole, boolean | null>;
};
export type Job = {
  id: string;
  kind: string;
  status: string;
  progress: number;
  message: string;
  error?: string | null;
  created_at: string;
  video_id?: string;
  model_id?: string;
  build_id?: string;
  track_id?: string;
  worker_roles?: WorkerRole[];
};
export type Run = {
  id: string;
  video_id: string;
  model_id: string;
  confidence: number;
  class_scope: "dataset" | "all";
  status: string;
  created_at: string;
};
export type FishBuild = {
  id: string;
  name: string;
  video_id: string;
  crop_review: "auto" | "review";
  species_review: "auto" | "auto_confident" | "uncertain" | "review";
  interval_scope: "full" | "top" | "all";
  status:
    | "measuring_motion"
    | "detecting"
    | "crop_review"
    | "classifying"
    | "species_review"
    | "completed"
    | "needs_footage"
    | "empty"
    | "failed"
    | "cancelled";
  revision: number;
  job_id: string | null;
  dataset_id: string | null;
  message: string;
  created_at: string;
};
export type Detail = Project & {
  videos: Video[];
  classes: Label[];
  models: Model[];
  datasets: Dataset[];
  jobs: Job[];
  runs: Run[];
  fish_builds?: FishBuild[];
};
export type Frame = { index: number; time: number; duration: number };
export type Manifest = { width: number; height: number; frames: Frame[] };
export type Box = {
  xyxy: [number, number, number, number];
  label: string;
  class_id: number;
  confidence: number;
};
export type Result = {
  index: number;
  time: number;
  total: number;
  distinct: number;
  boxes: Box[];
};
export type Mask = { size: [number, number]; counts: number[] };
export type Annotation = {
  revision: number;
  objects: { id: string; class_id: string }[];
  prompts: {
    object_id: string;
    frame: number;
    x: number;
    y: number;
    positive: boolean;
  }[];
  reviews: { start: number; end: number; class_ids: string[] }[];
  masks: Record<string, Record<string, Mask>>;
  tracked_revision: number | null;
};
export const media = (id: string) => "/api/videos/" + encodeURIComponent(id);
export const projectUrl = (id: string) => "/projects/" + encodeURIComponent(id);
export class ApiError extends Error {
  constructor(message: string, readonly status: number) {
    super(message);
  }
}

export async function apiResponse(
  path: string,
  method = "GET",
  body?: unknown,
  signal?: AbortSignal,
): Promise<Response> {
  const form = body instanceof FormData;
  const res = await fetch("/api" + path, {
    method,
    signal,
    cache: "no-store",
    headers:
      body !== undefined && !form
        ? { "Content-Type": "application/json" }
        : undefined,
    body: body === undefined ? undefined : form ? body : JSON.stringify(body),
  });
  if (!res.ok) {
    let detail: unknown;
    try {
      detail = (await res.json()).detail;
    } catch {
      /* Some media or proxy failures return plain text. */
    }
    throw new ApiError(
      typeof detail === "string"
        ? detail
        : Array.isArray(detail)
          ? detail.map((x) => x.msg || JSON.stringify(x)).join(", ")
          : "Request failed (" + res.status + ").",
      res.status,
    );
  }
  return res;
}

export async function api<T>(
  path: string,
  method = "GET",
  body?: unknown,
  signal?: AbortSignal,
): Promise<T> {
  const res = await apiResponse(path, method, body, signal);
  if (res.status === 204) return undefined as T;
  return res.json() as Promise<T>;
}
export const readable = (value: string) =>
  value.replace(/[_-]/g, " ").replace(/^./, (c) => c.toUpperCase());
export const jobLabel = (job: Job) =>
  job.kind === "fish_identify_track" && job.track_id
    ? "Identify Track " + job.track_id
    : job.kind === "video_motion"
    ? "Motion Analysis"
    : readable(job.kind);
export function clock(seconds: number | null | undefined) {
  const value = Math.max(0, Math.floor(seconds || 0));
  return Math.floor(value / 60) + ":" + String(value % 60).padStart(2, "0");
}
export function date(value: string | null | undefined) {
  if (!value || !Number.isFinite(Date.parse(value))) return "—";
  return new Date(value).toLocaleString(undefined, {
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}
export const errorText = (e: unknown) =>
  e instanceof Error ? e.message : String(e);
export const isActive = (job: Job) =>
  ["queued", "running"].includes(job.status);
export const classColor = (index: number) =>
  ["#90cbff", "#76e0f6", "#feb67b", "#e4a7ff", "#ff8fb5", "#adbbff"][
    Math.abs(index) % 6
  ];
export type View =
  "overview" | "videos" | "datasets" | "models" | "docs" | "jobs" | "video";
export type Route = {
  project: string;
  view: View;
  video: string;
  build: string;
  frame?: number;
};
