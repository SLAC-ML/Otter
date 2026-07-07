#!/bin/bash
# ============================================================
# Otter ACR Deployment Manager  (LCLS + FACET-II)
# ============================================================
# Push code + venvs + data artifacts from s3df (iana) to an ACR.
# ACRs have no external network, so we prepare everything on s3df,
# stage on the shared NFS path (which mcclogin also sees), fix
# hard-coded paths, and the tree is transferred to the ACR.
#
# Two targets (2nd arg, default 'lcls'). BOTH PUSH from mcclogin:
#   lcls   -> physics@lcls-srv01  : mcclogin PUSHES to the ACR.
#             physics@lcls-srv01 has no passwordless login to mcclogin, so
#             pulling from the ACR would prompt for a password (or need a
#             hand-edited username). Pushing from mcclogin as zhezhang — to
#             the explicit physics@lcls-srv01 — avoids that.
#   facet  -> fphysics@facet-srv20: mcclogin PUSHES to the ACR
#             (fphysics has no mcclogin login, so it can't pull), and
#             a portable Python 3.11 is bundled into the tree (the
#             host has no 3.11).
#
# The sync includes:
#   • Otter, Badger, osprey       — main agent stack
#   • ml-tto, lcls-tools,
#     bax_algorithms, gpsr        — FACET stage-script source (editable in .venv)
#   • autonomous-control          — EXCLUDED from sync: the ACR copy has
#                                   machine-side edits and is the source of
#                                   truth; fetch changes BACK to s3df instead
#                                   of pushing (see fetch_autonomous_control)
#   • .venv                       — unified venv: claude SDK + badger + FACET
#                                   stack (ml_tto/lcls_tools/etc., xopt 3.1.2)
#   • facet-resources/            — DATA ARTIFACT (Badger plugins,
#                                   aboed BOED .pt models, base/)
#   • .python-3.11/  (facet only) — bundled portable interpreter
#
# Usage:
#   ./acr_manage.sh sync   [lcls|facet]   -- stage code + venvs + data
#   ./acr_manage.sh status [lcls|facet]   -- check ACR deployment + LLM
#   ./acr_manage.sh fetch  [facet]        -- pull ACR autonomous-control
#                                            edits back into the s3df repo
# ============================================================

set -euo pipefail

# ---- Shared configuration ----
S3DF_ROOT="/sdf/group/mli/zhezhang/AgenticOpt"
MCC_HOST="mcclogin"
S3DF_USER="zhezhang"
# Source uv interpreter the s3df venvs were built against (bundled for facet).
UV_PY_SRC="/sdf/home/z/zhezhang/.local/share/uv/python/cpython-3.11.14-linux-x86_64-gnu"

# ---- Per-target configuration ----
# fetch is a FACET-only flow (machine-side autonomous-control edits live on
# the FACET ACR), so it defaults to facet; sync/status keep the lcls default.
if [ "${1:-}" = "fetch" ]; then
  TARGET="${2:-facet}"
else
  TARGET="${2:-lcls}"
fi
case "${TARGET}" in
  lcls)
    ACR_HOST="lcls-srv01"; ACR_USER="physics"
    ACR_ROOT="/home/physics/zhezhang/AgenticOpt"
    ACR_PORTABLE_PY="/home/physics/zhezhang/Agentic/.python-3.11/bin/python3.11"
    CONFIG_SRC="config.acr.yml"
    STAGING="/sdf/group/mli/zhezhang/agenticopt-staging"
    DELETE_FLAG="--delete"   # keep the ACR tree in sync with staging
    BUNDLE_PORTABLE_PY="no"  # portable py already deployed separately on ACR
    ;;
  facet)
    ACR_HOST="facet-srv20"; ACR_USER="fphysics"
    ACR_ROOT="/home/fphysics/zhezhang/AgenticOpt"
    ACR_PORTABLE_PY="${ACR_ROOT}/.python-3.11/bin/python3.11"   # bundled in-tree
    CONFIG_SRC="config.facet-acr.yml"
    STAGING="/sdf/group/mli/zhezhang/agenticopt-staging-facet"
    DELETE_FLAG=""           # no --delete on facet (preserve ACR-side files)
    BUNDLE_PORTABLE_PY="yes" # facet-srv20 has no python3.11; ship one
    ;;
  *)
    echo "Unknown target '${TARGET}'. Use: lcls | facet" >&2; exit 1 ;;
