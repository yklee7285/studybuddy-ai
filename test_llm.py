# Quick check: time the embedding call and the LLM call separately
import time

from api.rag import embeddings, llm

start = time.time()
vector = embeddings.embed_query("test")
print(f"Embedding OK: {len(vector)} numbers in {time.time() - start:.1f}s")

start = time.time()
reply = llm.invoke("Say hi in 3 words")
print(f"LLM OK: {reply.content!r} in {time.time() - start:.1f}s")