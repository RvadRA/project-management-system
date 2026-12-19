"""Local CPU speech recognition provider using TinyASR's C API (ctypes).

Repository: https://github.com/dkaraush/tinyasr
Models:     https://huggingface.co/TelegramMessenger/TinyASR

Expected C ABI (from include/tinyasr.h):
    tinyasr_models *tinyasr_load(const uint8_t *asr, size_t asr_len,
                                 const uint8_t *vad, size_t vad_len,
                                 char *err, size_t err_len);
    void tinyasr_free(tinyasr_models *m);
    tinyasr_file *tinyasr_file_new(const tinyasr_models *m, const float *pcm,
                                   size_t n, const char *langs, uint32_t beam);
    const char *tinyasr_file_next(const tinyasr_file *f);
    void tinyasr_file_free(tinyasr_file *f);
"""
import ctypes
import gc
import io
import json
import logging
import sys
import threading
import wave
from pathlib import Path

import numpy as np
from django.conf import settings

from .base import Provider, ProviderError

logger = logging.getLogger('ai')
_INFERENCE_LOCK = threading.Lock()
SUPPORTED_LANGUAGES = frozenset(('auto', 'en', 'ru', 'uz'))
_ERR_BUF_LEN = 512


def _default_lib_filename() -> str:
    if sys.platform == 'win32':
        return 'tinyasr.dll'
    if sys.platform == 'darwin':
        return 'libtinyasr.dylib'
    return 'libtinyasr.so'


def _resolve_path(configured: str, default_name: str) -> Path:
    if configured:
        return Path(configured).expanduser()
    return Path(settings.TINYASR_MODEL_DIR).expanduser() / default_name


def _wav_to_float32_pcm(wav_bytes: bytes) -> np.ndarray:
    """Decode validated 16 kHz mono 16-bit PCM WAV bytes into float32 in [-1.0, 1.0]."""
    try:
        with wave.open(io.BytesIO(wav_bytes), 'rb') as wav_file:
            raw_pcm = wav_file.readframes(wav_file.getnframes())
    except (wave.Error, EOFError) as exc:
        raise ProviderError('bad_request', 'ожидается корректный WAV: 16 кГц, моно, 16 бит') from exc
    if not raw_pcm:
        return np.empty(0, dtype=np.float32)
    usable = len(raw_pcm) - (len(raw_pcm) % 2)
    if usable <= 0:
        return np.empty(0, dtype=np.float32)
    samples = np.frombuffer(raw_pcm[:usable], dtype='<i2').astype(np.float32) / 32768.0
    return np.clip(samples, -1.0, 1.0)


def _extract_words_text(raw_json: bytes) -> str:
    """Parse a JSON array of {'text', 'start', 'end'} word objects returned by tinyasr_file_next."""
    decoded = raw_json.decode('utf-8', errors='replace').strip()
    if not decoded:
        return ''
    try:
        items = json.loads(decoded)
    except json.JSONDecodeError as exc:
        raise ProviderError('unavailable', 'TinyASR вернул некорректный формат результата') from exc
    if not isinstance(items, list):
        return ''
    parts = []
    for item in items:
        if isinstance(item, dict):
            word = str(item.get('text') or '').strip()
            if word:
                parts.append(word)
        elif isinstance(item, str) and item.strip():
            parts.append(item.strip())
    return ' '.join(parts)


def _bind_library(lib):
    """Configure ctypes signatures for the TinyASR C API."""
    lib.tinyasr_load.argtypes = [
        ctypes.c_char_p,
        ctypes.c_size_t,
        ctypes.c_char_p,
        ctypes.c_size_t,
        ctypes.c_char_p,
        ctypes.c_size_t,
    ]
    lib.tinyasr_load.restype = ctypes.c_void_p

    lib.tinyasr_free.argtypes = [ctypes.c_void_p]
    lib.tinyasr_free.restype = None

    lib.tinyasr_file_new.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_float),
        ctypes.c_size_t,
        ctypes.c_char_p,
        ctypes.c_uint32,
    ]
    lib.tinyasr_file_new.restype = ctypes.c_void_p

    lib.tinyasr_file_next.argtypes = [ctypes.c_void_p]
    lib.tinyasr_file_next.restype = ctypes.c_char_p

    lib.tinyasr_file_free.argtypes = [ctypes.c_void_p]
    lib.tinyasr_file_free.restype = None
    return lib