esac

# mcclogin sees the NFS staging dir under ~/group/<basename>
STAGING_BASENAME="$(basename "${STAGING}")"
SSH_ACR="ssh -A -J ${S3DF_USER}@${MCC_HOST} ${ACR_USER}@${ACR_HOST}"

info()  { echo "[INFO]  $*"; }
ok()    { echo "[OK]    $*"; }
warn()  { echo "[WARN]  $*"; }
err()   { echo "[ERROR] $*" >&2; }

# ---- sync ----
do_sync() {
    info "Syncing AgenticOpt from s3df to staging for target=${TARGET} (${ACR_USER}@${ACR_HOST})"
    echo ""

    # Step 1: LOCAL rsync to a staging dir on the same NFS share.
    # /sdf/group/mli/zhezhang/ is mounted on both iana AND mcclogin, so
    # this is a local-disk copy (fast) — no network hop to mcclogin.
    info "Step 1/4: local rsync ${S3DF_ROOT} → ${STAGING} (via NFS, no network)"
    info "  Slim: drops playwright, googleapi, jupyterlab"
    mkdir -p "${STAGING}"
    rsync -a --info=progress2 \
        --delete \
        `# autonomous-control: ACR copy has machine-side edits (source of` \
        `# truth) — never push from s3df; use './acr_manage.sh fetch' to pull` \
        --exclude='/autonomous-control/' \
        --exclude='/badger-archive/' \
        --exclude='/badger-resources/' \
        --exclude='/Otter-legacy/' \
        --exclude='/Otter/_agent_data/' \
        --exclude='/.python-3.11/' \
        --exclude='/virtual-accelerator/' \
        --exclude='/va-conda/' --exclude='/.va-conda/' \
        --exclude='/facet2-lattice/' \
        `# not needed on ACR: VA rig, scratch dirs, top-level docs` \
        --exclude='/va-rig/' \
        --exclude='/workshop-mockup/' \
        --exclude='/presentations/' \
        --exclude='/pf_region/' \
        --exclude='/va_served_pvs*.txt' \
        --exclude='/input_beam.h5' \
        --exclude='/*.html' \
        --exclude='__pycache__/' \
        --exclude='.git/' \
        --exclude='*.pyc' \
        --exclude='.ipynb_checkpoints/' \
        --exclude='.venv/lib/python3.11/site-packages/playwright/' \
        --exclude='.venv/lib/python3.11/site-packages/googleapiclient/' \
        --exclude='.venv/lib/python3.11/site-packages/google_auth*/' \
        --exclude='.venv/lib/python3.11/site-packages/google_api_core/' \
        --exclude='.venv/lib/python3.11/site-packages/grpc/' \
        --exclude='.venv/lib/python3.11/site-packages/jupyterlab/' \
        --exclude='.venv/lib/python3.11/site-packages/jupyter_server/' \
        --exclude='.venv/lib/python3.11/site-packages/jupyterlab_*/' \
        --exclude='.venv/lib/python3.11/site-packages/notebook/' \
        --exclude='.venv/lib/python3.11/site-packages/notebook_shim/' \
        --exclude='.venv/share/jupyter/' \
        --exclude='.venv/share/jupyterlab/' \
        "${S3DF_ROOT}/" "${STAGING}/"
    ok "Code + venvs + data artifacts staged at ${STAGING}/"
    echo ""

    # Step 2: (facet only) bundle the portable interpreter AFTER the
    # --delete rsync (it lives outside S3DF_ROOT, so the main rsync would
    # otherwise purge it).
    if [ "${BUNDLE_PORTABLE_PY}" = "yes" ]; then
        info "Step 2/4: bundling portable python ${UV_PY_SRC} → ${STAGING}/.python-3.11"
        rsync -a --delete "${UV_PY_SRC}/" "${STAGING}/.python-3.11/"
        ok "Portable python 3.11 bundled (target runtime: ${ACR_PORTABLE_PY})"
    else
        info "Step 2/4: portable python already on ACR — not bundling"
    fi
    echo ""

    # Step 3: Path-fixup on the staged tree + swap config.yml ← ${CONFIG_SRC}
    # so `osprey claude regen` on ACR reads ACR paths (regen reads config.yml).
    info "Step 3/4: fixing paths (ROOT=${ACR_ROOT}, PY=${ACR_PORTABLE_PY}) + config.yml ← ${CONFIG_SRC}"
    bash "${STAGING}/Otter/scripts/fix_venv_paths.sh" "${ACR_ROOT}" "${ACR_PORTABLE_PY}" "${STAGING}"
    if [ -f "${STAGING}/Otter/${CONFIG_SRC}" ]; then
        cp "${STAGING}/Otter/${CONFIG_SRC}" "${STAGING}/Otter/config.yml"
        ok "staged config.yml ← ${CONFIG_SRC}"
    else
        warn "${CONFIG_SRC} not found in staging — config.yml left as-is"
    fi
    echo ""

    # Step 4: Report the transfer command for the user (writes to ACR).
    # BOTH targets PUSH from mcclogin: on mcclogin you are ${S3DF_USER}, so you
    # push to ${ACR_USER}@${ACR_HOST} explicitly — the ACR account never needs a
    # passwordless login back to mcclogin (which it doesn't have).
    info "Step 4/4: staging complete — transfer is yours to run (writes to ACR)"
    echo ""
    echo "========================================="
    echo "  Staging ready: ${STAGING}"
    echo "  (mcclogin sees it at ~/group/${STAGING_BASENAME}/)"
    echo "========================================="
    echo ""
    echo "On mcclogin — PUSH to the ACR (${ACR_USER}@${ACR_HOST}):"
    echo "  # -A forwards your agent so mcclogin can auth to ${ACR_USER}@${ACR_HOST}"
    echo "  # with the SAME key that makes 'acr_manage.sh status ${TARGET}' work."
    echo "  ssh -A ${MCC_HOST}"
    echo "  # first-time only — create the destination dir:"
    echo "  #   ssh -A ${ACR_USER}@${ACR_HOST} mkdir -p ${ACR_ROOT}"
    echo "  # NB: do NOT use --info=progress2 — it builds the whole ~100k-file"
    echo "  #     list in memory upfront and mcclogin OOM-kills it; plain"
    echo "  #     incremental-recursive rsync streams with low memory."
    echo "  # --exclude autonomous-control/: protects the ACR-side repo (its"
    echo "  #   machine edits are the source of truth) from being overwritten"
    echo "  #   or --delete'd by this push."
    echo "  rsync -az ${DELETE_FLAG} --partial --info=name0,stats2 \\"
    echo "      --exclude='Otter/_agent_data/' --exclude='Otter/logs/' \\"
    echo "      --exclude='autonomous-control/' \\"
    echo "      ~/group/${STAGING_BASENAME}/ ${ACR_USER}@${ACR_HOST}:${ACR_ROOT}/"
    echo ""
    echo "Then launch Otter on ${ACR_HOST}:"
    echo "  cd ${ACR_ROOT}/Otter"
    echo "  ${ACR_ROOT}/.venv/bin/python -c 'import osprey, badger.routine; print(\"ok\")'"
    echo "  ./launch_acr.sh ${TARGET}"
    echo ""
}

