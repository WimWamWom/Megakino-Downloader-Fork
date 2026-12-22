from tests import bootstrap  # noqa: F401
import os
import shutil
import subprocess
import tempfile
import types
import unittest
from unittest import mock

from openpyxl import load_workbook

from megakino.src import batch
from megakino.src.report import LAYOUT
from megakino.src.actions import download as dl
from megakino.src.actions.download import DownloadResult
from megakino.src.site import Film
from tests.fakes import FakeClient, FakePopen, Inputs


class BatchTestBase(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)
        self.dl_dir = os.path.join(self.dir, "Filme")
        self.report = os.path.join(self.dir, "report.xlsx")
        self.calls = []
        self.output = []

    def txt(self, content):
        path = os.path.join(self.dir, "liste.txt")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(content)
        return path

    def fake_downloader(self, results=None):
        def downloader(jobs, parallel, resolve, on_result):
            self.calls.append((jobs, parallel))
            for job in jobs:
                result = (results or {}).get(job.key, DownloadResult("success", resolution=(1920, 1080),
                                                                     quality="full_hd"))
                on_result(job, result)
            return True
        return downloader

    def run_batch(self, content, inputs, client=None, downloader=None, resolve=lambda url: "https://stream/x.m3u8"):
        return batch.run_batch(self.txt(content), self.dl_dir, 2, 5, self.report, client=client or FakeClient(),
                               input_fn=inputs, resolve=resolve, downloader=downloader or self.fake_downloader(),
                               out=self.output.append)

    def rows(self):
        sheet = load_workbook(self.report).active
        header = [cell.value for cell in sheet[1]]
        self.assertEqual(header, [h for _, h in LAYOUT])
        self.assertEqual(sheet.freeze_panes, "A2")
        key_of = {h: k for k, h in LAYOUT}
        rows = {}
        for values in sheet.iter_rows(min_row=2, values_only=True):
            row = {key_of[h]: ("" if v is None else str(v)) for h, v in zip(header, values)}
            rows[int(row["line"])] = row
        return rows


