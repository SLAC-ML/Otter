#!/usr/bin/env bash
#
# refresh_facet_resources.sh
#
# Re-pulls the FACET data artifact (facet-resources/) from rroussel's
# canonical tree on ACR. Run when upstream changes (new BOED model,
# updated inj_emit plugin, etc.). Read-only on the source side.
#
# Usage:
#   ./scripts/refresh_facet_resources.sh
#
# Layout pulled:
#   facet-resources/facet/plugins/  <-  rroussel/e331/Badger-Resources/facet/plugins/
#   facet-resources/facet/aboed/    <-  rroussel/e331/facet/aboed/
#   facet-resources/base/           <-  rroussel/e331/Badger-Resources/base/

set -euo pipefail

S3DF_ROOT="/sdf/group/mli/zhezhang/AgenticOpt"
DEST="${S3DF_ROOT}/facet-resources"
SRC_HOST="physics@lcls-srv01"
RROUSSEL="/home/fphysics/rroussel/e331"
SSH_OPTS='-e "ssh -J mcclogin"'

mkdir -p "${DEST}/facet" "${DEST}/base"

echo "[1/3] facet/plugins/ ..."
rsync -az --info=progress2 \
    -e "ssh -J mcclogin" \
    --exclude='__pycache__/' --exclude='.ipynb_checkpoints/' \
    --delete \
    "${SRC_HOST}:${RROUSSEL}/Badger-Resources/facet/plugins/" \
    "${DEST}/facet/plugins/"

echo "[2/3] facet/aboed/ (BOED .pt models — ~7 MB) ..."
rsync -az --info=progress2 \
    -e "ssh -J mcclogin" \
    --delete \
    "${SRC_HOST}:${RROUSSEL}/facet/aboed/" \
    "${DEST}/facet/aboed/"

echo "[3/3] base/ ..."
rsync -az --info=progress2 \
    -e "ssh -J mcclogin" \
    --exclude='__pycache__/' --exclude='.ipynb_checkpoints/' \
    --delete \
    "${SRC_HOST}:${RROUSSEL}/Badger-Resources/base/" \
    "${DEST}/base/"

echo
echo "Done. Layout:"
find "${DEST}" -maxdepth 4 -type d | head -20
echo
du -sh "${DEST}"/facet/plugins "${DEST}"/facet/aboed "${DEST}"/base 2>&1