# ---- fetch ----
# Pull the ACR-side autonomous-control tree back into the s3df git repo.
# The ACR copy is edited in place on the machine (it has no network, so no
# git push) — this is the ONLY sanctioned direction for autonomous-control:
# ACR → s3df. The s3df repo is git-tracked, so review with `git diff` after.
# READ-only on the ACR; never deletes s3df-side files (no --delete).
do_fetch() {
    local AC_LOCAL="${S3DF_ROOT}/autonomous-control"
    info "Fetching autonomous-control from ${ACR_USER}@${ACR_HOST}:${ACR_ROOT}/autonomous-control/"
    if [ -n "$(git -C "${AC_LOCAL}" status --porcelain 2>/dev/null)" ]; then
        warn "s3df autonomous-control has uncommitted changes — they may be"
        warn "overwritten by newer ACR files. Review 'git status' first, or"
        warn "commit/stash, then re-run."
    fi
    rsync -av --partial \
        --exclude='.git/' \
        --exclude='__pycache__/' \
        --exclude='*.pyc' \
        --exclude='.ipynb_checkpoints/' \
        --exclude='*.egg-info/' \
        `# editor backup droppings from machine-side editing` \
        --exclude='*~' \
        -e "ssh -A -J ${S3DF_USER}@${MCC_HOST}" \
        "${ACR_USER}@${ACR_HOST}:${ACR_ROOT}/autonomous-control/" \
        "${AC_LOCAL}/"
    ok "Fetched. Review what came back:"
    echo "  git -C ${AC_LOCAL} status"
    echo "  git -C ${AC_LOCAL} diff"
}

