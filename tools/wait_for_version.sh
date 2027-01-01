#!/usr/bin/env bash
# Wait until the site answers with the given commit, three times in a row.
#
#   wait_for_version.sh <site> <commit> <seconds>
#
# While a new container starts, the old one may still answer, so one good
# answer is not enough.
set -u
site=$1 commit=$2 limit=$3
pause=${PAUSE:-10}
good=0
end=$((SECONDS + limit))
while :; do
  answer=$(curl -fsS --max-time 20 "$site/api/version" 2>/dev/null || true)
  if [[ "$answer" == *"\"$commit\""* ]]; then
    good=$((good + 1))
    echo "$(date -u +%T) new version answers ($good of 3)"
    [[ $good -ge 3 ]] && exit 0
  else
    good=0
    echo "$(date -u +%T) not yet: ${answer:-no answer}"
  fi
  [[ $SECONDS -ge $end ]] && break
  sleep "$pause"
done
echo "::error::$site does not answer with $commit after $limit seconds"
exit 1
