#!/usr/bin/env bash
# The working tree may use stable code, but data always comes from current main.
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"
paths=(scripts tests requirements.txt index.html app.js holidays.js styles.css .nojekyll)
marker=data/production-release.json
case "${1:-}" in
  select)
    case "${2:-}" in
      stable)
        sha=$(python3 -c 'import json,re; x=json.load(open("data/production-release.json"))["sha"]; assert re.fullmatch(r"[0-9a-f]{40}",x); print(x)')
        git cat-file -e "$sha^{commit}"
        git merge-base --is-ancestor "$sha" HEAD
        git restore --source="$sha" --worktree -- "${paths[@]}"
        ;;
      candidate) sha=$(git rev-parse HEAD);;
      *) exit 2;;
    esac
    echo "Production source: $sha (${2})"
    if [ -n "${GITHUB_ENV:-}" ]; then printf 'ASSEMBLY_RELEASE_SHA=%s\n' "$sha" >> "$GITHUB_ENV"; fi
    ;;
  restore)
    git restore --worktree -- "${paths[@]}"
    ;;
  promote)
    : "${ASSEMBLY_RELEASE_SHA:?release SHA unavailable}"
    python3 - <<'PY'
import json,os,re
from pathlib import Path
sha=os.environ["ASSEMBLY_RELEASE_SHA"]
assert re.fullmatch(r"[0-9a-f]{40}",sha)
p=Path("data/production-release.json")
p.write_text(json.dumps({"sha":sha,"verifiedRun":int(os.environ["GITHUB_RUN_ID"])},indent=2)+"\n")
PY
    git config user.name "github-actions[bot]"
    git config user.email "41898282+github-actions[bot]@users.noreply.github.com"
    git add "$marker"
    if ! git diff --cached --quiet; then
      git commit -m "data: promote successfully published assembly release"
      for attempt in 1 2 3; do
        if git push origin HEAD:main; then exit 0; fi
        git fetch origin main
        git rebase origin/main
      done
      exit 1
    fi
    ;;
  *) exit 2;;
esac
