import { createContext, useContext } from 'react';
import type { LlmStatus } from '../api/client.ts';
import type { LlmConfig } from './llmConfig.ts';

/** Dlaczego okno modelu się otworzyło: zmienia nagłówek i opis. */
export type LlmDialogReason = 'manual' | 'needed' | 'error';

export interface LlmState {
  /** `null` do czasu odpowiedzi `GET /api/llm/status`. */
  status: LlmStatus | null;
  /** Czy strona pozwala podłączyć własny model (przycisk w nagłówku). */
  available: boolean;
  config: LlmConfig | null;
  remembered: boolean;
  /** Sprawdzanie nie zadziała: serwer nie ma modelu, a użytkownik nie podał swojego. */
  missing: boolean;
  /** Otwiera okno; `onSaved` wykonuje się po zapisaniu (np. ponowienie sprawdzania). */
  openDialog: (reason?: LlmDialogReason, onSaved?: () => void) => void;
  save: (config: LlmConfig, remember: boolean) => void;
  clear: () => void;
}

export const LlmContext = createContext<LlmState | null>(null);

export function useLlm(): LlmState {
  const llm = useContext(LlmContext);
  if (!llm) throw new Error('useLlm musi być użyty wewnątrz LlmProvider');
  return llm;
}
