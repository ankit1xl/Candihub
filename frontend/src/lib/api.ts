/* featureos:sign-in-code@1.0.0 featureos:page-performance@1.2.0 featureos:multi-smtp@1.0.0 */
import { tracker } from "@/lib/perfTracker";

export class ApiError extends Error {
  status: number;
  /** A machine-readable reason when the server gives one (for example INVALID_LOGIN_CODE). */
  code?: string;
  /** The whole answer, for errors that carry more than a message (field errors, a failed check's details). */
  data?: unknown;
  constructor(status: number, message: string, code?: string, data?: unknown) {
    super(message);
    this.status = status;
    this.code = code;
    this.data = data;
  }
}

function errorCode(body: unknown): string | undefined {
  return body && typeof body === "object" && "code" in body && typeof (body as { code: unknown }).code === "string"
    ? (body as { code: string }).code
    : undefined;
}

let onUnauthorized: (() => void) | null = null;
export function setUnauthorizedHandler(fn: () => void) {
  onUnauthorized = fn;
}

function detailMessage(body: unknown, fallback: string): string {
  if (body && typeof body === "object" && "detail" in body) {
    const d = (body as { detail: unknown }).detail;
    if (typeof d === "string") return d;
    if (Array.isArray(d) && d.length) {
      const first = d[0] as { msg?: string; loc?: unknown[] };
      const field = Array.isArray(first.loc) ? first.loc.slice(1).join(".") : "";
      return `${field ? field + ": " : ""}${first.msg ?? fallback}`;
    }
  }
  return fallback;
}

async function request<T>(method: string, url: string, body?: unknown, isForm = false): Promise<T> {
  const headers: Record<string, string> = { "X-Requested-With": "XMLHttpRequest" };
  let payload: BodyInit | undefined;
  if (body !== undefined) {
    if (isForm) payload = body as FormData;
    else {
      headers["Content-Type"] = "application/json";
      payload = JSON.stringify(body);
    }
  }
  // Page performance: the call is timed as part of the page that started it (nothing is sent from here)
  const done = tracker.begin(method, `/api${url}`);
  let res: Response;
  try {
    res = await fetch(`/api${url}`, { method, headers, body: payload, credentials: "same-origin" });
  } catch (e) {
    done?.(0, 0, null, 0);
    throw e;
  }
  const firstByte = done ? performance.now() : 0;
  if (res.status === 401 && !url.startsWith("/auth/login") && !url.startsWith("/auth/me")) onUnauthorized?.();
  let text: string;
  try {
    text = await res.text();
  } catch (e) {
    done?.(0, firstByte, null, 0);
    throw e;
  }
  done?.(res.status, firstByte, res.headers, text.length);
  let data: unknown = null;
  if (text) {
    try {
      data = JSON.parse(text);
    } catch {
      data = text;
    }
  }
  if (!res.ok) throw new ApiError(res.status, detailMessage(data, `Request failed (${res.status})`), errorCode(data), data);
  return data as T;
}

export const api = {
  get: <T>(url: string) => request<T>("GET", url),
  post: <T>(url: string, body?: unknown) => request<T>("POST", url, body ?? {}),
  put: <T>(url: string, body?: unknown) => request<T>("PUT", url, body ?? {}),
  patch: <T>(url: string, body?: unknown) => request<T>("PATCH", url, body ?? {}),
  del: <T>(url: string, body?: unknown) => request<T>("DELETE", url, body),
  form: <T>(url: string, form: FormData) => request<T>("POST", url, form, true),
};

/** Upload with progress reporting (fetch has no upload progress). */
export function uploadWithProgress<T>(url: string, form: FormData, onProgress: (pct: number) => void): Promise<T> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", `/api${url}`);
    xhr.withCredentials = true;
    xhr.setRequestHeader("X-Requested-With", "XMLHttpRequest");
    xhr.upload.onprogress = (e) => e.lengthComputable && onProgress(Math.round((e.loaded / e.total) * 100));
    xhr.onload = () => {
      let data: unknown = null;
      try {
        data = JSON.parse(xhr.responseText);
      } catch {
        data = null;
      }
      if (xhr.status === 401) onUnauthorized?.();
      if (xhr.status >= 200 && xhr.status < 300) resolve(data as T);
      else reject(new ApiError(xhr.status, detailMessage(data, `Upload failed (${xhr.status})`)));
    };
    xhr.onerror = () => reject(new ApiError(0, "Network error during upload"));
    xhr.send(form);
  });
}
