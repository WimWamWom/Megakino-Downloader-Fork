from tests import bootstrap  # noqa: F401
import os
import shutil
import subprocess
import tempfile
import types
import unittest
from unittest import mock

from megakino.src.actions import download as dl
from megakino.src.actions.download import DownloadJob, ProgressBoard, download_batch
from megakino.src.actions.quality import classify, probe_resolution
from tests.fakes import FakePopen

HAVE_FFMPEG = shutil.which("ffmpeg") and shutil.which("ffprobe")


def make_video(path, size):
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"color=c=black:s={size}:d=1:r=5",
                    "-c:v", "mpeg4", path], check=True)


@unittest.skipUnless(HAVE_FFMPEG, "ffmpeg/ffprobe not installed")
class DownloadTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.samples = tempfile.mkdtemp()
        cls.hd = os.path.join(cls.samples, "hd.mp4")
        cls.sd = os.path.join(cls.samples, "sd.mp4")
        cls.scope = os.path.join(cls.samples, "scope.mp4")
        cls.broken = os.path.join(cls.samples, "broken.mp4")
        make_video(cls.hd, "1920x1080")
        make_video(cls.sd, "1280x720")
        make_video(cls.scope, "1920x800")
        with open(cls.broken, "w") as handle:
            handle.write("not a video")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.samples)

    def setUp(self):
        self.out = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.out)
        FakePopen.reset()
        fake_subprocess = types.SimpleNamespace(Popen=FakePopen, PIPE=subprocess.PIPE, STDOUT=subprocess.STDOUT,
                                                run=subprocess.run)
        patcher = mock.patch.object(dl, "subprocess", fake_subprocess)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.results = {}

    def job(self, key, voe):
        name = f"Film {key}"
        return DownloadJob(key, name, voe, os.path.join(self.out, name, name + ".mp4"))

    def run_jobs(self, jobs, parallel, links):
        def resolve(voe_url):
            link = links[voe_url]
            if isinstance(link, Exception):
                raise link
            return link
        board = ProgressBoard(len(jobs), stream=open(os.devnull, "w"))
        self.addCleanup(board.stream.close)
        return download_batch(jobs, parallel, resolve, lambda job, res: self.results.__setitem__(job.key, res), board)

    # scenarios 12 / 13: quality check on real files
    def test_quality_check(self):
        self.assertEqual(probe_resolution(self.hd)[0], (1920, 1080))
        self.assertEqual(classify(probe_resolution(self.hd)[0]), "full_hd")
        self.assertEqual(classify(probe_resolution(self.sd)[0]), "below_1080p")
        self.assertEqual(classify(probe_resolution(self.scope)[0]), "full_hd")      # cropped 1080p
        resolution, error = probe_resolution(self.broken)
        self.assertIsNone(resolution)
        self.assertEqual(classify(resolution), "unknown")
        self.assertTrue(error)

    def test_ffprobe_missing_gives_unknown(self):
        with mock.patch.object(subprocess, "run", side_effect=FileNotFoundError):
            resolution, error = probe_resolution(self.hd)
        self.assertEqual((resolution, classify(resolution)), (None, "unknown"))
        self.assertIn("ffprobe not found", error)

    # scenarios 9, 10, 11, 12, 13
    def test_parallel_downloads_with_single_failures(self):
        links = {"v1": f"slow:{self.hd}", "v2": "fail", "v3": f"slow:{self.sd}", "v4": ValueError("blocked"),
                 "v5": f"slow:{self.broken}", "v6": "nofile", "v7": f"slow:{self.hd}"}
        jobs = [self.job(i, f"v{i}") for i in range(1, 8)]
        self.assertTrue(self.run_jobs(jobs, 3, links))
        status = {k: r.status for k, r in self.results.items()}
        self.assertEqual(status, {1: "success", 2: "failed", 3: "success", 4: "failed", 5: "success",
                                  6: "failed", 7: "success"})
        self.assertLessEqual(FakePopen.max_running, 3)
        self.assertGreaterEqual(FakePopen.max_running, 2)          # really parallel
        self.assertEqual(len(FakePopen.started), 6)                # each job at most once, v4 never started
        self.assertEqual(self.results[1].quality, "full_hd")
        self.assertEqual((self.results[3].quality, self.results[3].resolution), ("below_1080p", (1280, 720)))
        self.assertEqual(self.results[5].quality, "unknown")
        self.assertIn("exit code 1", self.results[2].error)
        self.assertIn("HTTP Error 403", self.results[2].error)
        self.assertIn("partial files kept", self.results[2].error)
        self.assertIn("VOE: blocked", self.results[4].error)
        self.assertIn("missing or empty", self.results[6].error)

    def test_parallel_limit_one(self):
        links = {f"v{i}": f"slow:{self.sd}" for i in range(1, 4)}
        self.run_jobs([self.job(i, f"v{i}") for i in range(1, 4)], 1, links)
        self.assertEqual(FakePopen.max_running, 1)

    def test_existing_file_is_not_overwritten(self):
        job = self.job(1, "v1")
        os.makedirs(os.path.dirname(job.output_file))
        shutil.copyfile(self.sd, job.output_file)
        before = os.path.getmtime(job.output_file)
        self.run_jobs([job], 2, {"v1": f"ok:{self.hd}"})
        self.assertEqual(self.results[1].status, "already_exists")
        self.assertEqual(self.results[1].quality, "below_1080p")
        self.assertEqual(os.path.getmtime(job.output_file), before)
        self.assertEqual(FakePopen.started, [])

    def test_percent_in_title_is_escaped_for_yt_dlp(self):
        job = DownloadJob(1, "100% Wolf", "v1", os.path.join(self.out, "100% Wolf", "100% Wolf.mp4"))
        self.run_jobs([job], 1, {"v1": f"ok:{self.hd}"})
        self.assertEqual(self.results[1].status, "success")
        self.assertTrue(os.path.isfile(job.output_file))

    # scenario 14: abort while downloading
    def test_interrupt_cancels_and_reports_everything(self):
        links = {"v1": f"ok:{self.hd}", "v2": f"slow:{self.hd}", "v3": f"slow:{self.hd}", "v4": f"slow:{self.hd}"}
        real_wait = dl.wait
        calls = {"n": 0}

        def interrupting_wait(*args, **kwargs):
            calls["n"] += 1
            if calls["n"] == 3:
                raise KeyboardInterrupt
            return real_wait(*args, **kwargs)

        with mock.patch.object(dl, "wait", interrupting_wait):
            completed = self.run_jobs([self.job(i, f"v{i}") for i in range(1, 5)], 2, links)
        self.assertFalse(completed)
        self.assertEqual(set(self.results), {1, 2, 3, 4})
        self.assertEqual(self.results[1].status, "success")
        self.assertEqual({self.results[k].status for k in (2, 3, 4)}, {"cancelled"})
        self.assertEqual(self.results[4].error, "not started")


