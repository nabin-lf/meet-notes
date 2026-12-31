#!/bin/bash
# Sets up Meet Notes on macOS or Linux. Finds Python, then install.py does the work.
#   bash install.sh [--model medium-q5_0] [--no-start]
set -euo pipefail
export PATH="/opt/homebrew/bin:/usr/local/bin:$HOME/.local/bin:$PATH"
if [ "$(uname -s)" = Darwin ]; then
  command -v brew >/dev/null || { echo "Install Homebrew first: https://brew.sh"; exit 1; }
  [ -x "$(brew --prefix)/bin/python3" ] || brew install python
  PY="$(brew --prefix)/bin/python3"
else
  PY="$(command -v python3)" || { echo "Install Python 3.9 or newer first."; exit 1; }
fi
"$PY" -c 'import sys; sys.exit(sys.version_info < (3, 9))' || { echo "Python 3.9 or newer is needed."; exit 1; }
exec "$PY" -X utf8 "$(cd "$(dirname "$0")" && pwd)/install.py" "$@"
