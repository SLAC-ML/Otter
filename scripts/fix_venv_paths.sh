#!/usr/bin/env bash
#
# fix_venv_paths.sh — rewrite hard-coded paths inside a venv tree that
# was rsync'd from s3df to a different host.
#
# Handles the unified venv under AgenticOpt:
#   .venv  — agent framework (claude_agent_sdk, osprey, badger) + FACET
#            stage-script stack (ml_tto/lcls_tools/bax/gpsr/autonomous_control),
#            all on xopt 3.1.2 (.facet-venv retired).
#
# Usage:
#   fix_venv_paths.sh <target-root> [portable-python-bin] [physical-root]
#
# Where <target-root> is the directory that the venvs WILL live under
# at runtime (e.g. /home/physics/zhezhang/AgenticOpt). For staging,
# <physical-root> is where the files actually exist right now.

set -euo pipefail

if [[ $# -lt 1 ]]; then
  echo "Usage: $0 <target-root> [portable-python-bin] [physical-root]" >&2
  echo "  target-root     : path to write INTO files (e.g. /home/physics/zhezhang/AgenticOpt)" >&2
  echo "  physical-root   : where files actually live now (default: same as target-root)." >&2
  echo "                    Pass a staging dir here when the venv hasn't been moved yet." >&2
  echo "  portable-python-bin default: /home/physics/zhezhang/Agentic/.python-3.11/bin/python3.11" >&2
  exit 1
fi

ROOT="$1"
PORTABLE_PY="${2:-/home/physics/zhezhang/Agentic/.python-3.11/bin/python3.11}"
PHYSICAL_ROOT="${3:-${ROOT}}"
UV_PY_DIR="/sdf/home/z/zhezhang/.local/share/uv/python/cpython-3.11.14-linux-x86_64-gnu/bin"
UV_PY_EXE="${UV_PY_DIR}/python3.11"
S3DF_ROOT="/sdf/group/mli/zhezhang/AgenticOpt"

# fix_one_venv <venv-physical-path> <bundle-claude:true|false>
fix_one_venv() {
  local VENV="$1"
  local BUNDLE_CLAUDE="${2:-false}"

  if [[ ! -d "${VENV}" ]]; then
    echo "  SKIP: ${VENV} not found"
    return 0
  fi

  echo "Fixing venv at ${VENV}"

  # 1. Shebangs in <venv>/bin/* (only ASCII text scripts)
  echo "  [1/5] rewriting shebangs in $(basename "${VENV}")/bin/*"
  for f in "${VENV}/bin/"*; do
    [[ -L "$f" ]] && continue
    [[ -f "$f" ]] || continue
    if file -b "$f" | grep -qE 'text|script'; then
      sed -i "s|${S3DF_ROOT}|${ROOT}|g; s|${UV_PY_EXE}|${PORTABLE_PY}|g" "$f"
    fi
  done

  # 2. pyvenv.cfg — home = line
  echo "  [2/5] rewriting pyvenv.cfg"
  if [[ -f "${VENV}/pyvenv.cfg" ]]; then
    sed -i "s|${UV_PY_DIR}|$(dirname "${PORTABLE_PY}")|g" "${VENV}/pyvenv.cfg"
  fi

  # 3. Editable-install .pth files (hard-coded source paths)
  echo "  [3/5] rewriting editable-install .pth files"
  local SITE_PACKAGES="${VENV}/lib/python3.11/site-packages"
  shopt -s nullglob
  for f in "${SITE_PACKAGES}"/*.pth "${SITE_PACKAGES}"/__editable__*.py; do
    [[ -f "$f" ]] || continue
    sed -i "s|${S3DF_ROOT}|${ROOT}|g" "$f"
  done
  shopt -u nullglob

  # 4. Recreate python symlinks
  echo "  [4/5] recreating bin/python{,3,3.11} → ${PORTABLE_PY}"
  rm -f "${VENV}/bin/python" "${VENV}/bin/python3" "${VENV}/bin/python3.11"
  ln -s "${PORTABLE_PY}" "${VENV}/bin/python"
  ln -s "python" "${VENV}/bin/python3"
  ln -s "python" "${VENV}/bin/python3.11"

  # 5. (Main venv only) create bin/claude → bundled CLI
  if [[ "${BUNDLE_CLAUDE}" == "true" ]]; then
    local BUNDLED_CLAUDE="${VENV}/lib/python3.11/site-packages/claude_agent_sdk/_bundled/claude"
    echo "  [5/5] creating bin/claude symlink"
    if [[ -x "${BUNDLED_CLAUDE}" ]]; then
      ln -sf "../lib/python3.11/site-packages/claude_agent_sdk/_bundled/claude" "${VENV}/bin/claude"
    else
      echo "    WARN: bundled claude not at ${BUNDLED_CLAUDE}"
    fi
  else
    echo "  [5/5] (skipping claude symlink for ${VENV})"
  fi

  echo "  python → $(readlink "${VENV}/bin/python")"
}

echo "Target root (written into files): ${ROOT}"
echo "Physical root (where files live): ${PHYSICAL_ROOT}"
echo "Portable python: ${PORTABLE_PY}"
echo

# Single unified venv (.venv) carries both the agent framework and the FACET
# stage-script stack; .facet-venv was retired in the venv-unification step.
fix_one_venv "${PHYSICAL_ROOT}/.venv"       true

echo
echo "Done."
