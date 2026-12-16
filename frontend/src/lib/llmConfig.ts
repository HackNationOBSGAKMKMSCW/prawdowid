/**
 * Własny model AI użytkownika (okno „Podłącz model AI”).
 *
 * Konfiguracja zostaje w przeglądarce: domyślnie w `sessionStorage` (znika po zamknięciu
 * karty), z opcją „Zapamiętaj na tym urządzeniu” w `localStorage`. Do serwera trafia tylko
 * w nagłówkach `X-LLM-*` zapytań, które jej potrzebują (`/api/check`, WhatsApp, test).
 */

export type ReasoningEffort = '' | 'off' | 'none' | 'minimal' | 'low' | 'medium' | 'high';

export interface LlmConfig {
  /** Id presetu dostawcy z `GET /api/llm/status` (`custom` = własny adres). */
  provider: string;
  baseUrl: string;
  model: string;
  apiKey: string;
  /** `''` = jak ustawił serwer. */
  reasoningEffort: ReasoningEffort;
}

const STORAGE_KEY = 'prawdowid:llm';

/** Dostępne pamięci przeglądarki: `remembered` = `localStorage` (zostaje po zamknięciu). */
function storages(): { storage: Storage; remembered: boolean }[] {
  const found: { storage: Storage; remembered: boolean }[] = [];
  const candidates: [() => Storage, boolean][] = [
    [() => sessionStorage, false],
    [() => localStorage, true],
  ];
  for (const [get, remembered] of candidates) {
    try {
      found.push({ storage: get(), remembered });
    } catch {
      // Zablokowana pamięć (tryb prywatny, ustawienia przeglądarki).
    }
  }
  return found;
}

function parse(raw: string | null): LlmConfig | null {
  if (!raw) return null;
  try {
    const value = JSON.parse(raw) as Partial<LlmConfig>;
    if (typeof value.baseUrl !== 'string' || typeof value.model !== 'string') return null;
    if (!value.baseUrl.trim() || !value.model.trim()) return null;
    return {
      provider: typeof value.provider === 'string' ? value.provider : 'custom',
      baseUrl: value.baseUrl,
      model: value.model,
      apiKey: typeof value.apiKey === 'string' ? value.apiKey : '',
      reasoningEffort: (value.reasoningEffort ?? '') as ReasoningEffort,
    };
  } catch {
    return null;
  }
}

/** Zapisana konfiguracja i czy zapamiętana na urządzeniu (`localStorage`). */
export function loadLlmConfig(): { config: LlmConfig | null; remembered: boolean } {
  for (const { storage, remembered } of storages()) {
    try {
      const config = parse(storage.getItem(STORAGE_KEY));
      if (config) return { config, remembered };
    } catch {
      // Pomijamy niedostępną pamięć.
    }
  }
  return { config: null, remembered: false };
}

let current: LlmConfig | null = loadLlmConfig().config;

export function saveLlmConfig(config: LlmConfig, remember: boolean): void {
  current = config;
  clearStored();
  try {
    (remember ? localStorage : sessionStorage).setItem(STORAGE_KEY, JSON.stringify(config));
  } catch {
    // Bez pamięci przeglądarki konfiguracja działa do przeładowania strony.
  }
}

function clearStored(): void {
  for (const { storage } of storages()) {
    try {
      storage.removeItem(STORAGE_KEY);
    } catch {
      // Brak dostępu do pamięci.
    }
  }
}

/** „Zapomnij klucz”: usuwa konfigurację z obu pamięci przeglądarki. */
export function clearLlmConfig(): void {
  current = null;
  clearStored();
}

/** Nagłówki `X-LLM-*` dla `config` (domyślnie zapisanej); puste, gdy brak modelu. */
export function llmHeaders(config: LlmConfig | null = current): Record<string, string> {
  if (!config) return {};
  const headers: Record<string, string> = {
    'X-LLM-Base-URL': config.baseUrl.trim(),
    'X-LLM-Model': config.model.trim(),
  };
  if (config.apiKey.trim()) headers['X-LLM-API-Key'] = config.apiKey.trim();
  if (config.reasoningEffort) headers['X-LLM-Reasoning-Effort'] = config.reasoningEffort;
  return headers;
}

/** Kody błędów modelu z backendu (`backend/user_llm.py`, `backend/llm_routes.py`). */
export const LLM_ERROR_CODES = [
  'llm_auth_failed',
  'llm_model_not_found',
  'llm_rate_limited',
  'llm_unreachable',
  'llm_bad_request',
  'llm_provider_error',
  'llm_not_configured',
  'llm_unsafe_url',
  'llm_timeout',
  'llm_no_json',
  'invalid_llm_config',
  'user_llm_disabled',
] as const;

export type LlmErrorCode = (typeof LLM_ERROR_CODES)[number];

export function isLlmErrorCode(code: string): code is LlmErrorCode {
  return (LLM_ERROR_CODES as readonly string[]).includes(code);
}

/** Opis problemu z modelem dla użytkownika. */
export function llmProblem(code: string, rpm = { min: 15, best: 24 }): string {
  switch (code) {
    case 'llm_auth_failed':
      return 'Dostawca odrzucił klucz API. Sprawdź, czy klucz jest poprawny, aktywny i ma dostęp do tego modelu.';
    case 'llm_model_not_found':
      return 'Dostawca nie zna tego modelu. Pobierz listę modeli i wybierz jeden z niej.';
    case 'llm_rate_limited':
      return `Model przekroczył limit zapytań na minutę. Odczekaj chwilę albo wybierz model lub plan z wyższym limitem (min. ${rpm.min}, najlepiej ok. ${rpm.best} zapytań na minutę).`;
    case 'llm_unreachable':
      return 'Nie można połączyć się z adresem API. Sprawdź adres w ustawieniach zaawansowanych.';
    case 'llm_unsafe_url':
      return 'Adres API musi być publiczny. Lokalny serwer (np. Ollama) działa tylko wtedy, gdy aplikacja jest uruchomiona na tym samym komputerze.';
    case 'llm_bad_request':
      return 'Model odrzucił zapytanie. Spróbuj innego modelu albo zmień poziom rozumowania.';
    case 'llm_provider_error':
      return 'Dostawca modelu zwrócił błąd. Spróbuj ponownie za chwilę.';
    case 'llm_timeout':
      return 'Model nie odpowiedział na czas. Spróbuj szybszego modelu.';
    case 'llm_no_json':
      return 'Model odpowiada, ale nie w formacie JSON, którego potrzebuje aplikacja. Wybierz większy model.';
    case 'llm_not_configured':
      return 'Nie podłączono modelu AI.';
    case 'invalid_llm_config':
      return 'Sprawdź adres API, nazwę modelu i klucz — któreś z pól ma niepoprawny format.';
    case 'user_llm_disabled':
      return 'Ten serwer nie pozwala podłączyć własnego modelu.';
    case 'network':
      return 'Brak połączenia z serwerem Sprawdź.To. Sprawdź internet i spróbuj ponownie.';
    default:
      return 'Nie udało się połączyć z modelem. Sprawdź ustawienia i spróbuj ponownie.';
  }
}