class TinyASRProvider(Provider):
    name = 'tinyasr'

    @property
    def title(self):
        return 'TinyASR · ru/en/uz'

    def _lib_path(self) -> Path:
        return _resolve_path(settings.TINYASR_LIB_PATH, _default_lib_filename())

    def _ru_en_model_path(self) -> Path:
        return _resolve_path(settings.TINYASR_MODEL_RU_EN_PATH, 'en-ru-uk.tzf')

    def _uz_model_path(self) -> Path:
        return _resolve_path(settings.TINYASR_MODEL_UZ_PATH, 'uz.tzf')

    def _vad_path(self) -> Path:
        return _resolve_path(settings.TINYASR_VAD_PATH, 'silero_vad.onnx')

    def _model_for_language(self, language: str):
        """Return (model_path, langs_hint) for the requested language."""
        if language == 'uz':
            return self._uz_model_path(), b'uz-Latn,uz-Cyrl'
        if language == 'auto':
            # Restrict en-ru-uk.tzf auto-detection to en/ru so it stays aligned with the UI languages.
            return self._ru_en_model_path(), b'en,ru'
        return self._ru_en_model_path(), language.encode('ascii')

    def _available_packs(self):
        packs = []
        if self._ru_en_model_path().is_file():
            packs.append('ru/en')
        if self._uz_model_path().is_file():
            packs.append('uz')
        return packs

    def _availability_error(self) -> str:
        if not settings.TINYASR_ENABLED:
            return 'включите TINYASR_ENABLED'
        lib_path = self._lib_path()
        if not lib_path.is_file():
            return (
                f'библиотека TinyASR не найдена ({lib_path.name}); '
                'соберите c-api и задайте TINYASR_LIB_PATH или TINYASR_MODEL_DIR'
            )
        vad_path = self._vad_path()
        if not vad_path.is_file():
            return f'файл {vad_path.name} не найден; проверьте TINYASR_VAD_PATH или TINYASR_MODEL_DIR'
        if not self._available_packs():
            return (
                'не найдены модели TinyASR (en-ru-uk.tzf и/или uz.tzf); '
                'проверьте TINYASR_MODEL_DIR'
            )
        return ''

    def can_transcribe(self) -> bool:
        return not self._availability_error()

    def setup_hint(self) -> str:
        error = self._availability_error()
        if error:
            return error
        packs = self._available_packs()
        if packs == ['ru/en']:
            return 'готовы языки ru/en (для узбекского добавьте uz.tzf)'
        if packs == ['uz']:
            return 'готов язык uz (для русского и английского добавьте en-ru-uk.tzf)'
        return 'готовы языки ru/en/uz (для uz выберите «Узбекский»)'

    def probe(self):
        error = self._availability_error()
        return {'available': not error, 'error': error}

    def _load_library(self):
        try:
            raw_lib = ctypes.CDLL(str(self._lib_path()))
            return _bind_library(raw_lib)
        except (OSError, AttributeError) as exc:
            logger.warning('Failed to load TinyASR library: %s', type(exc).__name__)
            raise ProviderError(
                'unavailable',
                'не удалось загрузить библиотеку TinyASR; проверьте сборку c-api и TINYASR_LIB_PATH',
            ) from exc

    def transcribe(self, wav_bytes: bytes, language='ru') -> str:
        if language not in SUPPORTED_LANGUAGES:
            raise ProviderError('bad_request', 'выберите русский, английский, узбекский или автоопределение')
        if not self.can_transcribe():
            raise ProviderError('unavailable', self._availability_error())
        model_path, langs_hint = self._model_for_language(language)
        if not model_path.is_file():
            raise ProviderError(
                'unavailable',
                f'модель TinyASR «{model_path.name}» для языка «{language}» не найдена; '
                'проверьте TINYASR_MODEL_DIR',
            )
        if not _INFERENCE_LOCK.acquire(blocking=False):
            raise ProviderError('unavailable', 'другая запись TinyASR уже распознаётся')

        lib = None
        models_ptr = None
        file_ptr = None
        try:
            samples = _wav_to_float32_pcm(wav_bytes)
            if samples.size == 0:
                return ''
            lib = self._load_library()
            asr_bytes = model_path.read_bytes()
            vad_bytes = self._vad_path().read_bytes()
            err_buf = ctypes.create_string_buffer(_ERR_BUF_LEN)
            models_ptr = lib.tinyasr_load(
                asr_bytes,
                len(asr_bytes),
                vad_bytes,
                len(vad_bytes),
                err_buf,
                _ERR_BUF_LEN,
            )
            if not models_ptr:
                detail = err_buf.value.decode('utf-8', errors='replace').strip()
                raise ProviderError(
                    'unavailable',
                    detail or f'не удалось загрузить модель TinyASR «{model_path.name}»',
                )
            contiguous = np.ascontiguousarray(samples, dtype=np.float32)
            pcm_ptr = contiguous.ctypes.data_as(ctypes.POINTER(ctypes.c_float))
            file_ptr = lib.tinyasr_file_new(
                models_ptr,
                pcm_ptr,
                int(contiguous.size),
                langs_hint,
                int(settings.TINYASR_BEAM_SIZE),
            )
            if not file_ptr:
                raise ProviderError('unavailable', 'TinyASR не смог создать сессию распознавания')

            chunks = []
            while True:
                raw_chunk = lib.tinyasr_file_next(file_ptr)
                if not raw_chunk:
                    break
                text = _extract_words_text(raw_chunk)
                if text:
                    chunks.append(text)
            return ' '.join(chunks)
        except ProviderError:
            raise
        except (OSError, RuntimeError, ValueError) as exc:
            logger.warning('TinyASR recognition failed: %s', type(exc).__name__)
            raise ProviderError(
                'unavailable',
                'не удалось распознать запись через TinyASR; проверьте модели и библиотеку',
            ) from exc
        finally:
            if lib is not None and file_ptr:
                lib.tinyasr_file_free(file_ptr)
            if lib is not None and models_ptr:
                lib.tinyasr_free(models_ptr)
            gc.collect()
            _INFERENCE_LOCK.release()