class BatchTest(BatchTestBase):
    # scenarios 1, 2, 3, 4, 5 (+ duplicates)
    def test_full_flow_titles_ids_ambiguity_and_duplicates(self):
        inputs = Inputs("2", "3", "y")     # line 1 -> Grinch 2018, 3 parallel, confirm
        code = self.run_batch("Der Grinch\nDer Grinch (2000)\n\nDer Grinch (2018)\ntt0170016\ntt2709692\n", inputs)
        self.assertEqual(code, 0)
        jobs, parallel = self.calls[0]
        self.assertEqual(parallel, 3)
        names = sorted(os.path.basename(os.path.dirname(j.output_file)) for j in jobs)
        self.assertEqual(names, ["Der Grinch (2000) [imdbid-tt0170016]", "Der Grinch (2018) [imdbid-tt2709692]"])
        for job in jobs:
            folder = os.path.basename(os.path.dirname(job.output_file))
            self.assertEqual(os.path.basename(job.output_file), folder + ".mp4")
        rows = self.rows()
        self.assertEqual([rows[n]["download_status"] for n in (1, 2, 4, 5, 6)],
                         ["success", "success", "duplicate", "duplicate", "duplicate"])
        self.assertEqual(rows[1]["match_status"], "chosen")
        self.assertEqual((rows[1]["year"], rows[1]["imdb_id"], rows[1]["megakino_id"]), ("2018", "tt2709692", "705"))
        self.assertEqual((rows[1]["resolution"], rows[1]["quality"]), ("1920x1080", "full_hd"))
        self.assertIn("same film as line 1", rows[4]["error"])
        self.assertIn("Which film is meant", inputs.prompts[0])          # asked before downloading

    def not_found_lines(self):
        with open(batch.not_found_path(self.report), encoding="utf-8") as handle:
            return handle.read().splitlines()

    # scenario 6 (changed: missing films are skipped and listed, the rest is downloaded)
    def test_missing_result_is_skipped_and_listed(self):
        code = self.run_batch("Der Grinch (2000)\nGibt es nicht\tx\nDer Grinch (2018)\n", Inputs("", "y"))
        self.assertEqual(code, 1)                                   # not everything was downloaded
        jobs, _ = self.calls[0]
        self.assertEqual([j.key for j in jobs], [1, 3])
        self.assertEqual(self.not_found_lines(), ["Gibt es nicht\tx"])   # original line, reusable as input
        rows = self.rows()
        self.assertEqual((rows[2]["match_status"], rows[2]["download_status"]), ("not_found", "no_unique_match"))
        self.assertEqual([rows[1]["download_status"], rows[3]["download_status"]], ["success", "success"])
        self.assertTrue(any("line 2" in line for line in self.output))

    # scenario 7
    def test_unsupported_id_is_skipped(self):
        self.assertEqual(self.run_batch("tt0170016\ntmdb:8871\n", Inputs("", "y")), 1)
        self.assertEqual([j.key for j in self.calls[0][0]], [1])
        self.assertEqual(self.rows()[2]["match_status"], "invalid")
        self.assertEqual(self.not_found_lines(), ["tmdb:8871"])

    def test_ambiguity_skipped_with_enter(self):
        self.assertEqual(self.run_batch("Der Grinch (2018)\nDer Grinch\n", Inputs("", "", "y")), 1)
        self.assertEqual([j.key for j in self.calls[0][0]], [1])
        self.assertEqual(self.rows()[2]["match_status"], "skipped")
        self.assertEqual(self.not_found_lines(), ["Der Grinch"])

    def test_nothing_found_downloads_nothing(self):
        self.assertEqual(self.run_batch("Gibt es nicht\nGibt es nicht\nAuch nicht da\n", Inputs()), 1)
        self.assertEqual(self.calls, [])
        self.assertFalse(os.path.exists(self.dl_dir))
        self.assertEqual(self.not_found_lines(), ["Gibt es nicht", "Auch nicht da"])   # identical line once
        self.assertEqual(self.rows()[2]["download_status"], "duplicate")

    def test_not_found_file_name(self):
        self.assertEqual(batch.not_found_path(os.path.join("x", "filme-report-20261221-140000.xlsx")),
                         os.path.join("x", "filme-not-found-20261221-140000.txt"))

    def test_not_confirmed(self):
        self.assertEqual(self.run_batch("Der Grinch (2018)\n", Inputs("", "n")), 1)
        self.assertEqual(self.calls, [])
        self.assertEqual(self.rows()[1]["download_status"], "not_started")

    # scenario 8 + no VOE source + VOE check failing
    def test_without_imdb_without_voe_and_voe_check_error(self):
        def resolve(url):
            raise ValueError("VOE blocked the request")
        code = self.run_batch("Ein Film ohne IMDb\nFilm ohne VOE\n", Inputs("", "y"), resolve=resolve)
        self.assertEqual(code, 1)                                  # one film could not be downloaded
        jobs, _ = self.calls[0]
        self.assertEqual([os.path.basename(j.output_file) for j in jobs],
                         ["Ein Film ohne IMDb (2021) [megakino-4242].mp4"])
        rows = self.rows()
        self.assertEqual(rows[2]["download_status"], "no_voe_source")
        self.assertIn("check failed", rows[1]["voe"])

    def test_same_folder_name_is_never_shared(self):
        twin_a = Film("https://megakino.test/films/1-a.html", "Zwilling", 1, None, year=2001, voe_url="v1")
        twin_b = Film("https://megakino.test/films/2-a.html", "Zwilling", 2, None, year=2001, voe_url="v2")
        client = FakeClient([twin_a, twin_b])
        self.run_batch("megakino:1\nmegakino:2\n", Inputs("", "y"), client=client)
        jobs, _ = self.calls[0]
        self.assertEqual(len({j.output_file.casefold() for j in jobs}), 2)

    def test_sanitize(self):
        self.assertEqual(batch.sanitize_name('Batman v Superman: Dawn of "Justice"?'),
                         "Batman v Superman - Dawn of Justice")
        self.assertEqual(batch.sanitize_name("AC/DC | Live..."), "AC-DC - Live")
        self.assertEqual(batch.sanitize_name("CON"), "_CON")

    # scenario 14 (search phase)
    def test_interrupt_during_search_keeps_report(self):
        client = FakeClient()
        original = client.search

        def search(keyword, *args, **kwargs):
            if "Eiskönigin" in keyword:
                raise KeyboardInterrupt
            return original(keyword, *args, **kwargs)
        client.search = search
        code = self.run_batch("Der Grinch (2000)\ntt2709692\nDie Eiskönigin 2\n", Inputs(), client=client)
        self.assertEqual(code, 130)
        rows = self.rows()
        self.assertEqual(sorted(rows), [1, 2])
        self.assertEqual(rows[1]["imdb_id"], "tt0170016")
        self.assertEqual(rows[1]["download_status"], "cancelled")
        self.assertEqual(self.calls, [])


@unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg not installed")
class BatchWithDownloadEngineTest(BatchTestBase):
    """Run the real download engine (fake yt-dlp process) through run_batch."""

    def setUp(self):
        super().setUp()
        self.sample = os.path.join(self.dir, "sample.mp4")
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=s=1280x720:d=1:r=5",
                        "-c:v", "mpeg4", self.sample], check=True)
        FakePopen.reset()
        fake = types.SimpleNamespace(Popen=FakePopen, PIPE=subprocess.PIPE, STDOUT=subprocess.STDOUT)
        patcher = mock.patch.object(dl, "subprocess", fake)
        patcher.start()
        self.addCleanup(patcher.stop)

    # scenario 14 (download phase) + 12
    def test_interrupt_during_downloads(self):
        links = {"https://voe.sx/e/v2099": f"ok:{self.sample}", "https://voe.sx/e/v705": f"slow:{self.sample}",
                 "https://voe.sx/e/v1101": f"slow:{self.sample}"}
        real_wait = dl.wait
        calls = {"n": 0}

        def interrupting_wait(*args, **kwargs):
            calls["n"] += 1
            if calls["n"] == 3:
                raise KeyboardInterrupt
            return real_wait(*args, **kwargs)

        with mock.patch.object(dl, "wait", interrupting_wait):
            code = batch.run_batch(self.txt("tt0170016\ntt2709692\nDie Eiskönigin 2\n"), self.dl_dir, 1, 5,
                                   self.report, client=FakeClient(), input_fn=Inputs("", "y"),
                                   resolve=links.__getitem__, out=self.output.append)
        self.assertEqual(code, 130)
        rows = self.rows()
        self.assertEqual(rows[1]["download_status"], "success")
        self.assertEqual((rows[1]["resolution"], rows[1]["quality"]), ("1280x720", "below_1080p"))
        self.assertEqual({rows[2]["download_status"], rows[3]["download_status"]}, {"cancelled"})


if __name__ == "__main__":
    unittest.main()


class ReportFileTest(unittest.TestCase):
    def test_xlsx_formatting_and_safety(self):
        from megakino.src.report import Report
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder)
        report = Report(os.path.join(folder, "r.csv"))                 # wrong extension is corrected
        self.assertTrue(report.path.endswith("r.xlsx"))
        report.update(2, input="=HYPERLINK(\"x\")", download_status="failed", error="bad\x07char", year="2000",
                      url="https://megakino.test/films/1-a.html", quality="below_1080p")
        report.update(1, input="Thor\t2011", download_status="success", year=2011)
        self.assertTrue(report.write())
        sheet = load_workbook(report.path).active
        header = [c.value for c in sheet[1]]
        line1, line2 = list(sheet.iter_rows(min_row=2))
        col = {h: i for i, h in enumerate(header)}
        self.assertEqual(line1[col["Line"]].value, 1)                   # sorted by TXT line
        self.assertEqual(line2[col["Input"]].data_type, "s")             # no formula injection
        self.assertEqual(line2[col["Error"]].value, "badchar")
        self.assertEqual(line2[col["Year"]].value, 2000)
        self.assertEqual(line2[col["URL"]].hyperlink.target, "https://megakino.test/films/1-a.html")
        self.assertEqual(line2[col["Status"]].fill.fgColor.rgb[-6:], "FFC7CE")
        self.assertEqual(line1[col["Status"]].fill.fgColor.rgb[-6:], "C6EFCE")
        self.assertEqual(sheet.auto_filter.ref, "A1:Q3")
        self.assertFalse(os.path.exists(os.path.join(folder, "r-tmp.xlsx")))
