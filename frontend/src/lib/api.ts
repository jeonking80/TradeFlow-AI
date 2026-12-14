import type { ApiErrorDetail, ApiErrorResponse } from "./types";

export const API_BASE_URL =
  process.env.NEXT_PUBLIC_API_BASE_URL?.replace(/\/+$/, "") ||
  "http://localhost:8000";

export const TOKEN_STORAGE_KEY = "tradeflow_access_token";

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly details: Record<string, unknown>;
  readonly requestId?: string;

  constructor(
    status: number,
    code: string,
    message: string,
    details: Record<string, unknown> = {},
    requestId?: string,
  ) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.details = details;
    this.requestId = requestId;
  }
}

export function getStoredToken(): string | null {
  if (typeof window === "undefined") {
    return null;
  }
  try {
    return window.localStorage.getItem(TOKEN_STORAGE_KEY);
  } catch {
    return null;
  }
}

export function setStoredToken(token: string | null): void {
  if (typeof window === "undefined") {
    return;
  }
  try {
    if (token) {
      window.localStorage.setItem(TOKEN_STORAGE_KEY, token);
    } else {
      window.localStorage.removeItem(TOKEN_STORAGE_KEY);
    }
  } catch {
    // Ignore storage errors in restricted environments.
  }
}

function parseErrorPayload(
  status: number,
  payload: ApiErrorResponse | null,
): ApiError {
  if (!payload) {
    return new ApiError(status, "HTTP_ERROR", `Request failed (${status})`);
  }

  // Standard nested format: { error: { code, message, details, request_id } }
  if (payload.error && typeof payload.error === "object") {
    const err: ApiErrorDetail = payload.error;
    return new ApiError(
      status,
      err.code || "HTTP_ERROR",
      err.message || `Request failed (${status})`,
      err.details || {},
      err.request_id,
    );
  }

  // Canonical flat format from docs/03_api_specification.md Section 2.2
  if (payload.code || payload.message) {
    return new ApiError(
      status,
      payload.code || "HTTP_ERROR",
      payload.message || `Request failed (${status})`,
      payload.details || {},
      payload.request_id,
    );
  }

  // FastAPI default detail format
  if (typeof payload.detail === "string") {
    return new ApiError(status, "HTTP_ERROR", payload.detail);
  }
  if (payload.detail && !Array.isArray(payload.detail)) {
    return new ApiError(
      status,
      payload.detail.code || "HTTP_ERROR",
      payload.detail.message || `Request failed (${status})`,
      payload.detail.details || {},
      payload.detail.request_id,
    );
  }
  if (Array.isArray(payload.detail) && payload.detail.length > 0) {
    const first = payload.detail[0];
    return new ApiError(
      status,
      "REQUEST_SCHEMA_ERROR",
      first?.msg || "Validation error",
      { validation_errors: payload.detail },
    );
  }

  return new ApiError(status, "HTTP_ERROR", `Request failed (${status})`);
}

export interface ApiFetchOptions extends Omit<RequestInit, "body"> {
  body?: unknown;
  skipAuth?: boolean;
  skipAuthRedirect?: boolean;
}

export async function apiFetch<T>(
  path: string,
  options: ApiFetchOptions = {},
): Promise<T> {
  const {
    body,
    headers: customHeaders,
    skipAuth = false,
    skipAuthRedirect = false,
    ...rest
  } = options;

  const url = path.startsWith("http")
    ? path
    : `${API_BASE_URL}${path.startsWith("/") ? path : `/${path}`}`;

  const headers = new Headers(customHeaders);

  if (!skipAuth) {
    const token = getStoredToken();
    if (token && !headers.has("Authorization")) {
      headers.set("Authorization", `Bearer ${token}`);
    }
  }

  let preparedBody: BodyInit | undefined;
  if (body !== undefined && body !== null) {
    if (body instanceof FormData) {
      // Browser must set multipart/form-data with boundary automatically.
      headers.delete("Content-Type");
      preparedBody = body;
    } else if (typeof body === "string") {
      preparedBody = body;
    } else {
      if (!headers.has("Content-Type")) {
        headers.set("Content-Type", "application/json");
      }
      preparedBody = JSON.stringify(body);
    }
  }

  const response = await fetch(url, {
    ...rest,
    headers,
    body: preparedBody,
  });

  if (response.status === 204) {
    return undefined as T;
  }

  const contentType = response.headers.get("content-type") || "";
  let parsed: unknown = null;
  if (contentType.includes("application/json")) {
    try {
      parsed = await response.json();
    } catch {
      parsed = null;
    }
  } else {
    try {
      const text = await response.text();
      parsed = text ? { message: text } : null;
    } catch {
      parsed = null;
    }
  }

  if (!response.ok) {
    const apiError = parseErrorPayload(
      response.status,
      parsed as ApiErrorResponse | null,
    );

    if (response.status === 401 && !skipAuthRedirect) {
      setStoredToken(null);
      if (
        typeof window !== "undefined" &&
        window.location.pathname !== "/login"
      ) {
        window.location.href = "/login";
      }
    }

    throw apiError;
  }

  return parsed as T;
}

function parseFilenameFromDisposition(
  disposition: string | null,
  fallback: string,
): string {
  if (!disposition) return fallback;
  const utf8Match = disposition.match(/filename\*\s*=\s*UTF-8''([^;]+)/i);
  if (utf8Match?.[1]) {
    const raw = utf8Match[1].trim().replace(/^"|"$/g, "");
    try {
      return decodeURIComponent(raw);
    } catch {
      return raw;
    }
  }
  const plainMatch = disposition.match(/filename\s*=\s*(?:"([^"]+)"|([^;]+))/i);
  const matched = plainMatch?.[1] || plainMatch?.[2];
  return matched ? matched.trim() : fallback;
}

export async function apiDownloadBlob(
  path: string,
  fallbackFilename: string,
): Promise<void> {
  const url = path.startsWith("http")
    ? path
    : `${API_BASE_URL}${path.startsWith("/") ? path : `/${path}`}`;

  const headers = new Headers();
  const token = getStoredToken();
  if (token) {
    headers.set("Authorization", `Bearer ${token}`);
  }

  const response = await fetch(url, {
    method: "GET",
    headers,
  });

  if (!response.ok) {
    const contentType = response.headers.get("content-type") || "";
    let parsed: ApiErrorResponse | null = null;
    if (contentType.includes("application/json")) {
      try {
        parsed = (await response.json()) as ApiErrorResponse;
      } catch {
        parsed = null;
      }
    } else {
      try {
        const text = await response.text();
        parsed = text ? { message: text } : null;
      } catch {
        parsed = null;
      }
    }

    const apiError = parseErrorPayload(response.status, parsed);
    if (response.status === 401) {
      setStoredToken(null);
      if (
        typeof window !== "undefined" &&
        window.location.pathname !== "/login"
      ) {
        window.location.href = "/login";
      }
    }
    throw apiError;
  }

  const blob = await response.blob();
  const filename = parseFilenameFromDisposition(
    response.headers.get("content-disposition"),
    fallbackFilename,
  );

  if (typeof window === "undefined") {
    return;
  }

  const objectUrl = window.URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = objectUrl;
  anchor.download = filename;
  anchor.style.display = "none";
  document.body.appendChild(anchor);
  anchor.click();
  document.body.removeChild(anchor);
  window.setTimeout(() => {
    window.URL.revokeObjectURL(objectUrl);
  }, 1000);
}
