"""omrpipe.checker: photo jobs get the checker's photo mode, scans the default."""
import json
import os
import tempfile
import unittest

from omrpipe import checker

JPEG = b"\xff\xd8\xff\xe0" + b"\0" * 12
PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 8


def job(d, spec, uploads):
    os.makedirs(os.path.join(d, "in"), exist_ok=True)
    for name, data in uploads.items():
        with open(os.path.join(d, "in", name), "wb") as f:
            f.write(data)
    with open(os.path.join(d, "job.json"), "w", encoding="utf-8") as f:
        json.dump(spec, f)


def pages(*ups):
    return [{"page": i + 1, "takes": [{"take": 1, "upload": u}]} for i, u in enumerate(ups)]


class CheckerArgs(unittest.TestCase):
    def test_jpeg_uploads_are_photos(self):
        with tempfile.TemporaryDirectory() as d:
            job(d, {"pages": pages("in/p001-t1.jpg", "in/p002-t1.jpg")},
                {"p001-t1.jpg": JPEG, "p002-t1.jpg": JPEG})
            self.assertEqual(checker.task_args(d, 4)[-3:], ["--photo", "--model", checker.PHOTO_MODEL])

    def test_mixed_or_png_is_scan(self):
        with tempfile.TemporaryDirectory() as d:
            job(d, {"pages": pages("in/p001-t1.jpg", "in/p002-t1.png")},
                {"p001-t1.jpg": JPEG, "p002-t1.png": PNG})
            self.assertEqual(checker.task_args(d, 4),
                             ["--threads", "4", "--manifest", "{}", "--out", "out/check.json"])

    def test_work_job_names_png_but_file_is_jpeg(self):
        with tempfile.TemporaryDirectory() as d:
            job(d, {"pages": pages("in/p001-t1.png")}, {"p001-t1.jpg": JPEG})
            self.assertTrue(checker.is_photo(d))

    def test_job_json_input_decides(self):
        with tempfile.TemporaryDirectory() as d:
            job(d, {"input": "scan", "pages": pages("in/p001-t1.jpg")}, {"p001-t1.jpg": JPEG})
            self.assertFalse(checker.is_photo(d))
            job(d, {"input": "photo", "pages": []}, {})
            self.assertTrue(checker.is_photo(d))

    def test_no_job_is_scan(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertFalse(checker.is_photo(d))


if __name__ == "__main__":
    unittest.main()