# ---- status ----
do_status() {
    echo "========================================="
    echo "  Otter ACR Status — target=${TARGET} (${ACR_USER}@${ACR_HOST})"
    echo "========================================="
    echo ""

    ACR_CHECK=$(${SSH_ACR} "[ -d ${ACR_ROOT}/Otter ] && echo 'deployed' || echo 'missing'" 2>/dev/null || echo "unreachable")
    case "${ACR_CHECK}" in
        deployed)   ok "Otter tree present at ${ACR_ROOT}/Otter" ;;
        missing)    warn "Otter tree NOT deployed. Run: ./acr_manage.sh sync ${TARGET}" ;;
        *)          warn "Cannot reach ${ACR_HOST} via SSH" ;;
    esac

    VENV_CHECK=$(${SSH_ACR} "[ -x ${ACR_ROOT}/.venv/bin/python ] && ${ACR_ROOT}/.venv/bin/python --version 2>&1 || echo 'missing'" 2>/dev/null || echo "ssh_fail")
    case "${VENV_CHECK}" in
        Python*)    ok "Venv python: ${VENV_CHECK}" ;;
        missing)    warn "Venv python missing at ${ACR_ROOT}/.venv/bin/python" ;;
        *)          warn "Venv probe failed: ${VENV_CHECK}" ;;
    esac

    IMPORT_CHECK=$(${SSH_ACR} "${ACR_ROOT}/.venv/bin/python -c 'import osprey, badger.routine; print(\"ok\")' 2>&1 | tail -1" 2>/dev/null || echo "ssh_fail")
    case "${IMPORT_CHECK}" in
        ok)         ok "Venv imports osprey + badger.routine cleanly" ;;
        *)          warn "Venv imports broken: ${IMPORT_CHECK}" ;;
    esac

    CLAUDE_CHECK=$(${SSH_ACR} "${ACR_ROOT}/.venv/bin/claude --version 2>&1 | head -1 || echo 'missing'" 2>/dev/null || echo "ssh_fail")
    case "${CLAUDE_CHECK}" in
        *Claude\ Code*) ok "Claude Code CLI: ${CLAUDE_CHECK}" ;;
        *)              warn "Claude CLI probe: ${CLAUDE_CHECK}" ;;
    esac

    LLM_CHECK=$(${SSH_ACR} "curl -sSf --max-time 12 -o /dev/null -w 'ok:%{http_code}' https://ai-api.slac.stanford.edu/v1 2>/dev/null || echo 'unreachable'" 2>/dev/null || echo "ssh_fail")
    case "${LLM_CHECK}" in
        ok:*)           ok "ACR → SLAC gateway (via host proxy): ${LLM_CHECK}" ;;
        *)              warn "ACR → SLAC gateway: ${LLM_CHECK}" ;;
    esac
    echo ""
}

# ---- Main ----
case "${1:-}" in
    sync)   do_sync ;;
    status) do_status ;;
    fetch)  do_fetch ;;
    *)
        echo "Usage: $0 {sync|status|fetch} [lcls|facet]"
        echo "  sync    Stage code + slim venvs (+ portable py for facet) for transfer"
        echo "  status  Check deployment + LLM reachability on the ACR"
        echo "  fetch   Pull ACR autonomous-control edits back to the s3df repo"
        echo "  target  lcls (default) | facet"
        exit 1
        ;;
esac
