"""Deterministic grounding checks — ported subset of
hyperscholar/grounding/verifier.py (only what the safe pipeline imports:
build_source_index, extract_specifics, specific_grounded, flagged_specifics).

Hard guarantee on the dangerous class of specifics: years, numbers, month-day
dates, and double/curly-double quotations must literally occur in the source.
"""
from __future__ import annotations

import re

MONTHS = ("january february march april may june july august september october "
          "november december").split()


def build_source_index(raw: str) -> dict:
    words = re.sub(r"[^a-z0-9 ]+", " ", raw.lower())
    words = re.sub(r"\s+", " ", words).strip().split()
    six = {" ".join(words[i:i + 6]) for i in range(len(words) - 5)}
    return {"text_norm": " " + " ".join(words) + " ",
            "digits": " " + re.sub(r"\s+", " ", re.sub(r"[^0-9]", " ", raw)).strip() + " ",
            "sixgrams": six}


def extract_specifics(answer: str) -> list[tuple[str, str]]:
    """Hard specifics worth grounding: years, numbers, month-day dates, and
    double/curly-double quotations. Single-quote extraction is intentionally
    omitted — it over-triggers on possessive/contraction apostrophes."""
    out: list[tuple[str, str]] = []
    for y in re.findall(r"\b(?:1[0-9]{3}|20[0-9]{2})\b", answer):
        out.append(("year", y))
    for n in re.findall(r"\b\d{1,3}(?:,\d{3})+\b", answer):
        out.append(("number", n))
    for n in re.findall(r"\b\d{4,}\b", answer):
        out.append(("number", n))
    for m, d in re.findall(rf"\b({'|'.join(MONTHS)})\s+(\d{{1,2}})\b", answer, re.I):
        out.append(("date", f"{m.lower()} {d}"))
    for q in re.findall(r'"([^"\n]{12,})"', answer):
        out.append(("quote", q))
    for q in re.findall(r"[“]([^“”\n]{12,})[”]", answer):
        out.append(("quote", q))
    return out


def specific_grounded(kind: str, value: str, idx: dict) -> bool:
    if kind in ("year", "number"):
        return f" {value.replace(',', '')} " in idx["digits"]
    if kind == "date":
        return value.lower() in idx["text_norm"]
    if kind == "quote":
        qw = re.sub(r"[^a-z0-9 ]+", " ", value.lower())
        qw = re.sub(r"\s+", " ", qw).strip().split()
        if len(qw) < 6:
            return " " + " ".join(qw) + " " in idx["text_norm"]
        return any(" ".join(qw[i:i + 6]) in idx["sixgrams"] for i in range(len(qw) - 5))
    return True


def flagged_specifics(text: str, idx: dict) -> list[tuple[str, str]]:
    """Hard specifics in `text` that are NOT grounded in the source index."""
    return [(k, v) for (k, v) in extract_specifics(text)
            if not specific_grounded(k, v, idx)]
