"""
Knowledge-pack data source for the badger-archive MCP server.

Serves curated, **offline** optimization knowledge (generator selection,
hyper-parameter defaults, objective semantics, constraint conventions, ...)
so `propose-routine` can compose a Badger routine when there are NO / few
historical runs to learn from. Knowledge is the static counterpart to the run
archive: `search_runs` returns evidence from past runs; `search_knowledge`
returns codified knowledge.

Design (mirrors env_loader.py):
    * plain module functions backed by a KNOWLEDGE_ROOT env var with a
      hard-coded S3DF default;
    * retrieval is a transparent keyword/token scorer over YAML frontmatter +
      body — NO embeddings, NO network (Otter runs offline on the ACR). The
      corpus is small and keyed to a fixed vocabulary (the ~15 xopt generators),
      so keyword + alias matching has high precision without a model.

Each doc is Markdown with a YAML frontmatter block:
    ---
    id: generator-selection-guide
    title: ...
    decision_point: generator-selection
    keywords: [generator, algorithm, ...]
    applies_to: { generators: [...], envs: [...], beamlines: [...], objectives: [...] }
    trust: vetted            # curated | vetted | draft
    source: "citation"
    updated: 2026-06-26
    ---
    <body>
See data/knowledge/README.md for the full schema and provenance contract.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

DEFAULT_KNOWLEDGE_ROOT = "/sdf/group/mli/zhezhang/AgenticOpt/Otter/data/knowledge"
KNOWLEDGE_ROOT = Path(os.environ.get("KNOWLEDGE_ROOT") or DEFAULT_KNOWLEDGE_ROOT)

# Query aliases → canonical tokens. Lets "BO"/"ucb"/"simplex" find the right
# doc even though the doc spells things "upper_confidence_bound" etc. Small and
# hand-maintained, because the generator vocabulary is fixed and enumerable.
_ALIASES: dict[str, list[str]] = {
    "bo": ["bayesian", "expected_improvement", "upper_confidence_bound"],
    "bayesian": ["bayesian", "expected_improvement", "upper_confidence_bound"],
    "ucb": ["upper_confidence_bound"],
    "ei": ["expected_improvement"],
    "es": ["extremum_seeking", "extremum", "seeking"],
    "simplex": ["neldermead"],
    "nelder": ["neldermead"],
    "neldermead": ["neldermead"],
    "rcds": ["rcds"],
    "mo": ["multi", "objective", "mobo"],
    "multiobjective": ["multi", "objective", "mobo"],
    "pareto": ["mobo", "nsga2", "cnsga", "objective"],
    "blm": ["beam_loss", "loss"],
    "lhc": ["latin_hypercube"],
}

_TOKEN_RE = re.compile(r"[a-z0-9_]+")


def _tokenize(text: str) -> list[str]:
    """Lowercase tokens; keep underscores (generator names) but also emit the
    underscore-split pieces so 'expected improvement' matches 'expected_improvement'."""
    toks: list[str] = []
    for t in _TOKEN_RE.findall((text or "").lower()):
        toks.append(t)
        if "_" in t:
            toks.extend(p for p in t.split("_") if p)
    return toks


def _expand_query(query: str | None) -> list[str]:
    toks = _tokenize(query or "")
    out = list(toks)
    for t in toks:
        out.extend(_ALIASES.get(t, []))
    return out


# ── frontmatter parsing ───────────────────────────────────────────────

def _split_frontmatter(raw: str) -> tuple[str, str] | None:
    """Return (yaml_block, body) if `raw` starts with a --- frontmatter fence."""
    if not raw.startswith("---"):
        return None
    # first line is '---'; find the closing fence
    lines = raw.splitlines()
    if not lines or lines[0].strip() != "---":
        return None
    for i in range(1, len(lines)):
        if lines[i].strip() == "---":
            return "\n".join(lines[1:i]), "\n".join(lines[i + 1:])
    return None


def _parse_yaml(block: str) -> dict[str, Any]:
    """Parse the small frontmatter subset. Prefer PyYAML (present in the MCP
    venv); fall back to a minimal parser so this module also runs under a bare
    stdlib interpreter (for testing)."""
    try:
        import yaml  # type: ignore

        data = yaml.safe_load(block)
        return data if isinstance(data, dict) else {}
    except Exception:
        return _mini_yaml(block)


def _mini_yaml(block: str) -> dict[str, Any]:
    """Handle: `key: scalar`, `key: [a, b]`, and one level of nesting
    (`applies_to:` then indented `  sub: [..]`). Sufficient for the pack's
    frontmatter shape."""
    out: dict[str, Any] = {}
    cur_parent: str | None = None
    for line in block.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        indented = line[0] in (" ", "\t")
        key, _, val = line.strip().partition(":")
        key = key.strip()
        val = val.strip()
        if indented and cur_parent is not None:
            out.setdefault(cur_parent, {})
            if isinstance(out[cur_parent], dict):
                out[cur_parent][key] = _scalar_or_list(val)
            continue
        if val == "":
            # parent of a nested block
            cur_parent = key
            out[key] = {}
        else:
            cur_parent = None
            out[key] = _scalar_or_list(val)
    return out


def _scalar_or_list(val: str) -> Any:
    val = val.strip()
    if val.startswith("[") and val.endswith("]"):
        inner = val[1:-1].strip()
        if not inner:
            return []
        return [x.strip().strip('"').strip("'") for x in inner.split(",") if x.strip()]
    return val.strip('"').strip("'")


# ── doc loading ───────────────────────────────────────────────────────

def _iter_docs() -> list[dict[str, Any]]:
    """Walk KNOWLEDGE_ROOT and return parsed knowledge docs (those with a
    frontmatter block). Files without frontmatter (e.g. README.md) are skipped."""
    if not KNOWLEDGE_ROOT.exists():
        return []
    docs: list[dict[str, Any]] = []
    for path in sorted(KNOWLEDGE_ROOT.rglob("*.md")):
        try:
            raw = path.read_text(encoding="utf-8")
        except OSError:
            continue
        split = _split_frontmatter(raw)
        if split is None:
            continue
        meta = _parse_yaml(split[0])
        body = split[1].strip()
        doc_id = str(meta.get("id") or path.stem)
        applies = meta.get("applies_to") or {}
        if not isinstance(applies, dict):
            applies = {}
        docs.append(
            {
                "doc_id": doc_id,
                "title": str(meta.get("title") or doc_id),
                "decision_point": str(meta.get("decision_point") or ""),
                "keywords": _as_list(meta.get("keywords")),
                "applies_to": {
                    "generators": _as_list(applies.get("generators")),
                    "envs": _as_list(applies.get("envs")),
                    "beamlines": _as_list(applies.get("beamlines")),
                    "objectives": _as_list(applies.get("objectives")),
                },
                "trust": str(meta.get("trust") or "draft"),
                "source": str(meta.get("source") or ""),
                "updated": str(meta.get("updated") or ""),
                "body": body,
                "path": str(path.relative_to(KNOWLEDGE_ROOT)),
            }
        )
    return docs


def _as_list(v: Any) -> list[str]:
    if v is None:
        return []
    if isinstance(v, list):
        return [str(x) for x in v]
    return [str(v)]


def _snippet(body: str, n: int = 240) -> str:
    # first non-heading, non-blank prose line(s)
    for line in body.splitlines():
        s = line.strip()
        if s and not s.startswith("#") and not s.startswith(">"):
            return (s[:n] + "…") if len(s) > n else s
    return (body[:n] + "…") if len(body) > n else body


# ── scoring ───────────────────────────────────────────────────────────

def _score(doc: dict[str, Any], q_tokens: list[str], generator: str | None, env: str | None) -> float:
    score = 0.0
    qset = set(q_tokens)

    kw_tokens = set()
    for kw in doc["keywords"]:
        kw_tokens.update(_tokenize(kw))
    title_tokens = set(_tokenize(doc["title"]))
    dp_tokens = set(_tokenize(doc["decision_point"]))
    id_tokens = set(_tokenize(doc["doc_id"]))
    gen_tokens = set()
    for g in doc["applies_to"]["generators"]:
        gen_tokens.update(_tokenize(g))
    obj_tokens = set()
    for o in doc["applies_to"]["objectives"]:
        obj_tokens.update(_tokenize(o))

    for t in qset:
        if t in kw_tokens:
            score += 3.0
        if t in title_tokens:
            score += 2.0
        if t in dp_tokens:
            score += 2.0
        if t in gen_tokens or t in obj_tokens:
            score += 2.0
        if t in id_tokens:
            score += 1.0

    # bounded body-frequency contribution
    if qset:
        body_tokens = _tokenize(doc["body"])
        hits = sum(1 for bt in body_tokens if bt in qset)
        score += min(hits * 0.2, 2.0)

    # structured-arg boosts
    if generator:
        gl = generator.lower()
        if gl in {g.lower() for g in doc["applies_to"]["generators"]}:
            score += 5.0
        elif not doc["applies_to"]["generators"]:
            score += 0.5  # generic docs still apply
    if env:
        el = env.lower()
        if el in {e.lower() for e in doc["applies_to"]["envs"]}:
            score += 3.0

    return score


# ── public API (wrapped as MCP tools in server.py) ────────────────────

def search_knowledge(
    query: str | None = None,
    decision_point: str | None = None,
    generator: str | None = None,
    env: str | None = None,
    limit: int = 8,
) -> list[dict[str, Any]]:
    """Score the knowledge pack against the query + optional filters and return
    lean rows. See the module docstring / the server tool docstring for the
    contract. An empty query lists the (filtered) corpus, newest/most-trusted
    first — use that to browse what knowledge exists."""
    docs = _iter_docs()
    if decision_point:
        dp = decision_point.lower()
        docs = [d for d in docs if d["decision_point"].lower() == dp]

    q_tokens = _expand_query(query)
    trust_rank = {"curated": 0, "vetted": 1, "draft": 2}

    scored: list[tuple[float, dict[str, Any]]] = []
    for d in docs:
        s = _score(d, q_tokens, generator, env)
        if q_tokens and s <= 0:
            continue  # a real query that matches nothing → drop
        scored.append((s, d))

    if q_tokens:
        scored.sort(key=lambda x: (-x[0], trust_rank.get(x[1]["trust"], 3), x[1]["title"]))
    else:
        # browse mode: most-trusted then title
        scored.sort(key=lambda x: (trust_rank.get(x[1]["trust"], 3), x[1]["title"]))

    rows: list[dict[str, Any]] = []
    for s, d in scored[: max(1, int(limit))]:
        rows.append(
            {
                "doc_id": d["doc_id"],
                "title": d["title"],
                "decision_point": d["decision_point"],
                "trust": d["trust"],
                "source": d["source"],
                "applies_to": d["applies_to"],
                "snippet": _snippet(d["body"]),
                "score": round(s, 2),
            }
        )
    return rows


def get_knowledge_doc(doc_id: str) -> dict[str, Any]:
    """Return the FULL knowledge doc (frontmatter + body) for a doc_id from a
    search_knowledge row. Progressive disclosure: fetch full text only for the
    1–3 docs you actually need, paralleling search_runs → extract_run_recipe."""
    target = (doc_id or "").strip()
    for d in _iter_docs():
        if d["doc_id"] == target or d["path"] == target or Path(d["path"]).stem == target:
            return {"ok": True, **d}
    return {
        "ok": False,
        "error": f"no knowledge doc with id '{doc_id}' under {KNOWLEDGE_ROOT}",
        "available": [d["doc_id"] for d in _iter_docs()],
    }
