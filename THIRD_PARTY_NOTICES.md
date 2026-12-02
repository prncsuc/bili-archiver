# Third-party components

The MIT license covers bili-archiver's own code, not third-party components.

| Component | License/source |
|---|---|
| CPython | PSF License; embedded distribution contains LICENSE.txt; https://www.python.org/downloads/source/ |
| yt-dlp | Unlicense; https://github.com/yt-dlp/yt-dlp |
| yt-dlp-ejs | Upstream license retained in Python package metadata; https://github.com/yt-dlp/ejs |
| bgutil-ytdlp-pot-provider | Upstream license retained in Python package metadata; https://github.com/Brainicism/bgutil-ytdlp-pot-provider |
| Segno | BSD-3-Clause; https://github.com/heuer/segno |
| Requests / PySocks | Apache-2.0 / BSD; licenses retained in wheel metadata |
| Deno | MIT; https://github.com/denoland/deno |
| hls.js | Apache-2.0; bundled notice: app/vendor/hls.LICENSE |
| Lucide RefreshCw | ISC; bundled notice: app/vendor/lucide-refresh-license.txt |
| FFmpeg Windows binaries | GPL-enabled BtbN/FFmpeg-Builds; upstream license files retained under licenses/ffmpeg in portable package |

The Windows ZIP records exact upstream binary URLs and SHA-256 values in
`COMPONENTS.json`. FFmpeg and Deno are separate command-line programs. FFmpeg
source and build configuration are provided by the upstream projects:
https://github.com/FFmpeg/FFmpeg (build revision 945159fc5b, n8.1 branch) and
https://github.com/BtbN/FFmpeg-Builds . Their dependency source locations and
build options are recorded in the upstream build scripts and binary notices.
The selected binary release is `autobuild-2026-11-30-12-45`:
https://github.com/BtbN/FFmpeg-Builds/releases/tag/autobuild-2026-11-30-12-45 .
Exact FFmpeg source: https://github.com/FFmpeg/FFmpeg/tree/945159fc5b .
Python dependency license files are retained in `runtime/Lib/site-packages/*.dist-info`.

No LibreGet, Bilidown, private NAS deployment scripts, credentials, or downloaded
media are included in this repository. Historical reference material is not
part of the source distribution.
