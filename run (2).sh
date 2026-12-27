#!/data/data/com.termux/files/usr/bin/bash
# Start the How & Why Downloader page on this phone and print the URL to open.
# Nothing is installed here: yt-dlp is the one prerequisite.
set -e
cd "$(dirname "$0")"
if ! python -c 'import yt_dlp' 2>/dev/null; then
  echo "yt-dlp is missing. Run this once:  pip install yt-dlp"
  exit 1
fi
echo "Starting How & Why Downloader. The address to open is printed below."
echo "Keep this Termux window open; Ctrl+C stops it."
exec python main.py
