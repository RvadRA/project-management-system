import { describe, expect, it } from 'vitest';
import {
  DEFAULT_TRANSCRIBE_ENGINE,
  isSelectedEngineAvailable,
  selectedEngineError,
} from './transcribeProvider';

describe('transcribe provider selection helpers', () => {
  const status = {
    transcribe_available: true,
    transcribe_error: 'fallback error',
    transcribe_providers: [
      { name: 'faster-whisper' as const, title: 'faster-whisper', available: true, error: '' },
      { name: 'tinyasr' as const, title: 'TinyASR · ru/en/uz', available: false, error: 'включите TINYASR_ENABLED' },
    ],
  };

  it('keeps faster-whisper as the default engine', () => {
    expect(DEFAULT_TRANSCRIBE_ENGINE).toBe('faster-whisper');
  });

  it('checks availability per selected engine', () => {
    expect(isSelectedEngineAvailable('faster-whisper', status)).toBe(true);
    expect(isSelectedEngineAvailable('tinyasr', status)).toBe(false);
    expect(isSelectedEngineAvailable('tinyasr', null)).toBe(true);
  });

  it('returns engine-specific errors when unavailable', () => {
    expect(selectedEngineError('faster-whisper', status)).toBe('');
    expect(selectedEngineError('tinyasr', status)).toBe('включите TINYASR_ENABLED');
  });

  it('falls back to legacy aggregate fields when transcribe_providers is omitted', () => {
    const legacy = { transcribe_available: false, transcribe_error: 'no stt' };
    expect(isSelectedEngineAvailable('tinyasr', legacy)).toBe(false);
    expect(selectedEngineError('tinyasr', legacy)).toBe('no stt');
  });
});
