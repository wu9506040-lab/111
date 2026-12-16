/** 统一后端 API 客户端（全链路 /api/v1/*，自动解包 {code, data, message}）。 */

export interface ApiEnvelope<T> {
  code: string;
  data: T;
  message: string;
}

const BASE = '/api/v1';

function authHeaders(extra: Record<string, string> = {}): Record<string, string> {
  const token = typeof window !== 'undefined' ? window.localStorage.getItem('platform_auth_token') : null;
  return token ? { ...extra, 'X-Platform-Token': token } : extra;
}

async function parseResponse<T>(resp: Response): Promise<T> {
  const payload = (await resp.json()) as ApiEnvelope<T> & { detail?: string };
  if (!resp.ok || payload.code !== 'OK') {
    throw new Error(payload.message || payload.detail || `请求失败 (${resp.status})`);
  }
  return payload.data;
}

export async function apiGet<T>(path: string, params?: Record<string, string | number | boolean | undefined>): Promise<T> {
  const url = new URL(`${BASE}${path}`, window.location.origin);
  if (params) {
    Object.entries(params).forEach(([k, v]) => {
      if (v !== undefined && v !== '') url.searchParams.set(k, String(v));
    });
  }
  const resp = await fetch(url.toString(), { headers: authHeaders() });
  return parseResponse<T>(resp);
}

export async function apiPost<T>(path: string, body?: unknown): Promise<T> {
  const resp = await fetch(`${BASE}${path}`, {
    method: 'POST',
    headers: authHeaders({ 'Content-Type': 'application/json' }),
    body: body !== undefined ? JSON.stringify(body) : '{}',
  });
  return parseResponse<T>(resp);
}

export async function apiPut<T>(path: string, body: unknown): Promise<T> {
  const resp = await fetch(`${BASE}${path}`, {
    method: 'PUT',
    headers: authHeaders({ 'Content-Type': 'application/json' }),
    body: JSON.stringify(body),
  });
  return parseResponse<T>(resp);
}

export async function apiPatch<T>(path: string, body: unknown): Promise<T> {
  const resp = await fetch(`${BASE}${path}`, {
    method: 'PATCH',
    headers: authHeaders({ 'Content-Type': 'application/json' }),
    body: JSON.stringify(body),
  });
  return parseResponse<T>(resp);
}

export async function apiDelete<T>(path: string): Promise<T> {
  const resp = await fetch(`${BASE}${path}`, { method: 'DELETE', headers: authHeaders() });
  return parseResponse<T>(resp);
}

/** 多模态提交：一句话 + 可选附件（.xlsx/.csv/.pdf/图片），走 multipart。 */
export async function apiPostForm<T>(
  path: string,
  fields: Record<string, string>,
  files?: File[],
): Promise<T> {
  const form = new FormData();
  Object.entries(fields).forEach(([k, v]) => form.append(k, v));
  (files || []).forEach((f) => form.append('files', f));
  const resp = await fetch(`${BASE}${path}`, { method: 'POST', headers: authHeaders(), body: form });
  return parseResponse<T>(resp);
}

export async function apiUpload<T>(path: string, file: File, extraFields?: Record<string, string>): Promise<T> {
  const form = new FormData();
  form.append('file', file);
  if (extraFields) {
    Object.entries(extraFields).forEach(([k, v]) => form.append(k, v));
  }
  const resp = await fetch(`${BASE}${path}`, { method: 'POST', headers: authHeaders(), body: form });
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
  version?: string
): string {
  const qs = new URLSearchParams({ factory });
  if (version) qs.set('version', version);
  return `${BASE}/ops/exports/${reportType}?${qs.toString()}`;
}
