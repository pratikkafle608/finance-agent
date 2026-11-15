#!/bin/sh
# Installs py-sec-edgar (https://github.com/ryansmccoy/py-sec-edgar), used
# to read SEC's live filings feed. It isn't published on PyPI, and its
# .gitignore lists "py_sec_edgar/", which makes hatchling leave the whole
# package out of the wheel; so build it from a pinned commit with that line
# removed. requirements.txt is passed as constraints so its dependencies
# can't move the versions pinned there.
set -eu

COMMIT="${PY_SEC_EDGAR_COMMIT:-1603502fec209d186615b086bd28d17cc86589b1}"
HERE="$(cd "$(dirname "$0")" && pwd)"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

curl -fsSL "https://github.com/ryansmccoy/py-sec-edgar/archive/${COMMIT}.tar.gz" | tar xz -C "$WORK"
SRC="$WORK/py-sec-edgar-${COMMIT}"
# That .gitignore has CRLF line endings: drop the CRs so the line matches.
sed -i 's/\r$//; /^py_sec_edgar\/$/d' "$SRC/.gitignore"
# Constraints can't carry extras ("uvicorn[standard]").
sed 's/\[[^]]*\]//' "$HERE/requirements.txt" > "$WORK/constraints.txt"
# py-sec-edgar imports pydantic_settings without declaring it.
pip install --no-cache-dir -c "$WORK/constraints.txt" "$SRC" "pydantic-settings==2.16.3"
python -c "from py_sec_edgar.feeds.rss import RecentFilingsFeed" >/dev/null
