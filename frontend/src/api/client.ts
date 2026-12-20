/** 统一后端 API 客户端（全链路 /api/v1/*，自动解包 {code, data, message}，支持超时、取消与幂等 GET 重试）。 */

export interface ApiEnvelope<T> {
  code: string;
  data: T;
  message: string;
}

export interface ApiRequestOptions {
  signal?: AbortSignal;
  timeoutMs?: number;
  retries?: number;
}

const BASE = '/api/v1';
const DEFAULT_GET_TIMEOUT_MS = 30_000;
const DEFAULT_MUTATION_TIMEOUT_MS = 60_000;

export function isAbortError(err: unknown): boolean {
  if (!err || typeof err !== 'object') return false;
  const name = (err as { name?: string }).name;
  return name === 'AbortError';
}

function authHeaders(extra: Record<string, string> = {}): Record<string, string> {
  const token = typeof window !== 'undefined' ? window.localStorage.getItem('platform_auth_token') : null;
  return token ? { ...extra, 'X-Platform-Token': token } : extra;
}

async function parseResponse<T>(resp: Response): Promise<T> {
  const contentType = resp.headers.get('content-type') || '';
  if (!contentType.includes('application/json')) {
    const rawText = await resp.text().catch(() => '');
    const snippet = rawText.replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ').trim().slice(0, 120);
    if (!resp.ok) {
      throw new Error(
        resp.status === 502 || resp.status === 503 || resp.status === 504
          ? `后端服务暂时不可用 (${resp.status})，请稍后重试`
          : snippet || `服务返回非 JSON 响应 (${resp.status})`,
      );
    }
    throw new Error(snippet || `服务返回了意外的数据格式 (${resp.status})`);
  }

  let payload: ApiEnvelope<T> & { detail?: string | { message?: string } };
  try {
    payload = (await resp.json()) as ApiEnvelope<T> & { detail?: string | { message?: string } };
  } catch {
    throw new Error(`响应 JSON 解析失败 (${resp.status})`);
  }

  if (!resp.ok || payload.code !== 'OK') {
    const detailMsg =
      typeof payload.detail === 'string'
        ? payload.detail
        : payload.detail && typeof payload.detail === 'object'
          ? payload.detail.message
          : '';
    throw new Error(payload.message || detailMsg || `请求失败 (${resp.status})`);
  }
  return payload.data;
}

async function fetchWithTimeout(
  input: string,
  init: RequestInit,
  timeoutMs: number,
  externalSignal?: AbortSignal,
): Promise<Response> {
  const controller = new AbortController();
  let timedOut = false;

  const onExternalAbort = () => controller.abort();
  if (externalSignal) {
    if (externalSignal.aborted) {
      controller.abort();
    } else {
      externalSignal.addEventListener('abort', onExternalAbort, { once: true });
    }
  }

  const timer = window.setTimeout(() => {
    timedOut = true;
    controller.abort();
  }, timeoutMs);

  try {
    return await fetch(input, { ...init, signal: controller.signal });
  } catch (err) {
    if (timedOut) {
      throw new Error(`请求超时（超过 ${Math.round(timeoutMs / 1000)} 秒），请稍后重试`);
    }
    throw err;
  } finally {
    window.clearTimeout(timer);
    if (externalSignal) {
      externalSignal.removeEventListener('abort', onExternalAbort);
    }
  }
}

function isRetryableStatus(status: number): boolean {
  return status === 502 || status === 503 || status === 504;
}

export async function apiGet<T>(
  path: string,
  params?: Record<string, string | number | boolean | undefined>,
  options?: ApiRequestOptions,
): Promise<T> {
  const url = new URL(`${BASE}${path}`, window.location.origin);
  if (params) {
    Object.entries(params).forEach(([k, v]) => {
      if (v !== undefined && v !== '') url.searchParams.set(k, String(v));
    });
  }
  const timeoutMs = options?.timeoutMs ?? DEFAULT_GET_TIMEOUT_MS;
  const maxRetries = options?.retries ?? 1;
  let attempt = 0;

  while (true) {
    try {
      const resp = await fetchWithTimeout(
        url.toString(),
        { headers: authHeaders() },
        timeoutMs,
        options?.signal,
      );
      if (isRetryableStatus(resp.status) && attempt < maxRetries) {
        attempt += 1;
        await new Promise((r) => window.setTimeout(r, 350 * attempt));
        continue;
      }
      return await parseResponse<T>(resp);
    } catch (err) {
      if (isAbortError(err) || options?.signal?.aborted) throw err;
      const isNetworkErr = err instanceof TypeError;
      if (isNetworkErr && attempt < maxRetries) {
        attempt += 1;
        await new Promise((r) => window.setTimeout(r, 350 * attempt));
        continue;
      }
      throw err;
    }
  }
}

