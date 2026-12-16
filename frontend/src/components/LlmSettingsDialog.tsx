import { useEffect, useId, useRef, useState, type FormEvent } from 'react';
import { listLlmModels, type LlmPreset, type LlmStatus, testLlm } from '../api/client.ts';
import { type LlmDialogReason, useLlm } from '../lib/llm.ts';
import { type LlmConfig, llmProblem, type ReasoningEffort } from '../lib/llmConfig.ts';
import Modal from './Modal.tsx';

const REASONING: { value: ReasoningEffort; label: string }[] = [
  { value: '', label: 'Domyślny (bez rozumowania, gdy model pozwala)' },
  { value: 'low', label: 'Niski' },
  { value: 'medium', label: 'Średni' },
  { value: 'high', label: 'Wysoki (wolniej, więcej zapytań)' },
  { value: 'off', label: 'Nie wysyłaj tego parametru' },
];

const TITLES: Record<LlmDialogReason, string> = {
  needed: 'Podłącz model AI',
  error: 'Zmień ustawienia modelu AI',
  manual: 'Model AI',
};

type TestState =
  | { state: 'idle' }
  | { state: 'testing' }
  | { state: 'done'; ok: boolean; code: string | null; latency: number; signature: string };

interface Props {
  open: boolean;
  /** Numer otwarcia: każde otwarcie montuje formularz od nowa (z zapisanych ustawień). */
  session: number;
  reason: LlmDialogReason;
  status: LlmStatus;
  onClose: () => void;
  /** Po zapisaniu (okno zamyka rodzic). */
  onSaved: () => void;
}

function signature(config: LlmConfig): string {
  return JSON.stringify([config.baseUrl.trim(), config.model.trim(), config.apiKey.trim(), config.reasoningEffort]);
}

export default function LlmSettingsDialog({ open, session, reason, status, onClose, onSaved }: Props) {
  return (
    <Modal open={open} onClose={onClose} title={TITLES[reason]} wide>
      <LlmForm key={session} open={open} reason={reason} status={status} onSaved={onSaved} />
    </Modal>
  );
}

