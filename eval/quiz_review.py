# Quiz quality review: generates quizzes through the API and saves them for manual marking
import csv
import sys

import requests

API_URL = "http://localhost:8000"
LETTERS = "ABCD"
OUTPUT_FILE = "eval/quiz_review.csv"


def main():
    document_ids = [int(arg) for arg in sys.argv[1:]]
    if not document_ids:
        sys.exit("Usage: python eval/quiz_review.py <document_id> [document_id ...]")

    rows = []
    for doc_id in document_ids:
        print(f"Generating 10 questions for document {doc_id}...")
        response = requests.post(
            f"{API_URL}/quizzes", json={"document_id": doc_id, "num_questions": 10}, timeout=180
        )
        response.raise_for_status()
        quiz = response.json()

        # Submit placeholder answers only to reveal the correct answers and explanations
        answers = [0] * len(quiz["questions"])
        result = requests.post(
            f"{API_URL}/quizzes/{quiz['quiz_id']}/submit", json={"answers": answers}, timeout=30
        ).json()

        for r in result["results"]:
            rows.append({
                "document_id": doc_id,
                "topic": r["topic"],
                "question": r["question"],
                "options": " | ".join(f"{LETTERS[i]}. {o}" for i, o in enumerate(r["options"])),
                "marked_answer": LETTERS[r["correct_index"]],
                "explanation": r["explanation"],
                "correct (y/n)": "",
                "clear (y/n)": "",
            })

    with open(OUTPUT_FILE, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)

    print(f"Saved {len(rows)} questions to {OUTPUT_FILE}. Open it and fill in the last two columns.")


if __name__ == "__main__":
    main()