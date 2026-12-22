#!/usr/bin/env bash
# Print one line per finding in the SARIF files given: level, rule, file:line and message.
# Used in the scanner workflows so findings can be read from the job log.
set -euo pipefail
for file in "$@"; do
  [ -s "$file" ] || continue
  jq -r '.runs[] | . as $run | .results[]? |
    [ (.level // "warning"),
      (.ruleId // "?"),
      ((.locations[0].physicalLocation.artifactLocation.uri // "?") + ":" +
        ((.locations[0].physicalLocation.region.startLine // 0) | tostring)),
      ((.message.text // "") | gsub("\\s+"; " ") | .[0:200]) ] | join(" | ")' "$file"
done | sort | uniq
