"""One-off: ingest Dr. Liu's DTS409TC (Reinforcement Learning) course material
into the real dev DB, under the existing xjtlu institution. Run once; not a
general tool. Uses the real FastAPI app in-process (TestClient) so the normal
upload/structure pipeline runs exactly as it would over real HTTP.

Skips Lecture2_design_prune_V2.pdf — a near-duplicate of Lecture2_slides.pdf
(same Lecture 2 opening content; see conversation notes), kept out to avoid
diluting/duplicating the topic map.
"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient

from api.app import app

SRC_DIR = Path("schola_runtime/incoming/dts409tc")
FILES = [
    "L10_v7 (1).pdf", "L11_v3_improved (1) (1).pdf",
    "L12_Offline_RL_reconstructed (1).pdf", "L13_reconstructed_frontiers_RL (1).pdf",
    "Lecture1_slides.pdf", "Lecture2_slides.pdf", "Lecture4_Slides.pdf",
    "Lecture5_v7_with_scriptV3.pdf", "Lecture7_v2.pdf", "Lecture8_ActorCritic.pdf",
    "Lecture9_final_pdf.pdf", "Week3_LectureSlides_V2.pdf", "Week6Slide.pdf",
]
CORPUS_NAME = "DTS409TC - Reinforcement Learning and its Application"


def _auth(t):
    return {"Authorization": f"Bearer {t}"}


def main():
    password = os.environ.get("DEV_TEACHER_PASSWORD")
    if not password:
        print("Set DEV_TEACHER_PASSWORD (the claude@anthropic.com dev account's "
              "password) before running this script.")
        sys.exit(1)
    with TestClient(app) as c:
        tok = c.post("/auth/login", json={"email": "claude@anthropic.com",
                                          "password": password}).json()["access_token"]

        existing = c.get("/teacher/corpuses", headers=_auth(tok)).json()
        hit = next((x for x in existing if x["name"] == CORPUS_NAME), None)
        if hit and hit["document_count"] >= len(FILES):
            corpus_id = hit["id"]
            print(f"Reusing already-fully-ingested corpus id={corpus_id} "
                 f"(docs={hit['document_count']}) — skipping upload/structure.")
        else:
            if hit:
                # No per-file listing endpoint exists to resume granularly —
                # a partial corpus here means a previous run was interrupted;
                # safest is a human looking at it, not a guessed re-upload.
                print(f"Corpus id={hit['id']} exists but only has "
                     f"{hit['document_count']}/{len(FILES)} docs — stopping "
                     f"rather than guessing which files are missing.")
                sys.exit(1)
            r = c.post("/teacher/corpuses", json={"name": CORPUS_NAME,
                                                  "rag_strategy": "vector"},
                      headers=_auth(tok))
            r.raise_for_status()
            corpus_id = r.json()["id"]
            print(f"Created corpus id={corpus_id}")

            for fname in FILES:
                path = SRC_DIR / fname
                t0 = time.time()
                with path.open("rb") as fh:
                    r = c.post(f"/teacher/corpuses/{corpus_id}/documents",
                              files={"file": (fname, fh, "application/pdf")},
                              data={"category": "textbook"},
                              headers=_auth(tok))
                if r.status_code != 202:
                    print(f"  FAILED {fname}: {r.status_code} {r.text[:300]}")
                    sys.exit(1)
                # TestClient runs BackgroundTasks inline before POST returns, so
                # by the time we're here ingestion of THIS file already finished.
                status = c.get(f"/teacher/corpuses/{corpus_id}", headers=_auth(tok)).json()
                print(f"  {fname}: status={status['status']} "
                     f"docs={status['document_count']} ({time.time()-t0:.1f}s)")

            print("\nRebuilding structure from ALL uploaded files...")
            r = c.post(f"/teacher/corpuses/{corpus_id}/structure", headers=_auth(tok))
            print("structure:", r.status_code, r.json())

        final = c.get(f"/teacher/corpuses/{corpus_id}", headers=_auth(tok)).json()
        print("\nFinal corpus state:", final)

        if "--experiment" in sys.argv:
            print("\nCreating the 4-arm experiment (vector/cograg_safe/hyperrag/no_rag)...")
            r = c.post("/teacher/experiments",
                      json={"corpus_id": corpus_id,
                           "name": "DTS409TC RAG-strategy comparison",
                           "arms": ["vector", "cograg_safe", "hyperrag", "no_rag"]},
                      headers=_auth(tok))
            print("experiment:", r.status_code, r.json())


if __name__ == "__main__":
    main()
