"""Database-free unit tests for the local TinyASR speech-recognition provider."""
import ctypes
import io
import json
import struct
import tempfile
import unittest
import wave
from pathlib import Path
from unittest import mock

import numpy as np
from django.test import override_settings

from assistant.providers import tinyasr as provider_module
from assistant.providers.base import ProviderError


def make_wav_bytes(samples=None, rate=16000):
    if samples is None:
        samples = [0, 8000, -8000, 16000, -16000]
    buf = io.BytesIO()
    with wave.open(buf, 'wb') as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(struct.pack('<' + 'h' * len(samples), *samples))
    return buf.getvalue()


class FakeTinyASRLib:
    def __init__(self, chunks=None, load_returns_null=False, err_text=b'bad model', file_returns_null=False):
        self.chunks = list(chunks or [
            json.dumps([{'text': 'Привет', 'start': 0.0, 'end': 0.4}, {'text': 'мир', 'start': 0.4, 'end': 0.8}]).encode('utf-8'),
            json.dumps([{'text': 'тест', 'start': 0.9, 'end': 1.2}]).encode('utf-8'),
        ])
        self.load_returns_null = load_returns_null
        self.err_text = err_text
        self.file_returns_null = file_returns_null
        self.load_calls = []
        self.file_new_calls = []
        self.freed_files = []
        self.freed_models = []

    def tinyasr_load(self, asr_bytes, asr_len, vad_bytes, vad_len, err_buf, err_buf_len):
        self.load_calls.append((asr_bytes, asr_len, vad_bytes, vad_len))
        if self.load_returns_null:
            ctypes.memmove(err_buf, self.err_text, min(len(self.err_text), err_buf_len - 1))
            return None
        return 101

    def tinyasr_free(self, models_ptr):
        self.freed_models.append(models_ptr)

    def tinyasr_file_new(self, models_ptr, pcm_ptr, n_samples, langs_hint, beam):
        samples = np.ctypeslib.as_array(pcm_ptr, shape=(n_samples,)).copy()
        self.file_new_calls.append((models_ptr, samples, n_samples, langs_hint, beam))
        if self.file_returns_null:
            return None
        return 202

    def tinyasr_file_next(self, _file_ptr):
        if self.chunks:
            return self.chunks.pop(0)
        return None

    def tinyasr_file_free(self, file_ptr):
        self.freed_files.append(file_ptr)


class TinyASRProviderTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.model_dir = Path(self.temp_dir.name)
        self.lib_path = self.model_dir / 'tinyasr.dll'
        self.ru_en_path = self.model_dir / 'en-ru-uk.tzf'
        self.uz_path = self.model_dir / 'uz.tzf'
        self.vad_path = self.model_dir / 'silero_vad.onnx'

        self.lib_path.write_bytes(b'lib')
        self.ru_en_path.write_bytes(b'ru-en-model')
        self.uz_path.write_bytes(b'uz-model')
        self.vad_path.write_bytes(b'vad-model')

        self.settings = override_settings(
            TINYASR_ENABLED=True,
            TINYASR_MODEL_DIR=self.model_dir,
            TINYASR_LIB_PATH=str(self.lib_path),
            TINYASR_MODEL_RU_EN_PATH=str(self.ru_en_path),
            TINYASR_MODEL_UZ_PATH=str(self.uz_path),
            TINYASR_VAD_PATH=str(self.vad_path),
            TINYASR_BEAM_SIZE=2,
        )
        self.settings.enable()
        self.provider = provider_module.TinyASRProvider()

    def tearDown(self):
        self.settings.disable()
        self.temp_dir.cleanup()

    def test_disabled_by_default_probe_reports_unavailable(self):
        with override_settings(TINYASR_ENABLED=False):
            status = self.provider.probe()
        self.assertFalse(status['available'])
        self.assertIn('TINYASR_ENABLED', status['error'])

    def test_missing_library_or_vad_reports_actionable_error(self):
        self.lib_path.unlink()
        self.assertFalse(self.provider.probe()['available'])
        self.assertIn('TINYASR_LIB_PATH', self.provider.probe()['error'])

        self.lib_path.write_bytes(b'lib')
        self.vad_path.unlink()
        self.assertFalse(self.provider.probe()['available'])
        self.assertIn('silero_vad.onnx', self.provider.probe()['error'])

    def test_transcribe_ru_uses_ru_en_pack_and_frees_handles(self):
        fake_lib = FakeTinyASRLib()
        with mock.patch.object(self.provider, '_load_library', return_value=fake_lib):
            text = self.provider.transcribe(make_wav_bytes(), language='ru')

        self.assertEqual(text, 'Привет мир тест')
        self.assertEqual(fake_lib.load_calls[0][0], b'ru-en-model')
        self.assertEqual(fake_lib.load_calls[0][2], b'vad-model')
        models_ptr, samples, n_samples, langs_hint, beam = fake_lib.file_new_calls[0]
        self.assertEqual((models_ptr, n_samples, langs_hint, beam), (101, 5, b'ru', 2))
        self.assertEqual(samples.dtype, np.float32)
        self.assertTrue(np.all((samples >= -1.0) & (samples <= 1.0)))
        self.assertEqual(fake_lib.freed_files, [202])
        self.assertEqual(fake_lib.freed_models, [101])

    def test_transcribe_en_and_auto_use_ru_en_pack_with_expected_lang_hint(self):
        fake_lib = FakeTinyASRLib(chunks=[b'[{"text":"hello"}]'])
        with mock.patch.object(self.provider, '_load_library', return_value=fake_lib):
            self.assertEqual(self.provider.transcribe(make_wav_bytes(), language='en'), 'hello')
        self.assertEqual(fake_lib.file_new_calls[0][3], b'en')

        fake_lib_auto = FakeTinyASRLib(chunks=[b'[{"text":"salut"}]'])
        with mock.patch.object(self.provider, '_load_library', return_value=fake_lib_auto):
            self.assertEqual(self.provider.transcribe(make_wav_bytes(), language='auto'), 'salut')
        self.assertEqual(fake_lib_auto.file_new_calls[0][3], b'en,ru')

    def test_transcribe_uz_uses_uz_pack(self):
        fake_lib = FakeTinyASRLib(chunks=[b'[{"text":"Salom"},{"text":"dunyo"}]'])
        with mock.patch.object(self.provider, '_load_library', return_value=fake_lib):
            text = self.provider.transcribe(make_wav_bytes(), language='uz')

        self.assertEqual(text, 'Salom dunyo')
        self.assertEqual(fake_lib.load_calls[0][0], b'uz-model')
        self.assertEqual(fake_lib.file_new_calls[0][3], b'uz-Latn,uz-Cyrl')

    def test_missing_uz_model_reports_clear_error_when_ru_en_exists(self):
        self.uz_path.unlink()
        self.assertTrue(self.provider.can_transcribe())
        with self.assertRaises(ProviderError) as raised:
            self.provider.transcribe(make_wav_bytes(), language='uz')
        self.assertIn('uz.tzf', str(raised.exception))

    def test_invalid_language_is_rejected(self):
        with self.assertRaises(ProviderError) as raised:
            self.provider.transcribe(make_wav_bytes(), language='fr')
        self.assertEqual(raised.exception.kind, 'bad_request')

    def test_load_error_returns_detail_and_releases_lock(self):
        fake_lib = FakeTinyASRLib(load_returns_null=True, err_text=b'incompatible tzf version')
        with mock.patch.object(self.provider, '_load_library', return_value=fake_lib):
            with self.assertRaisesRegex(ProviderError, 'incompatible tzf version'):
                self.provider.transcribe(make_wav_bytes(), language='ru')

        healthy_lib = FakeTinyASRLib(chunks=[b'[{"text":"ok"}]'])
        with mock.patch.object(self.provider, '_load_library', return_value=healthy_lib):
            self.assertEqual(self.provider.transcribe(make_wav_bytes(), language='ru'), 'ok')

    def test_second_inference_is_rejected_while_busy(self):
        self.assertTrue(provider_module._INFERENCE_LOCK.acquire(blocking=False))
        try:
            with self.assertRaises(ProviderError) as raised:
                self.provider.transcribe(make_wav_bytes(), language='ru')
            self.assertEqual(raised.exception.kind, 'unavailable')
        finally:
            provider_module._INFERENCE_LOCK.release()


if __name__ == '__main__':
    unittest.main()
