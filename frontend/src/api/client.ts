import { type LlmConfig, type LlmErrorCode, llmHeaders } from '../lib/llmConfig.ts';
import { mockCheck, type Scenario } from './mock.ts';
import type { CheckResponse } from './types.ts';

/**
 * `mock` – odpowiedzi przykładowe, bez backendu (domyślnie).
 * `live` – zapytania do `/api` (w dev Vite przekierowuje je na 127.0.0.1:8000).
 */
export const API_MODE: 'mock' | 'live' = import.meta.env.VITE_API_MODE === 'live' ? 'live' : 'mock';

const API_BASE = (import.meta.env.VITE_API_BASE_URL || '/api').replace(/\/$/, '');

/**
 * Kody błędów backendu (`backend/API.md`) oraz dwa po stronie przeglądarki:
 * `network` (brak połączenia) i `timeout` (przekroczony VITE_CHECK_TIMEOUT_MS).
 */
export type ApiErrorCode =
  | 'invalid_request'
  | 'invalid_url'
  | 'unsafe_url'
  | 'url_unavailable'
  | 'request_too_large'
  | 'result_not_found'
  | 'analysis_failed'
  | 'invalid_analysis_result'
  | 'analysis_busy'
  // odmowa monitora panelu admina (backend/admin/web.py)
  | 'request_refused'
  | 'user_blocked'
  | 'storage_unavailable'
  | 'analysis_timeout'
  | 'internal_error'
  // własny model użytkownika (okno „Podłącz model AI”)
  | LlmErrorCode
  | 'network'
  | 'timeout'
  | 'unknown';

export class ApiError extends Error {
  readonly status: number;
  readonly code: ApiErrorCode;
  /** `X-Request-ID` z odpowiedzi — do zgłoszenia problemu. */
  readonly requestId?: string;

  constructor(status: number, code: ApiErrorCode, message: string, requestId?: string) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.code = code;
    this.requestId = requestId;
  }
}

/** Odpowiedź błędu backendu: `{ "error": { "code", "message" }, "request_id" }`. */
async function errorFrom(res: Response): Promise<ApiError> {
  let code: ApiErrorCode = 'unknown';
  let message = `${res.status} ${res.statusText}`;
  let requestId = res.headers.get('X-Request-ID') ?? undefined;
  try {
    const body = (await res.json()) as { error?: { code?: string; message?: string }; request_id?: string };
    if (body.error?.code) code = body.error.code as ApiErrorCode;
    if (body.error?.message) message = body.error.message;
    requestId = body.request_id ?? requestId;
  } catch {
    // Brak JSON (np. 502 z proxy) — zostaje status HTTP.
  }
  return new ApiError(res.status, code, message, requestId);
}

/**
 * `llm`: dołącza nagłówki `X-LLM-*` z zapisanym modelem użytkownika (tylko zapytania, które
 * wołają model — klucz nie leci do innych endpointów); obiekt = ten model zamiast zapisanego.
 */
