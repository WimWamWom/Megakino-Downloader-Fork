import argparse
import pathlib

DEFAULT_DOWNLOAD_PATH = pathlib.Path.home() / "Downloads"

parser = argparse.ArgumentParser(
    description="Megakino Downloader Arguments"
)

parser.add_argument(
    "--path",
    type=str,
    default=DEFAULT_DOWNLOAD_PATH,
    help="Pick a folder were to save your movies/series"
)

parser.add_argument(
    "--txt",
    type=str,
    default=None,
    help="Batch mode: TXT file with one movie title or ID per line"
)

parser.add_argument(
    "--parallel",
    type=int,
    default=None,
    help="Batch mode: default number of parallel downloads (default: 2)"
)

parser.add_argument(
    "--max-parallel",
    type=int,
    default=5,
    help="Batch mode: maximum allowed parallel downloads (default: 5)"
)

parser.add_argument(
    "--report",
    type=str,
    default=None,
    help="Batch mode: path of the Excel report (.xlsx, default: next to the TXT file)"
)

args = parser.parse_args()
if args.max_parallel < 1:
    parser.error("--max-parallel must be at least 1")
if args.parallel is None:
    args.parallel = min(2, args.max_parallel)
if not 1 <= args.parallel <= args.max_parallel:
    parser.error(f"--parallel must be between 1 and --max-parallel ({args.max_parallel})")
