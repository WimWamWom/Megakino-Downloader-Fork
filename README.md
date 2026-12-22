# Megakino Downloader

## Description
I created this tool to download and watch several movies or series from megakino.video!
This tool can download your favorite movies and series directly and you can also watch them with your friends
with Syncplay! 

## Instruction
Just run this command to install the tool!
(Make sure you have python installed!)
```shell
pip install megakino
```
To start the menu:
```shell
megakino
```
Optionally specify a default download path:
```shell
megakino --path "E:\Videos"
```

## Usage

### Search
- Start the program and enter a search term
- Use **Arrow keys** to navigate, **Space** to select/deselect titles, **Enter** to confirm
- Multiple titles can be selected at once
- After confirming, you will be asked if you want to run another search — repeat as many times as needed before starting the download

### Episode/Movie selection (npyscreen menu)
- **Action**: Choose between Watch, Download or Syncplay
- Streams are always taken from **VOE** (the Megakino provider was removed). Entries without a VOE source are skipped with a message.
- **Download path**: Set the download folder (only used for Download action)
- **Choose Episodes**: Select individual episodes/movies or pick **`>>> Select all <<<`** at the top to select everything

### Download output
The download progress is shown as:
```
[download] Pets (Film 1/3)  26.1% of ~1.81GiB at 9.66MiB/s ETA 02:21 (frag 116/445)
```

## Batch mode: download movies from a TXT file
```shell
megakino --txt "E:\Lists\movies.txt" --path "E:\Movies" --parallel 3
```
| Option | Meaning | Default |
|---|---|---|
| `--txt FILE` | TXT file with one movie per line (starts batch mode) | – |
| `--path DIR` | Download folder | `~/Downloads` |
| `--parallel N` | Suggested number of parallel downloads (can be changed before the start) | 2 |
| `--max-parallel N` | Upper limit for parallel downloads | 5 |
| `--report FILE` | Excel report (.xlsx) | next to the TXT: `<name>-report-<date>.xlsx` |

### TXT format
One movie per line, empty lines are ignored, the order of the file is kept (the report uses the TXT line numbers).
UTF-8 (with or without BOM) or Windows-1252.
```
Der Grinch
Der Grinch (2000)
Der Grinch (2018)
tt0170016
https://megakino33.com/films/705-der-grinch.html
megakino:2099
Der Grinch (2000) [imdbid-tt0170016]
```
| Line | Interpreted as |
|---|---|
| `Title` | title search (German title or original title) |
| `Title (YEAR)` or `Title<TAB>YEAR` | title search, the year must match. Only a year in brackets or after a tab counts (`Blade Runner 2049` is a title). |
| `tt1234567` (7–10 digits), IMDb URL | IMDb ID. Searched on the site and **verified on the film page** (the site search is a substring search). |
| Megakino URL, `megakino:<ID>` | internal movie ID of the site (the number in `/films/<ID>-name.html`) |
| ID + title/year in one line | the ID identifies the movie, title/year are checked against it |

Not supported (the line is reported as an error): TMDb/TVDB/Kinopoisk IDs (`tmdb:…`), other URLs, malformed IMDb IDs, several IDs in one line,
titles without any word of 4+ characters (the site search ignores shorter words – use the IMDb ID, e.g. for "It", "X-Men", "Mad Max", "Dr. No"), series.
A bare number is a title (`1917`), never an ID. IDs are never searched as titles.

### Flow
1. **Search & identification** (no downloads): every line is searched, the film pages are read
   (title, original title, year, IMDb ID, internal ID, VOE link). Identical lines and lines that point to the same movie are detected.
2. **Automatic assignment** only if it is unambiguous: exactly one movie with exactly this title (or original title),
   with matching year if a year is given, or an IMDb/Megakino ID verified on the film page.
   Different years = different movies (`Der Grinch (2000)` ≠ `Der Grinch (2018)`). The first hit is never taken blindly.
3. **Lines without a result** (or with an invalid/unsupported ID) are skipped. Their original lines are written to
   `<name>-not-found-<date>.txt` next to the TXT – the file can be used as input again later (e.g. after adding the
   IMDb ID). The reason for every line is in the report.
