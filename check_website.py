r"""Check the MDC website search (phone app, step 3) and pick the "I don't know" score.

Runs a few questions the website should answer and a few it should not, and prints
the best search score for each. A good SKY_WEB_MIN_SCORE sits between the two groups.

Run from the TTS_STT folder (the Sky server does not need to be running):
  & "..\..\TTS\.venv\Scripts\python.exe" check_website.py
  & "..\..\TTS\.venv\Scripts\python.exe" check_website.py "How do I apply?"   (also asks Ollama)
"""
import sys
import time

import website_answers as wa

ON_TOPIC = [
    "How do I apply to Miami Dade College?",
    "Where is the Kendall Campus?",
    "How do I get a parking permit?",
    "How do I pay tuition?",
    "When is the last day to drop a class?",
    "Does MDC offer a nursing program?",
    "How do I contact financial aid?",
]
OFF_TOPIC = [
    "What is the weather in Paris today?",
    "Who won the World Cup?",
    "How do I bake sourdough bread?",
    "What is the capital of Australia?",
    "Can you recommend a good movie?",
]


def main():
    web = wa.WebsiteAnswers()
    started = time.monotonic()
    web.load()
    if web.state != "ready":
        sys.exit(f"Website search is {web.state}: {web.error}")
    s = web.status()
    print(f"Loaded {s['chunks']} chunks from {s['pages']} pages (crawled {s['crawled']}) "
          f"in {time.monotonic() - started:.1f} s from {web.index_dir}\n")

    if len(sys.argv) > 1:
        question = " ".join(sys.argv[1:])
        result = web.answer(question)
        print("Question:", question)
        print("Answer:  ", result["answer"])
        print("Why:     ", result.get("reason"), f"(best score {result['top_score']}, threshold {web.min_score})")
        for src in result["sources"]:
            print(f"  {src['score']:.3f}  {src['title']}  {src['url']}")
        return

    def best(question):
        top = web.search(question)[0]
        return top["score"], web.titles.get(top["url"], top["url"])

    groups = {}
    for name, questions in (("Should answer", ON_TOPIC), ("Should say I don't know", OFF_TOPIC)):
        print(name)
        groups[name] = []
        for q in questions:
            score, title = best(q)
            groups[name].append(score)
            print(f"  {score:.3f}  {q:<45} -> {title[:60]}")
        print()
    low_good = min(groups["Should answer"])
    high_bad = max(groups["Should say I don't know"])
    print(f"Lowest on-topic score {low_good:.3f}, highest off-topic score {high_bad:.3f}. Current threshold {web.min_score:.2f}.")
    if low_good > high_bad:
        print(f"Suggested SKY_WEB_MIN_SCORE: {(low_good + high_bad) / 2:.2f} (halfway between the two groups)")
    else:
        print("The groups overlap: keep the threshold near the highest off-topic score, and Ollama's "
              "\"could not find\" answer catches the rest.")


if __name__ == "__main__":
    main()