function LlmForm({ open, reason, status, onSaved }: Omit<Props, 'session' | 'onClose'>) {
  const llm = useLlm();
  const presets = status.presets.filter((p) => p.id !== 'ollama' || status.allow_private);
  const rpm = status.recommended_rpm;
  const ids = {
    key: useId(),
    keyHint: useId(),
    model: useId(),
    models: useId(),
    modelHint: useId(),
    url: useId(),
    effort: useId(),
  };

  // Start: zapisana konfiguracja albo pierwszy dostawca z listy.
  const saved = llm.config;
  const first = presets[0];
  const [provider, setProvider] = useState(saved?.provider ?? first?.id ?? 'custom');
  const [baseUrl, setBaseUrl] = useState(saved?.baseUrl ?? first?.base_url ?? '');
  const [model, setModel] = useState(saved?.model ?? first?.default_model ?? '');
  const [apiKey, setApiKey] = useState(saved?.apiKey ?? '');
  const [effort, setEffort] = useState<ReasoningEffort>(saved?.reasoningEffort ?? '');
  const [remember, setRemember] = useState(llm.remembered);
  const [showKey, setShowKey] = useState(false);
  const [advanced, setAdvanced] = useState(provider === 'custom');
  const [fetched, setFetched] = useState<string[] | null>(null);
  const [modelsState, setModelsState] = useState<'idle' | 'loading' | string>('idle');
  const [test, setTest] = useState<TestState>({ state: 'idle' });
  const [missing, setMissing] = useState<{ key?: boolean; model?: boolean; url?: boolean }>({});
  /** Test przed zapisem się nie udał: drugi klik zapisuje mimo to. */
  const [unverified, setUnverified] = useState(false);
  const pending = useRef<AbortController | null>(null);

  const preset: LlmPreset | undefined = presets.find((p) => p.id === provider);

  // Zamknięcie okna przerywa test albo pobieranie listy modeli.
  useEffect(() => {
    if (!open) pending.current?.abort();
  }, [open]);
  useEffect(() => () => pending.current?.abort(), []);

  const config = (): LlmConfig => ({
    provider,
    baseUrl: baseUrl.trim(),
    model: model.trim(),
    apiKey: apiKey.trim(),
    reasoningEffort: effort,
  });

  const changed = () => {
    setTest({ state: 'idle' });
    setUnverified(false);
  };

  const choose = (next: LlmPreset) => {
    if (next.id === provider) return;
    setProvider(next.id);
    setBaseUrl(next.base_url);
    setModel(next.default_model);
    setFetched(null);
    setModelsState('idle');
    setMissing({});
    if (next.id === 'custom') setAdvanced(true);
    changed();
  };

  const validate = (): boolean => {
    const problems = {
      key: Boolean(preset?.key_required) && !apiKey.trim(),
      model: !model.trim(),
      url: !baseUrl.trim(),
    };
    setMissing(problems);
    if (problems.url) setAdvanced(true);
    return !problems.key && !problems.model && !problems.url;
  };

  const abortPending = () => {
    pending.current?.abort();
    const ctrl = new AbortController();
    pending.current = ctrl;
    return ctrl;
  };

  const runTest = async (): Promise<boolean> => {
    if (!validate()) return false;
    const ctrl = abortPending();
    const current = config();
    setTest({ state: 'testing' });
    try {
      const result = await testLlm(current, ctrl.signal);
      if (ctrl.signal.aborted) return false;
      setTest({
        state: 'done',
        ok: result.ok,
        code: result.code,
        latency: result.latency_ms,
        signature: signature(current),
      });
      return result.ok;
    } catch {
      if (!ctrl.signal.aborted) {
        setTest({ state: 'done', ok: false, code: 'network', latency: 0, signature: signature(current) });
      }
      return false;
    }
  };

  const fetchModels = async () => {
    if (!baseUrl.trim()) {
      setMissing((m) => ({ ...m, url: true }));
      setAdvanced(true);
      return;
    }
    const ctrl = abortPending();
    setModelsState('loading');
    try {
      const result = await listLlmModels(config(), ctrl.signal);
      if (ctrl.signal.aborted) return;
      setFetched(result.models);
      setModelsState(result.code ?? (result.models.length ? 'idle' : 'empty'));
    } catch {
      if (!ctrl.signal.aborted) setModelsState('network');
    }
  };

  const onSubmit = async (event: FormEvent) => {
    event.preventDefault();
    if (!validate()) return;
    const current = config();
    const verified =
      test.state === 'done' && test.ok && test.signature === signature(current);
    if (!verified && !unverified) {
      const ok = await runTest();
      if (!ok) {
        setUnverified(true);
        return;
      }
    }
    llm.save(current, remember);
    onSaved();
  };

  const forget = () => {
    llm.clear();
    setApiKey('');
    changed();
  };

  const suggestions = [...new Set([...(fetched ?? []), ...(preset?.models ?? [])])];
  const testing = test.state === 'testing';

  const intro =
    reason === 'needed'
      ? 'Ta wersja demo nie ma własnego modelu językowego. Podłącz model, do którego masz dostęp — wystarczy klucz API od dostawcy.'
      : reason === 'error'
        ? 'Sprawdzanie nie powiodło się przez ustawienia modelu. Popraw je i spróbuj ponownie.'
        : status.server_configured
          ? 'Domyślnie używany jest model serwera. Możesz podłączyć własny — wtedy sprawdzanie użyje Twojego klucza.'
          : 'Podłącz model, do którego masz dostęp. Każdy dostawca zgodny z API OpenAI zadziała.';

  return (
    <>
      <p className="modal__text">{intro}</p>
      <form className="modal__form llm-form" onSubmit={onSubmit} noValidate>
        <fieldset className="choice-group">
          <legend className="choice-group__legend">1. Dostawca</legend>
          <div className="llm-providers">
            {presets.map((p) => (
              <label key={p.id} className="llm-provider">
                <input
                  type="radio"
                  name="llm-provider"
                  value={p.id}
                  checked={provider === p.id}
                  onChange={() => choose(p)}
                />
                <span>{p.label}</span>
              </label>
            ))}
          </div>
          {preset && (preset.note || preset.key_url) && (
            <p className="llm-note">
              {preset.note}{' '}
              {preset.key_url && (
                <a href={preset.key_url} target="_blank" rel="noreferrer noopener">
                  {preset.id === 'ollama' ? 'Pobierz Ollamę' : 'Skąd wziąć klucz?'}
                  <span className="sr-only"> (otwiera się w nowej karcie)</span>
                </a>
              )}
            </p>
          )}
        </fieldset>

        <div className="modal__field">
          <label htmlFor={ids.key} className="modal__label">
            2. Klucz API{' '}
            {!preset?.key_required && <span className="modal__optional">(nieobowiązkowy)</span>}
          </label>
          <div className="llm-key">
            <input
              id={ids.key}
              className="llm-input"
              type={showKey ? 'text' : 'password'}
              autoComplete="off"
              spellCheck={false}
              value={apiKey}
              onChange={(e) => {
                setApiKey(e.target.value);
                setMissing((m) => ({ ...m, key: false }));
                changed();
              }}
              aria-invalid={missing.key || undefined}
              aria-describedby={ids.keyHint}
              placeholder="Wklej klucz od dostawcy"
              data-autofocus
            />
            <button
              type="button"
              className="btn-secondary llm-key__toggle"
              onClick={() => setShowKey((v) => !v)}
              aria-pressed={showKey}
            >
              {showKey ? 'Ukryj' : 'Pokaż'}
            </button>
          </div>
          {missing.key && (
            <p className="field-error field-error--flat" role="alert">
              Wklej klucz API.
            </p>
          )}
          <p id={ids.keyHint} className="llm-hint">
            Klucz zostaje w Twojej przeglądarce. Wysyłamy go do naszego serwera tylko razem z
            zapytaniem, a serwer przekazuje go dostawcy. Nie zapisujemy go ani nie logujemy.
          </p>
        </div>

        <div className="modal__field">
          <label htmlFor={ids.model} className="modal__label">
            3. Model
          </label>
          <input
            id={ids.model}
            className="llm-input"
            list={ids.models}
            autoComplete="off"
            spellCheck={false}
            value={model}
            onChange={(e) => {
              setModel(e.target.value);
              setMissing((m) => ({ ...m, model: false }));
              changed();
            }}
            aria-invalid={missing.model || undefined}
            aria-describedby={ids.modelHint}
            placeholder="np. gemini-2.5-flash"
          />
          <datalist id={ids.models}>
            {suggestions.map((name) => (
              <option key={name} value={name} />
            ))}
          </datalist>
          {missing.model && (
            <p className="field-error field-error--flat" role="alert">
              Wpisz albo wybierz nazwę modelu.
            </p>
          )}
          <div className="llm-row">
            <button
              type="button"
              className="btn-link"
              onClick={fetchModels}
              disabled={modelsState === 'loading'}
            >
              {modelsState === 'loading' ? 'Pobieram listę…' : 'Pobierz listę modeli'}
            </button>
            <span className="llm-hint" role="status">
              {modelsState === 'idle' && fetched && `Znaleziono ${fetched.length}. Wybierz z podpowiedzi w polu.`}
              {modelsState === 'empty' && 'Dostawca nie zwrócił listy modeli. Wpisz nazwę ręcznie.'}
              {modelsState !== 'idle' && modelsState !== 'loading' && modelsState !== 'empty' &&
                llmProblem(modelsState, rpm)}
            </span>
          </div>
          <p id={ids.modelHint} className="llm-hint llm-hint--rpm">
            Aplikacja wysyła wiele zapytań w krótkim czasie. Wybierz model z limitem co najmniej{' '}
            <strong>{rpm.min} zapytań na minutę</strong> (najlepiej ok. {rpm.best}). Przy niższym
            limicie sprawdzanie może się nie udać.
          </p>
        </div>

        <details
          className="llm-advanced"
          open={advanced}
          onToggle={(e) => setAdvanced((e.target as HTMLDetailsElement).open)}
        >
          <summary>Ustawienia zaawansowane</summary>
          <div className="modal__field">
            <label htmlFor={ids.url} className="modal__label">
              Adres API (zgodny z OpenAI)
            </label>
            <input
              id={ids.url}
              className="llm-input"
              type="url"
              inputMode="url"
              autoComplete="off"
              spellCheck={false}
              value={baseUrl}
              onChange={(e) => {
                setBaseUrl(e.target.value);
                setMissing((m) => ({ ...m, url: false }));
                setFetched(null);
                changed();
              }}
              aria-invalid={missing.url || undefined}
              placeholder="https://…/v1"
            />
            {missing.url && (
              <p className="field-error field-error--flat" role="alert">
                Podaj adres API.
              </p>
            )}
          </div>
          <div className="modal__field">
            <label htmlFor={ids.effort} className="modal__label">
              Poziom rozumowania
            </label>
            <select
              id={ids.effort}
              className="llm-input"
              value={effort}
              onChange={(e) => {
                setEffort(e.target.value as ReasoningEffort);
                changed();
              }}
            >
              {REASONING.map((r) => (
                <option key={r.value} value={r.value}>
                  {r.label}
                </option>
              ))}
            </select>
          </div>
        </details>

        <label className="choice">
          <input type="checkbox" checked={remember} onChange={(e) => setRemember(e.target.checked)} />
          <span>
            Zapamiętaj na tym urządzeniu
            <span className="llm-hint llm-hint--block">
              Bez zaznaczenia ustawienia znikną po zamknięciu karty.
            </span>
          </span>
        </label>

        <div className="llm-test" role="status" aria-live="polite">
          {testing && <p className="llm-test__line">Sprawdzam połączenie z modelem…</p>}
          {test.state === 'done' && test.ok && (
            <p className="llm-test__line" data-ok="true">
              ✓ Model działa (odpowiedź po {(test.latency / 1000).toFixed(1)} s).
            </p>
          )}
          {test.state === 'done' && !test.ok && (
            <p className="llm-test__line" data-ok="false">
              {llmProblem(test.code ?? '', rpm)}
            </p>
          )}
        </div>

        <div className="modal__actions">
          <button type="submit" className="btn-primary btn-primary--md" disabled={testing}>
            {testing ? 'Sprawdzam…' : unverified ? 'Zapisz mimo to' : 'Zapisz i używaj'}
          </button>
          <button type="button" className="btn-secondary" onClick={runTest} disabled={testing}>
            Testuj połączenie
          </button>
          {llm.config && (
            <button type="button" className="btn-link" onClick={forget}>
              Zapomnij klucz i ustawienia
            </button>
          )}
        </div>
      </form>
    </>
  );
}
