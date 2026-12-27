"""Offline OCR lifecycle checks. Exercise actual asyncio loops without a game or screen."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
import gc
import sys
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import weakref

import ocr_runtime as ocr


class ReaderLifetime(unittest.TestCase):
    def setUp(self):
        self.created, self.closed, self.bitmaps = [], [], []
        self.failures = 0
        case = self

        class Engine:
            @classmethod
            def try_create_from_language(cls, language):
                case.assertEqual(language, 'zh-Hans-CN')
                case.created.append(threading.get_ident())
                return cls()

            async def recognize_async(self, bitmap):
                await asyncio.sleep(0)
                if case.failures:
                    case.failures -= 1
                    raise RuntimeError('offline OCR failure')
                return bitmap.image

        class Bitmap:
            def __init__(self, image):
                self.image = image

            def close(self):
                case.bitmaps.append(threading.get_ident())

        class Runner(asyncio.Runner):
            def close(self):
                case.closed.append(threading.get_ident())
                super().close()

        self.enterContext(patch.dict(sys.modules, {
            'winrt.windows.media.ocr': SimpleNamespace(OcrEngine=Engine),
            'winrt.windows.globalization': SimpleNamespace(Language=str),
        }))
        self.enterContext(patch.object(ocr, '_bitmap', Bitmap))
        self.enterContext(patch.object(ocr, '_local', threading.local()))
        self.enterContext(patch.object(ocr.asyncio, 'Runner', Runner))
        # Run main-thread cleanup before restoring the module's actual local.
        self.addCleanup(ocr._close_current)

    def test_repeated_short_workers_release_reader_runner_loop_and_engine(self):
        def read():
            self.assertEqual(ocr.recognize('one'), 'one')
            first = ocr._local.reader
            self.assertEqual(ocr.recognize('two'), 'two')
            self.assertIs(first, ocr._local.reader)
            return [weakref.ref(obj) for obj in (first, first.engine, first.runner, first.runner.get_loop())]
        for n in range(1, 4):
            with ThreadPoolExecutor(max_workers=1) as pool:
                refs = pool.submit(read).result(timeout=5)
                self.assertTrue(all(ref() is not None for ref in refs))
            gc.collect()
            self.assertEqual(len(self.created), n)
            self.assertEqual(self.closed, self.created)
            self.assertTrue(all(ref() is None for ref in refs))
        self.assertEqual(len(self.bitmaps), 6)

    def test_retained_failed_future_cannot_keep_reader_running(self):
        self.failures = 1
        with ThreadPoolExecutor(max_workers=1) as pool:
            failed = pool.submit(ocr.recognize, 'failure')
            self.assertIsInstance(failed.exception(timeout=5), RuntimeError)
            reader = pool.submit(lambda: ocr._local.reader).result(timeout=5)
        # Even if a polling thread keeps the traceback and reader until later.
        self.assertIsInstance(failed.exception(), RuntimeError)
        self.assertEqual(self.closed, self.created)
        self.assertIsNone(reader.runner)
        self.assertIsNone(reader.engine)
        self.assertEqual(self.bitmaps, self.created)

    def test_foreign_close_does_not_touch_live_worker(self):
        with ThreadPoolExecutor(max_workers=1) as pool:
            self.assertEqual(pool.submit(ocr.recognize, 'a').result(timeout=5), 'a')
            reader = pool.submit(lambda: ocr._local.reader).result(timeout=5)
            reader.close()
            self.assertFalse(self.closed)
            self.assertEqual(pool.submit(ocr.recognize, 'b').result(timeout=5), 'b')
            self.assertEqual(len(self.created), 1)
        self.assertEqual(self.closed, self.created)

    def test_main_cleanup_is_idempotent_and_does_not_close_other_worker(self):
        with ThreadPoolExecutor(max_workers=1) as pool:
            self.assertEqual(pool.submit(ocr.recognize, 'worker').result(timeout=5), 'worker')
            self.assertEqual(ocr.recognize('main'), 'main')
            main = ocr._local.reader
            ocr._close_current()
            ocr._close_current()
            main.close()
            self.assertEqual(self.closed, [threading.get_ident()])
            self.assertIsNone(getattr(ocr._local, 'reader', None))
            self.assertEqual(pool.submit(ocr.recognize, 'again').result(timeout=5), 'again')
            self.assertEqual(len(self.created), 2)
        self.assertEqual(self.closed, self.created[::-1])

    def test_failed_warmup_releases_then_first_read_rebuilds_once(self):
        self.failures = 1
        with self.assertRaisesRegex(RuntimeError, 'offline OCR failure'):
            ocr.warm_up()
        self.assertIsNone(getattr(ocr._local, 'reader', None))
        self.assertEqual(len(self.closed), 1)
        self.assertEqual(ocr.recognize('first'), 'first')
        ocr.warm_up()
        self.assertEqual(ocr.recognize('second'), 'second')
        self.assertEqual(len(self.created), 2)
        self.assertEqual(len(self.bitmaps), 3)
        ocr._close_current()
        self.assertEqual(self.closed, self.created)


if __name__ == '__main__':
    unittest.main()
