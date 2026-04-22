#!/usr/bin/env bash
#
# fix_venv_paths.sh — rewrite hard-coded paths inside a venv tree that
# was rsync'd from s3df to a different host.
#
# Usage:
#   fix_venv_paths.sh <agenticopt-root>
#
# Where <agenticopt-root> is the directory that contains .venv/ and
# the osprey/ source tree (e.g. /tmp/agenticopt-staging or
# /home/physics/zhezhang/AgenticOpt).
#
# Replaces:
#   /sdf/group/mli/zhezhang/AgenticOpt        → <agenticopt-root>
#   /sdf/home/z/zhezhang/.local/share/uv/python/cpython-3.11.14-linux-x86_64-gnu
#                                             → <portable-python>/..  (its bin/python3.11)
# Also recreates:
#   .venv/bin/python{,3,3.11}                 → <portable-python>
#   .venv/bin/claude                          → bundled claude CLI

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
VENV="${PHYSICAL_ROOT}/.venv"
UV_PY_DIR="/sdf/home/z/zhezhang/.local/share/uv/python/cpython-3.11.14-linux-x86_64-gnu/bin"
UV_PY_EXE="${UV_PY_DIR}/python3.11"
S3DF_ROOT="/sdf/group/mli/zhezhang/AgenticOpt"

if [[ ! -d "${VENV}" ]]; then
  echo "ERROR: ${VENV} not found" >&2
  exit 1
fi

echo "Fixing venv at ${VENV}"
echo "  Target root (written into files): ${ROOT}"
echo "  Physical root (where files live): ${PHYSICAL_ROOT}"
echo "  Portable python: ${PORTABLE_PY}"

# 1. Shebangs in .venv/bin/* (only ASCII text scripts)
echo "  [1/5] rewriting shebangs in .venv/bin/*"
for f in "${VENV}/bin/"*; do
  [[ -L "$f" ]] && continue
  [[ -f "$f" ]] || continue
  # only touch files that look like text scripts
  if file -b "$f" | grep -qE 'text|script'; then
    sed -i "s|${S3DF_ROOT}|${ROOT}|g; s|${UV_PY_EXE}|${PORTABLE_PY}|g" "$f"
  fi
done

# 2. pyvenv.cfg — home = line
echo "  [2/5] rewriting .venv/pyvenv.cfg"
if [[ -f "${VENV}/pyvenv.cfg" ]]; then
  sed -i "s|${UV_PY_DIR}|$(dirname "${PORTABLE_PY}")|g" "${VENV}/pyvenv.cfg"
fi

# 3. Editable-install .pth files (hard-coded source paths)
echo "  [3/5] rewriting editable-install .pth files"
SITE_PACKAGES="${VENV}/lib/python3.11/site-packages"
shopt -s nullglob
for f in "${SITE_PACKAGES}"/*.pth "${SITE_PACKAGES}"/__editable__*.py; do
  [[ -f "$f" ]] || continue
  sed -i "s|${S3DF_ROOT}|${ROOT}|g" "$f"
done
shopt -u nullglob

# 4. Recreate python symlinks
echo "  [4/5] recreating .venv/bin/python{,3,3.11} → ${PORTABLE_PY}"
rm -f "${VENV}/bin/python" "${VENV}/bin/python3" "${VENV}/bin/python3.11"
ln -s "${PORTABLE_PY}" "${VENV}/bin/python"
ln -s "python" "${VENV}/bin/python3"
ln -s "python" "${VENV}/bin/python3.11"

# 5. Create .venv/bin/claude → bundled CLI
BUNDLED_CLAUDE="${VENV}/lib/python3.11/site-packages/claude_agent_sdk/_bundled/claude"
echo "  [5/5] creating .venv/bin/claude symlink"
if [[ -x "${BUNDLED_CLAUDE}" ]]; then
  ln -sf "../lib/python3.11/site-packages/claude_agent_sdk/_bundled/claude" "${VENV}/bin/claude"
else
  echo "    WARN: bundled claude not at ${BUNDLED_CLAUDE}"
fi

echo "Done. Spot-check:"
echo "  $(readlink "${VENV}/bin/python")"
echo "  shebang of osprey: $(head -1 "${VENV}/bin/osprey" 2>/dev/null || echo '(no osprey in bin)')"
echo "  claude: $(readlink "${VENV}/bin/claude" 2>/dev/null || echo 'MISSING')"