if __name__ == "__main__":
    unittest.main()


@unittest.skipUnless(HAVE_FFMPEG, "ffmpeg/ffprobe not installed")
class InteractiveDownloadTest(unittest.TestCase):
    def test_progress_line_fits_narrow_window(self):
        import contextlib
        import io
        out = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, out)
        sample = os.path.join(out, "s.mp4")
        make_video(sample, "320x240")
        fake = types.SimpleNamespace(Popen=FakePopen, PIPE=subprocess.PIPE, STDOUT=subprocess.STDOUT)
        title = "Drachenzähmen leicht gemacht (2010) [imdbid-tt0892769]"
        buffer = io.StringIO()
        with mock.patch.object(dl, "subprocess", fake), \
                mock.patch.object(dl.shutil, "get_terminal_size", return_value=os.terminal_size((40, 20))), \
                contextlib.redirect_stdout(buffer):
            dl.download([f"ok:{sample}", "fail"], [title, "Kaputt"], out)
        text = buffer.getvalue()
        progress = [part for line in text.split("\n") for part in line.split("\r") if part.startswith("[download]")]
        self.assertTrue(progress)
        self.assertTrue(all(len(part) <= 39 for part in progress))      # never wider than the window
        self.assertTrue(os.path.isfile(os.path.join(out, title, title + ".mp4")))
        self.assertIn("Failed: Kaputt (yt-dlp exit code 1: ERROR:", text)
        self.assertIn("1 of 2 downloads failed", text)
