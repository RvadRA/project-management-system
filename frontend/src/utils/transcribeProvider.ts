export type TranscribeEngine = 'faster-whisper' | 'tinyasr';

export interface TranscribeProviderStatus {
  name: TranscribeEngine;
  title: string;
  available: boolean;
  error?: string;
}

export const DEFAULT_TRANSCRIBE_ENGINE: TranscribeEngine = 'faster-whisper';

export const TRANSCRIBE_ENGINE_LABEL: Record<TranscribeEngine, string> = {
  'faster-whisper': 'faster-whisper',
  tinyasr: 'TinyASR (ru/en/uz)',
};

export function selectedTranscribeProvider(
  engine: TranscribeEngine,
  providers?: TranscribeProviderStatus[],
): TranscribeProviderStatus | undefined {
  return providers?.find(provider => provider.name === engine);
}

export function isSelectedEngineAvailable(
  engine: TranscribeEngine,
  status: {
    transcribe_available: boolean;
    transcribe_providers?: TranscribeProviderStatus[];
  } | null,
): boolean {
  if (!status) return true;
  const provider = selectedTranscribeProvider(engine, status.transcribe_providers);
  if (provider) return provider.available;
  return status.transcribe_available;
}

export function selectedEngineError(
  engine: TranscribeEngine,
  status: {
    transcribe_available: boolean;
    transcribe_error?: string;
    transcribe_providers?: TranscribeProviderStatus[];
  } | null,
): string {
  if (!status) return '';
  const provider = selectedTranscribeProvider(engine, status.transcribe_providers);
  if (provider) return provider.available ? '' : (provider.error || `${TRANSCRIBE_ENGINE_LABEL[engine]} недоступен.`);
  return status.transcribe_available ? '' : (status.transcribe_error || 'Локальное распознавание недоступно.');
}
