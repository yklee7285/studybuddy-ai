# Retrieval evaluation: checks whether search finds a page that answers each question
import json
import time
from pathlib import Path

from api.rag import vector_store

K = 4  # same number of chunks the chat uses
QUESTIONS_FILE = Path("eval/questions.json")


def is_match(chunk, case) -> bool:
    """A chunk counts if it comes from the expected file and one of the accepted pages."""
    if chunk.metadata.get("filename") != case["filename"]:
        return False
    pages = case.get("pages")  # several pages are accepted when slides repeat the same content
    return not pages or chunk.metadata.get("page") in pages


def main():
    cases = json.loads(QUESTIONS_FILE.read_text(encoding="utf-8"))
    hits, reciprocal_ranks, times = 0, [], []

    for case in cases:
        start = time.time()
        chunks = vector_store.similarity_search(case["question"], k=K)
        times.append(time.time() - start)

        rank = next((i + 1 for i, c in enumerate(chunks) if is_match(c, case)), None)
        hits += rank is not None
        reciprocal_ranks.append(1 / rank if rank else 0)

        retrieved = [c.metadata.get("page") for c in chunks]
        status = f"HIT  (rank {rank})" if rank else "MISS          "
        print(f"{status}  pages {retrieved}  {case['question'][:60]}")

    total = len(cases)
    print("\n---------- Results ----------")
    print(f"Hit rate @{K}:        {hits}/{total} ({hits / total:.0%})")
    print(f"Mean reciprocal rank: {sum(reciprocal_ranks) / total:.2f}")
    print(f"Average search time:  {sum(times) / total:.2f}s")


if __name__ == "__main__":
    main()