export async function apiPost<T>(path: string, body?: unknown, options?: ApiRequestOptions): Promise<T> {
  const resp = await fetchWithTimeout(
    `${BASE}${path}`,
    {
      method: 'POST',
      headers: authHeaders({ 'Content-Type': 'application/json' }),
      body: body !== undefined ? JSON.stringify(body) : '{}',
    },
    options?.timeoutMs ?? DEFAULT_MUTATION_TIMEOUT_MS,
    options?.signal,
  );
  return parseResponse<T>(resp);
}

export async function apiPut<T>(path: string, body: unknown, options?: ApiRequestOptions): Promise<T> {
  const resp = await fetchWithTimeout(
    `${BASE}${path}`,
    {
      method: 'PUT',
      headers: authHeaders({ 'Content-Type': 'application/json' }),
      body: JSON.stringify(body),
    },
    options?.timeoutMs ?? DEFAULT_MUTATION_TIMEOUT_MS,
    options?.signal,
  );
  return parseResponse<T>(resp);
}

export async function apiPatch<T>(path: string, body: unknown, options?: ApiRequestOptions): Promise<T> {
  const resp = await fetchWithTimeout(
    `${BASE}${path}`,
    {
      method: 'PATCH',
      headers: authHeaders({ 'Content-Type': 'application/json' }),
      body: JSON.stringify(body),
    },
    options?.timeoutMs ?? DEFAULT_MUTATION_TIMEOUT_MS,
    options?.signal,
  );
  return parseResponse<T>(resp);
}

export async function apiDelete<T>(path: string, options?: ApiRequestOptions): Promise<T> {
  const resp = await fetchWithTimeout(
    `${BASE}${path}`,
    { method: 'DELETE', headers: authHeaders() },
    options?.timeoutMs ?? DEFAULT_MUTATION_TIMEOUT_MS,
    options?.signal,
  );
  return parseResponse<T>(resp);
}

/** 多模态提交：一句话 + 可选附件（.xlsx/.csv/.pdf/图片），走 multipart。 */
export async function apiPostForm<T>(
  path: string,
  fields: Record<string, string>,
  files?: File[],
  options?: ApiRequestOptions,
): Promise<T> {
  const form = new FormData();
  Object.entries(fields).forEach(([k, v]) => form.append(k, v));
  (files || []).forEach((f) => form.append('files', f));
  const resp = await fetchWithTimeout(
    `${BASE}${path}`,
    { method: 'POST', headers: authHeaders(), body: form },
    options?.timeoutMs ?? DEFAULT_MUTATION_TIMEOUT_MS,
    options?.signal,
  );
  return parseResponse<T>(resp);
}

export async function apiUpload<T>(
  path: string,
  file: File,
  extraFields?: Record<string, string>,
  options?: ApiRequestOptions,
): Promise<T> {
  const form = new FormData();
  form.append('file', file);
  if (extraFields) {
    Object.entries(extraFields).forEach(([k, v]) => form.append(k, v));
  }
  const resp = await fetchWithTimeout(
    `${BASE}${path}`,
    { method: 'POST', headers: authHeaders(), body: form },
    options?.timeoutMs ?? DEFAULT_MUTATION_TIMEOUT_MS,
    options?.signal,
  );
  return parseResponse<T>(resp);
}

export function fmtNum(val: number | null | undefined, digits = 0): string {
  if (val === null || val === undefined || Number.isNaN(val)) return '—';
  return Number(val).toLocaleString('zh-CN', {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  });
}

export function exportDownloadUrl(
  reportType: 'forecast' | 'sop' | 'aps' | 'execution' | 'dispatch' | 'picking' | 'procurement',
  factory = 'all',
  version?: string,
): string {
  const qs = new URLSearchParams({ factory });
  if (version) qs.set('version', version);
  return `${BASE}/ops/exports/${reportType}?${qs.toString()}`;
}