async function request<T>(
  path: string,
  init?: RequestInit,
  llm: boolean | LlmConfig = false,
): Promise<T> {
  let res: Response;
  try {
    res = await fetch(`${API_BASE}${path}`, {
      ...init,
      headers: {
        ...(init?.body ? { 'Content-Type': 'application/json' } : {}),
        Accept: 'application/json',
        ...(llm ? llmHeaders(llm === true ? undefined : llm) : {}),
        ...init?.headers,
      },
    });
  } catch (err) {
    const name = (err as Error).name;
    if (name === 'TimeoutError') throw new ApiError(0, 'timeout', 'Przekroczono czas oczekiwania.');
    if (name === 'AbortError') throw err;
    throw new ApiError(0, 'network', 'Brak połączenia z serwerem.');
  }
  if (!res.ok) throw await errorFrom(res);
  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

export interface CheckOptions {
  signal?: AbortSignal;
  /** Wymusza przykładowy scenariusz (pasek demo). Zawsze używa danych przykładowych. */
  scenario?: Scenario;
}

/** Po tym czasie sprawdzenie kończy się ekranem „Coś poszło nie tak”. */
const configuredTimeout = Number(import.meta.env.VITE_CHECK_TIMEOUT_MS || 360_000);
const CHECK_TIMEOUT_MS = Number.isFinite(configuredTimeout) && configuredTimeout > 0
  ? configuredTimeout
  : 360_000;

function withTimeout(signal: AbortSignal | undefined, ms: number): AbortSignal {
  const timeout = AbortSignal.timeout(ms);
  return signal ? AbortSignal.any([signal, timeout]) : timeout;
}

/** Limit `text` w `GET /api/check` (backend: `max_length=15_000`). */
export const MAX_TEXT_LENGTH = 15_000;

/** Sprawdza wiadomość albo link. */
export function checkMessage(text: string, options: CheckOptions = {}): Promise<CheckResponse> {
  if (options.scenario || API_MODE === 'mock') {
    return mockCheck(text, options.scenario, options.signal);
  }
  if (text.length > MAX_TEXT_LENGTH) {
    return Promise.reject(new ApiError(422, 'request_too_large', 'Wiadomość jest za długa.'));
  }
  const query = new URLSearchParams({ text });
  return request<CheckResponse>(
    `/check?${query.toString()}`,
    { method: 'GET', signal: withTimeout(options.signal, CHECK_TIMEOUT_MS) },
    true,
  );
}

function isDemoId(id?: string): boolean {
  return !id || id.startsWith('demo-') || API_MODE === 'mock';
}

export type ReportReason = 'wrong_verdict' | 'bad_source' | 'misunderstood' | 'other';

export interface ReportPayload {
  reason: ReportReason;
  comment?: string;
}

/** Zgłasza błędny wynik do przejrzenia przez zespół. */
export async function reportCheck(id: string | undefined, report: ReportPayload): Promise<void> {
  if (isDemoId(id)) {
    await new Promise((resolve) => window.setTimeout(resolve, 600));
    return;
  }
  await request<void>(`/check/${encodeURIComponent(id!)}/report`, {
    method: 'POST',
    body: JSON.stringify(report),
  });
}

// ── stan backendu i lista źródeł ────────────────────────────────────────────

/**
 * `GET /api/health`: czy API strony działa (razem z bazą). W trybie mock zawsze `true`.
 * Nie rzuca wyjątku — zwraca `false`, gdy serwer nie odpowiada.
 */
export async function checkHealth(signal?: AbortSignal): Promise<boolean> {
  if (API_MODE === 'mock') return true;
  try {
    const body = await request<{ status?: string }>('/health', {
      signal: withTimeout(signal, 5_000),
    });
    return body?.status === 'ok';
  } catch (err) {
    if ((err as Error).name === 'AbortError') throw err;
    return false;
  }
}

/** Źródło zaufane z `GET /api/trusted-sources` (tylko pola publiczne). */
export interface TrustedSource {
  id: string;
  name: string;
  url: string;
  /** `official` – urzędowe, `fact_checker` – serwisy sprawdzające fakty, `other` – pozostałe. */
  trust: 'official' | 'fact_checker' | 'other' | (string & {});
  topics: string[];
  description: string;
}

/** Lista źródeł, z których korzysta weryfikacja. W trybie mock `null` (strona pokaże listę z kodu). */
export async function listTrustedSources(signal?: AbortSignal): Promise<TrustedSource[] | null> {
  if (API_MODE === 'mock') return null;
  return request<TrustedSource[]>('/trusted-sources', { signal: withTimeout(signal, 10_000) });
}

// ── własny model AI (okno „Podłącz model AI”) ───────────────────────────────

/** Dostawca z listy w oknie (`backend/user_llm.py: PRESETS`). */
export interface LlmPreset {
  id: string;
  label: string;
  base_url: string;
  default_model: string;
  models: string[];
  key_url: string;
  key_required: boolean;
  note: string;
}

export interface LlmStatus {
  /** Czy serwer pozwala podać własny model (`USER_LLM=on`). */
  user_config: boolean;
  /** Czy serwer ma własny model (bez niego trzeba podać swój). */
  server_configured: boolean;
  /** `http://` i adresy lokalne (Ollama przy backendzie na tym samym komputerze). */
  allow_private: boolean;
  /** Zalecany limit zapytań na minutę modelu. */
  recommended_rpm: { min: number; best: number };
  presets: LlmPreset[];
}

const LLM_OFF: LlmStatus = {
  user_config: false,
  server_configured: true,
  allow_private: false,
  recommended_rpm: { min: 15, best: 24 },
  presets: [],
};

/** `GET /api/llm/status`; w trybie mock i przy błędzie funkcja jest wyłączona. */
export async function fetchLlmStatus(signal?: AbortSignal): Promise<LlmStatus> {
  if (API_MODE === 'mock') return LLM_OFF;
  try {
    return await request<LlmStatus>('/llm/status', { signal: withTimeout(signal, 10_000) });
  } catch (err) {
    if ((err as Error).name === 'AbortError') throw err;
    return LLM_OFF;
  }
}

export interface LlmTestResult {
  ok: boolean;
  /** Kod problemu (`llm_auth_failed`, `llm_no_json`…), gdy `ok` = false. */
  code: string | null;
  latency_ms: number;
  model?: string;
}

/** `POST /api/llm/test`: jedno małe zapytanie do modelu z `config`. */
export async function testLlm(config: LlmConfig, signal?: AbortSignal): Promise<LlmTestResult> {
  try {
    return await request<LlmTestResult>(
      '/llm/test',
      { method: 'POST', signal: withTimeout(signal, 40_000) },
      config,
    );
  } catch (err) {
    if (err instanceof ApiError) return { ok: false, code: err.code, latency_ms: 0 };
    throw err;
  }
}

/** `POST /api/llm/models`: modele zgłaszane przez dostawcę z `config`. */
export async function listLlmModels(
  config: LlmConfig,
  signal?: AbortSignal,
): Promise<{ models: string[]; code: string | null }> {
  try {
    return await request<{ models: string[]; code: string | null }>(
      '/llm/models',
      { method: 'POST', signal: withTimeout(signal, 25_000) },
      config,
    );
  } catch (err) {
    if (err instanceof ApiError) return { models: [], code: err.code };
    throw err;
  }
}
