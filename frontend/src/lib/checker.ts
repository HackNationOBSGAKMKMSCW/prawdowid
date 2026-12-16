import { createContext, useCallback, useContext, useEffect, useRef, useState } from 'react';
import { API_MODE, ApiError, checkMessage, type ApiErrorCode, type LLMConfig } from '../api/client.ts';
import type { Scenario } from '../api/mock.ts';
import type { CheckResult } from '../api/types.ts';

export type StateKind = 'clarify' | 'out_of_scope' | 'failure';

/** Szczegóły awarii z backendu (kod z `backend/API.md`) do dopasowania komunikatu. */
export interface FailureInfo {
  code: ApiErrorCode;
  requestId?: string;
}

export type Screen =
  | { name: 'start' }
  | { name: 'checking' }
  | { name: 'result'; result: CheckResult; runId: number }
  | { name: 'state'; kind: StateKind; failure?: FailureInfo };

export interface Checker {
  screen: Screen;
  input: string;
  setInput: (value: string) => void;
  /** Pusta wiadomość przy próbie sprawdzenia. */
  error: boolean;
  /** Sprawdza `text` (domyślnie bieżącą treść pola). */
  run: (text?: string, scenario?: Scenario) => void;
  /** Ponawia ostatnie sprawdzenie po błędzie. */
  retry: () => void;
  /** Wraca do formularza; `clear` czyści pole. */
  goStart: (clear: boolean) => void;
  llmConfig: LLMConfig | null;
  llmSettingsOpen: boolean;
  openLlmSettings: () => void;
  closeLlmSettings: () => void;
  saveLlmConfig: (config: LLMConfig) => void;
}

/** Stan sprawdzania wiadomości: ekran startowy → sprawdzanie → wynik albo komunikat. */
export function useCheckerState(): Checker {
  const [screen, setScreen] = useState<Screen>({ name: 'start' });
  const [input, setInputValue] = useState('');
  const [error, setError] = useState(false);
  const [llmConfig, setLlmConfig] = useState<LLMConfig | null>(null);
  const [llmSettingsOpen, setLlmSettingsOpen] = useState(API_MODE === 'live');
  const controller = useRef<AbortController | null>(null);
  const lastScenario = useRef<Scenario | undefined>(undefined);
  const pendingCheck = useRef<string | null>(null);
  const runCounter = useRef(0);

  const abort = useCallback(() => {
    controller.current?.abort();
    controller.current = null;
  }, []);

  useEffect(() => abort, [abort]);

  const setInput = useCallback((value: string) => {
    setInputValue(value);
    setError(false);
  }, []);

  const run = useCallback(
    (text?: string, scenario?: Scenario) => {
      const value = (text ?? input).trim();
      if (!value) {
        setError(true);
        return;
      }
      if (API_MODE === 'live' && !llmConfig && !scenario) {
        pendingCheck.current = value;
        setInputValue(value);
        setLlmSettingsOpen(true);
        return;
      }
      abort();
      const ctrl = new AbortController();
      const runId = ++runCounter.current;
      controller.current = ctrl;
      lastScenario.current = scenario;
      setInputValue(value);
      setError(false);
      setScreen({ name: 'checking' });

      checkMessage(value, {
        signal: ctrl.signal,
        scenario,
        llmConfig: scenario || !llmConfig ? undefined : llmConfig,
      }).then(
        (response) => {
          if (ctrl.signal.aborted) return;
          if (response.status === 'result') setScreen({ name: 'result', result: response, runId });
          else setScreen({ name: 'state', kind: response.status });
        },
        (err: unknown) => {
          if (ctrl.signal.aborted) return;
          const failure = err instanceof ApiError ? { code: err.code, requestId: err.requestId } : undefined;
          setScreen({ name: 'state', kind: 'failure', failure });
        },
      );
    },
    [input, abort, llmConfig],
  );

  useEffect(() => {
    if (!llmConfig || pendingCheck.current === null) return;
    const text = pendingCheck.current;
    pendingCheck.current = null;
    run(text);
  }, [llmConfig, run]);

  const retry = useCallback(() => {
    // Awaria z paska demo jest symulowana – ponowienie pokazuje zwykły wynik.
    const scenario = lastScenario.current === 'failure' ? 'generic' : lastScenario.current;
    run(input, scenario);
  }, [run, input]);

  const goStart = useCallback(
    (clear: boolean) => {
      abort();
      if (clear) setInputValue('');
      setError(false);
      setScreen({ name: 'start' });
    },
    [abort],
  );

  const openLlmSettings = useCallback(() => setLlmSettingsOpen(true), []);
  const closeLlmSettings = useCallback(() => {
    if (llmConfig) setLlmSettingsOpen(false);
  }, [llmConfig]);
  const saveLlmConfig = useCallback((config: LLMConfig) => {
    setLlmConfig(config);
    setLlmSettingsOpen(false);
  }, []);

  return {
    screen,
    input,
    setInput,
    error,
    run,
    retry,
    goStart,
    llmConfig,
    llmSettingsOpen,
    openLlmSettings,
    closeLlmSettings,
    saveLlmConfig,
  };
}

export const CheckerContext = createContext<Checker | null>(null);

export function useChecker(): Checker {
  const checker = useContext(CheckerContext);
  if (!checker) throw new Error('useChecker musi być użyty wewnątrz CheckerContext.Provider');
  return checker;
}
