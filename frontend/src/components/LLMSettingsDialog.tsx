import { useState, type FormEvent } from 'react';
import { testLLMConnection, type LLMConfig } from '../api/client.ts';
import { useChecker } from '../lib/checker.ts';
import Modal from './Modal.tsx';

type TestState = 'idle' | 'testing' | 'success' | 'error';

export default function LLMSettingsDialog() {
  const {
    llmConfig,
    llmSettingsOpen,
    closeLlmSettings,
    saveLlmConfig,
  } = useChecker();
  const canClose = Boolean(llmConfig);
  const [testing, setTesting] = useState(false);

  return (
    <Modal
      open={llmSettingsOpen}
      onClose={closeLlmSettings}
      title="Połącz własny model AI"
      icon="AI"
      tone="info"
      busy={testing}
      closeable={canClose}
      wide
    >
      {llmSettingsOpen && (
        <LLMSettingsForm
          initialConfig={llmConfig}
          canClose={canClose}
          onSave={saveLlmConfig}
          onClose={closeLlmSettings}
          onTestingChange={setTesting}
        />
      )}
    </Modal>
  );
}

function LLMSettingsForm({
  initialConfig,
  canClose,
  onSave,
  onClose,
  onTestingChange,
}: {
  initialConfig: LLMConfig | null;
  canClose: boolean;
  onSave: (config: LLMConfig) => void;
  onClose: () => void;
  onTestingChange: (testing: boolean) => void;
}) {
  const [config, setConfig] = useState<LLMConfig>(
    initialConfig ?? { model: '', base_url: '', api_key: '' },
  );
  const [testState, setTestState] = useState<TestState>('idle');

  const update = (field: keyof LLMConfig, value: string) => {
    setConfig((current) => ({ ...current, [field]: value }));
    setTestState('idle');
  };

  const testConnection = async () => {
    setTestState('testing');
    onTestingChange(true);
    try {
      await testLLMConnection(config);
      setTestState('success');
    } catch {
      setTestState('error');
    } finally {
      onTestingChange(false);
    }
  };

  const save = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    onSave({
      model: config.model.trim(),
      base_url: config.base_url.trim(),
      api_key: config.api_key.trim(),
    });
  };

  return (
    <>
      <p className="modal__text">
        To wersja demonstracyjna. Aby sprawdzać wiadomości, podaj dane do własnego dostawcy AI.
      </p>
      <p className="note">
        Ustawienia są używane tylko w tej karcie i nie zapisujemy ich w przeglądarce ani bazie
        aplikacji. Wysyłamy je do naszego serwera i wskazanego dostawcy AI wyłącznie po to, by
        wykonać test lub sprawdzenie. Dostawca może przetwarzać dane zgodnie ze swoją polityką.
      </p>

      <form className="modal__form" onSubmit={save}>
        <div className="modal__field">
          <label className="modal__label" htmlFor="llm-model">
            Nazwa modelu
          </label>
          <input
            id="llm-model"
            className="llm-input"
            value={config.model}
            onChange={(event) => update('model', event.target.value)}
            placeholder="np. gemma4"
            autoComplete="off"
            required
            disabled={testState === 'testing'}
          />
        </div>
        <div className="modal__field">
          <label className="modal__label" htmlFor="llm-base-url">
            Adres usługi AI
          </label>
          <p className="note note--muted">
            Wklej publiczny adres HTTPS podany przez dostawcę modelu.
          </p>
          <input
            id="llm-base-url"
            className="llm-input"
            type="url"
            value={config.base_url}
            onChange={(event) => update('base_url', event.target.value)}
            placeholder="https://twoj-dostawca.example/v1"
            autoComplete="off"
            required
            disabled={testState === 'testing'}
          />
        </div>
        <div className="modal__field">
          <label className="modal__label" htmlFor="llm-api-key">
            Klucz API
          </label>
          <input
            id="llm-api-key"
            className="llm-input"
            type="password"
            value={config.api_key}
            onChange={(event) => update('api_key', event.target.value)}
            autoComplete="off"
            required
            disabled={testState === 'testing'}
          />
        </div>

        {testState === 'success' && (
          <p className="llm-status" role="status">
            Połączenie działa. Możesz kontynuować.
          </p>
        )}
        {testState === 'error' && (
          <p className="field-error field-error--flat" role="alert">
            Nie udało się połączyć. Sprawdź adres, nazwę modelu i klucz API.
          </p>
        )}

        <div className="modal__actions">
          <button
            type="button"
            className="btn-secondary"
            onClick={testConnection}
            disabled={
              testState === 'testing' ||
              !config.model.trim() ||
              !config.base_url.trim() ||
              !config.api_key.trim()
            }
          >
            {testState === 'testing' ? 'Sprawdzam połączenie…' : 'Przetestuj połączenie'}
          </button>
          <button
            type="submit"
            className="btn-primary btn-primary--md"
            disabled={testState === 'testing'}
            data-autofocus={!canClose}
          >
            Ustaw i kontynuuj
          </button>
          {canClose && (
            <button type="button" className="btn-secondary" onClick={onClose}>
              Anuluj
            </button>
          )}
        </div>
      </form>
    </>
  );
}
