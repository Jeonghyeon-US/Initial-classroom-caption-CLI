#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
VENV_DIR="$SCRIPT_DIR/.venv"
ENV_FILE="$SCRIPT_DIR/.env"

cd "$SCRIPT_DIR"

BACKEND="openai"
HELP_ONLY="0"
PREPROCESS_ONLY="0"
EXPECT_BACKEND_VALUE="0"
for arg in "$@"; do
  if [[ "$EXPECT_BACKEND_VALUE" == "1" ]]; then
    BACKEND="$arg"
    EXPECT_BACKEND_VALUE="0"
    continue
  fi
  case "$arg" in
    --backend)
      EXPECT_BACKEND_VALUE="1"
      ;;
    --backend=*)
      BACKEND="${arg#--backend=}"
      ;;
    --preprocess-only)
      PREPROCESS_ONLY="1"
      ;;
    -h|--help)
      HELP_ONLY="1"
      ;;
  esac
done

if [[ "$HELP_ONLY" == "1" ]]; then
  python3 "$SCRIPT_DIR/caption_project_cli.py" "$@"
  exit 0
fi

if [[ -f "$ENV_FILE" ]]; then
  set -a
  # shellcheck source=/dev/null
  source "$ENV_FILE"
  set +a
fi

if [[ ! -d "$VENV_DIR" ]]; then
  python3 -m venv "$VENV_DIR"
fi

source "$VENV_DIR/bin/activate"
python -m pip install -r "$SCRIPT_DIR/requirements.txt"

if [[ "$BACKEND" == "local-whisper" ]] && [[ "$HELP_ONLY" != "1" ]]; then
  python -m pip install -r "$SCRIPT_DIR/requirements-local.txt"
fi

if [[ "$BACKEND" != "local-whisper" ]] && [[ "$PREPROCESS_ONLY" != "1" ]] && [[ "$HELP_ONLY" != "1" ]] && [[ -z "${OPENAI_API_KEY:-}" ]]; then
  printf "OpenAI API key: "
  IFS= read -r -s OPENAI_API_KEY
  printf "\n"
  export OPENAI_API_KEY
fi

python "$SCRIPT_DIR/caption_project_cli.py" "$@"