4. **Ambiguous lines** (several movies with this title, only similar titles, year or title next to an ID contradicts the site):
   you choose the movie by number. `Enter` skips the line (it is added to the not-found list).
5. VOE check for every movie, overview of all lines (input, title, original title, year, IMDb ID, internal ID, VOE, status,
   target folder), number of parallel downloads, final confirmation `y/n`.
6. **Downloads** run in parallel (never more than the chosen number). A failing download does not stop the others.
   One status line shows the running downloads, finished/failed ones are printed as separate lines.

### Storage
Each movie gets its own folder, file name = folder name (Jellyfin naming):
```
E:\Movies\Der Grinch (2000) [imdbid-tt0170016]\Der Grinch (2000) [imdbid-tt0170016].mp4
E:\Movies\Der Grinch (2018) [imdbid-tt2709692]\Der Grinch (2018) [imdbid-tt2709692].mp4
```
- Names come from the confirmed film data, not from the TXT line.
- Without IMDb ID the internal ID is used: `Title (Year) [megakino-1234]`.
- Characters not allowed on Windows are removed (`:` becomes ` -`), long titles are cut to 100 characters.
- An existing complete file is never overwritten (status `already_exists`, its resolution is still checked).
  Partial downloads (`.part`) are kept and continued at the next run.

### Report (Excel)
`<name>-report-<date>.xlsx` next to the TXT. Written after the search, after every finished download and also when the
run is aborted (Ctrl+C). Header row frozen, filter on all columns, status and quality coloured
(green = OK, red = failed, orange = not found / no VOE / below 1080p), URLs clickable.
Columns: `Line, Input, Status, Title, Year, IMDb, Quality, Resolution, Error, Original title, Megakino ID, VOE, Path,
URL, Match, Match reason, Input type`.

| `Status` | Meaning |
|---|---|
| `success` | downloaded, file exists |
| `failed` | VOE or yt-dlp error (see `error`, e.g. yt-dlp exit code and last error line) |
| `no_voe_source` | the film page has no VOE player |
| `no_unique_match` | no result, invalid ID or no movie chosen – skipped, listed in `*-not-found-*.txt` |
| `already_exists` | file was already there |
| `duplicate` | same movie as an earlier line, downloaded only once |
| `not_started` / `cancelled` | not confirmed / interrupted |

### Quality check
After each download the real file is checked with `ffprobe` (part of ffmpeg, must be installed):
`quality` = `full_hd` (width ≥ 1920 or height ≥ 1080, so cropped cinema formats like 1920×800 count as Full HD),
`below_1080p` (e.g. 1280×720, 854×480) or `unknown` (ffprobe missing or no video stream).

### Tests
```shell
python -m unittest discover -s tests -t .
```
No network access and no real downloads (website, VOE and yt-dlp are replaced by test doubles; ffmpeg creates small sample videos).

## Dependencies/Credits
1. **[new-domain-check](https://github.com/Yezun-hikari/new-domain-check)** Big Thanks to Yezun for fetching the domain dynamically
2. **[yt-dlp](https://pypi.org/project/yt-dlp/)** for downloading
3. **[requests](https://pypi.org/project/requests/)** for fetching html pages
4. **[bs4](https://pypi.org/project/beautifulsoup4/)** for searching in these pages
5. **[fake_useragent](https://pypi.org/project/fake_useragent/)** for dynamic generated user-agents
6. **[windows-curses](https://pypi.org/project/windows-curses/)** for the windows version of curses
7. **[mpv](https://github.com/mpv-player/mpv.git)** for playing video content (Needs to be installed)
8. **[syncplay](https://github.com/Syncplay/syncplay.git)** for syncing videos for friends (Needs to be installed)
9. **[npyscreen](https://pypi.org/project/npyscreen/)** for the selection menu
10. **[ffmpeg/ffprobe](https://ffmpeg.org/)** for the quality check in batch mode (Needs to be installed)
11. **[openpyxl](https://pypi.org/project/openpyxl/)** for the Excel report in batch mode

## ⚠️ Disclaimer
I provide this tool for educational and informational purposes only.
You are solely responsible for how you use it.
Any actions taken using this tool are entirely your own responsibility.
I do not condone or support illegal use.

## Support 
If you need any help you can open an issue or contact me via discord ``Tmaster055``!