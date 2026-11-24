#!/usr/bin/env bash
set -euo pipefail

usage() {
  cat <<'EOF'
Usage:
  scripts/create-isolated-workflow-repo.sh DESTINATION --mode MODE

Modes:
  git     Create a shallow, single-branch Git clone with no remotes.
  no-git  Export only the tracked files, with no .git directory.

The source repository must have a clean working tree and a checked-out branch.
EOF
}

destination=""
mode="git"

while (($#)); do
  case "$1" in
    --mode)
      if (($# < 2)); then
        echo "--mode requires an argument" >&2
        usage >&2
        exit 2
      fi
      mode="$2"
      shift 2
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      if [[ -n "$destination" ]]; then
        echo "Unexpected argument: $1" >&2
        usage >&2
        exit 2
      fi
      destination="$1"
      shift
      ;;
  esac
done

case "$mode" in
  git|no-git) ;;
  *)
    echo "Invalid mode: $mode" >&2
    usage >&2
    exit 2
    ;;
esac

if [[ -z "$destination" ]]; then
  usage >&2
  exit 2
fi

source_root=$(git rev-parse --show-toplevel)
branch=$(git branch --show-current)
commit=$(git rev-parse HEAD)

if [[ -z "$branch" ]]; then
  echo "The source repository must have a checked-out branch, not a detached HEAD." >&2
  exit 1
fi

if [[ -n "$(git -C "$source_root" status --porcelain)" ]]; then
  echo "The source repository has a dirty working tree. Commit or stash changes first." >&2
  exit 1
fi

destination=$(realpath -m "$destination")
if [[ "$destination" == "$source_root" || "$destination" == "$source_root"/* ]]; then
  echo "The destination must be outside the source repository." >&2
  exit 1
fi

if [[ -e "$destination" ]]; then
  echo "The destination already exists: $destination" >&2
  exit 1
fi

case "$mode" in
  git)
    git clone --no-local --no-tags --single-branch --branch "$branch" --depth 1 \
      "$source_root" "$destination"

    while IFS= read -r remote; do
      [[ -z "$remote" ]] && continue
      git -C "$destination" remote remove -- "$remote"
    done < <(git -C "$destination" remote)

    while IFS= read -r ref; do
      [[ -z "$ref" ]] && continue
      git -C "$destination" update-ref -d "$ref"
    done < <(git -C "$destination" for-each-ref --format='%(refname)' refs/remotes)

    current_branch=$(git -C "$destination" branch --show-current)
    while IFS= read -r ref; do
      [[ -z "$ref" ]] && continue
      branch_name=${ref#refs/heads/}
      [[ "$branch_name" == "$current_branch" ]] && continue
      git -C "$destination" branch -D -- "$branch_name"
    done < <(git -C "$destination" for-each-ref --format='%(refname)' refs/heads)

    git -C "$destination" reflog expire --expire=now --all
    git -C "$destination" pack-refs --all --prune
    git -C "$destination" gc --prune=now --quiet
    git -C "$destination" config --local protocol.file.allow never

    mapfile -t remotes < <(git -C "$destination" remote)
    mapfile -t remote_refs < <(
      git -C "$destination" for-each-ref --format='%(refname)' refs/remotes
    )
    mapfile -t local_refs < <(
      git -C "$destination" for-each-ref --format='%(refname)' refs/heads
    )

    if ((${#remotes[@]})); then
      echo "Isolation failed: remotes remain." >&2
      exit 1
    fi
    if ((${#remote_refs[@]})); then
      echo "Isolation failed: remote-tracking refs remain." >&2
      exit 1
    fi
    if ((${#local_refs[@]} != 1)); then
      echo "Isolation failed: expected exactly one local branch." >&2
      exit 1
    fi
    if [[ "$(git -C "$destination" rev-parse HEAD)" != "$commit" ]]; then
      echo "Isolation failed: HEAD does not match the source commit." >&2
      exit 1
    fi
    if [[ "$(git -C "$destination" rev-parse --is-shallow-repository)" != "true" ]]; then
      echo "Isolation failed: the destination is not shallow." >&2
      exit 1
    fi
    ;;
  no-git)
    mkdir "$destination"
    git -C "$source_root" archive --format=tar "$commit" | tar -x -C "$destination"
    ;;
esac

printf 'Created isolated workflow workspace at %s\n' "$destination"
