import {
  lazy,
  Suspense,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from 'react';
import { fetchLlmStatus, type LlmStatus } from '../api/client.ts';
import { LlmContext, type LlmDialogReason, type LlmState } from './llm.ts';
import { clearLlmConfig, type LlmConfig, loadLlmConfig, saveLlmConfig } from './llmConfig.ts';

// Okno ładuje się dopiero przy pierwszym otwarciu.
const LlmSettingsDialog = lazy(() => import('../components/LlmSettingsDialog.tsx'));

export function LlmProvider({ children }: { children: ReactNode }) {
  const [status, setStatus] = useState<LlmStatus | null>(null);
  const [{ config, remembered }, setStored] = useState(loadLlmConfig);
  // `session` rośnie przy każdym otwarciu: formularz startuje od zapisanych ustawień.
  const [dialog, setDialog] = useState<{ open: boolean; reason: LlmDialogReason; session: number }>(
    { open: false, reason: 'manual', session: 0 },
  );
  // Po pierwszym otwarciu okno zostaje w drzewie: <dialog> sam oddaje fokus przy zamknięciu.
  const [mounted, setMounted] = useState(false);
  const afterSave = useRef<(() => void) | null>(null);

  useEffect(() => {
    const ctrl = new AbortController();
    fetchLlmStatus(ctrl.signal).then(setStatus, () => {});
    return () => ctrl.abort();
  }, []);

  const openDialog = useCallback((reason: LlmDialogReason = 'manual', onSaved?: () => void) => {
    afterSave.current = onSaved ?? null;
    setMounted(true);
    setDialog((d) => ({ open: true, reason, session: d.session + 1 }));
  }, []);

  const save = useCallback((next: LlmConfig, remember: boolean) => {
    saveLlmConfig(next, remember);
    setStored({ config: next, remembered: remember });
  }, []);

  const clear = useCallback(() => {
    clearLlmConfig();
    setStored({ config: null, remembered: false });
  }, []);

  const close = useCallback(() => {
    afterSave.current = null;
    setDialog((d) => ({ ...d, open: false }));
  }, []);

  const onSaved = useCallback(() => {
    const next = afterSave.current;
    afterSave.current = null;
    setDialog((d) => ({ ...d, open: false }));
    next?.();
  }, []);

  const available = status?.user_config === true;
  const value = useMemo<LlmState>(
    () => ({
      status,
      available,
      config,
      remembered,
      missing: available && !status?.server_configured && !config,
      openDialog,
      save,
      clear,
    }),
    [status, available, config, remembered, openDialog, save, clear],
  );

  return (
    <LlmContext.Provider value={value}>
      {children}
      {available && status && mounted && (
        <Suspense fallback={null}>
          <LlmSettingsDialog
            open={dialog.open}
            session={dialog.session}
            reason={dialog.reason}
            status={status}
            onClose={close}
            onSaved={onSaved}
          />
        </Suspense>
      )}
    </LlmContext.Provider>
  );
}
