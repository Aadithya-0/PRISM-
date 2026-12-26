# 02. Which embedding model should search, and is Laya needed?

**Date:** 2026-12-26. **Status:** done on public data.

## Questions
1. Is MiniLM or EmbeddingGemma better at finding old topics and old chats?
2. Does Laya do better than search, or improve it?
3. Which limits should be used?

## Data

| Dataset | Used for | Amount |
|---|---|---|
| TopiOCQA (CC BY-NC-SA 4.0) | Old, same or new topic | 200 training conversations to choose limits (2,169 messages), 205 test conversations (2,135 messages) |
| LongMemEval-S (MIT) | Finding the right old chat | 40 questions, about 240 user messages searched for each |

- TopiOCQA was written by people for research: one asks, the other answers from Wikipedia. One article is one topic. These aren't chats with an AI assistant.
- **What each is good for:** both are good tests of finding old topics. Neither is a good test of same or new: TopiOCQA's new topics are often closely related to the current one, and LongMemEval has no labels for topic changes.
- **Labels:** TopiOCQA names the article behind each answer. Our script turned those names into same, new or return.
- Test messages by type: 1,463 same, 546 new, 126 return.
- Laya is slow, so it was scored on a sample with similar numbers of each type: 240 training and 366 test messages, including all 126 returns. "Overall" is weighted back to the real mix.

## Setup
- **MiniLM:** all-MiniLM-L6-v2. **Gemma:** embeddinggemma-300m, 8-bit ONNX version, with its search prompts. **Laya:** SDK 0.4.14.
- Intel i9-11900H, 16 GB RAM, CPU only.
- Topics are compared by article title plus the first 600 characters of their text. These stand in for topic cards.
- Ranges in brackets are 95% ranges from resampling whole conversations (or questions).

## Result 1: finding old chats (LongMemEval)

| Found | MiniLM | Gemma |
|---|---|---|
| At least one needed chat, top 1 | 35/40 | 37/40 |
| At least one needed chat, top 5 | 39/40 | 40/40 |
| **All needed chats, top 5** | 31/40 | **38/40** |
| All needed chats, top 10 | 37/40 | 40/40 |

Gemma's lead for all needed chats in the top 5 is 17.5 points (+7.5 to +30).

## Result 2: MiniLM against Gemma on topics (2,135 messages)

| | MiniLM | Gemma |
|---|---|---|
| Right old topic ranked first | 118/126 | 120/126 |
| The same, with 2 or more to choose from | 61/69 | 63/69 |
| Returns to the right old topic | 63% | **76%** |
| Correctly doesn't return | 91% | 91% |
| Limit chosen in training | 0.06 | 0.19 |

Ranking is about equal. Gemma is better at knowing when to return. This table counts "same" and "new" together, for the reason in Result 4.

## Result 3: is Laya needed? (366 messages)
Every method had its limits chosen on the same 240 training messages.

| Method | Old | Same | New | Average |
|---|---|---|---|---|
| Laya, limits PRISM uses now | 21% | 72% | 12% | 35.2% |
| Laya, best limits | 50% | 68% | 2% | 40.3% |
| Larger Laya, all topics in one question | 58% | 19% | 62% | 46.3% |
| The same, with chosen weights | 70% | 64% | 7% | 46.9% |
| MiniLM search only | 63% | 94% | 1% | 52.6% |
| MiniLM search + Laya follow-up | 63% | 90% | 1% | 51.2% |
| Gemma search only | **78%** | 2% | 84% | 54.5% |
| Gemma search + Laya follow-up | **78%** | 2% | 85% | 54.8% |

These averages hide very different behaviour: Gemma's 54.5% comes from calling almost everything new, and MiniLM's 52.6% from calling almost everything the same. See [the breakdown by type](../why-gemma-search.md#4-old-same-and-new-topics-all-together).

| Right old topic ranked first | Of 126 |
|---|---|
| Laya, one topic at a time | 91 |
| Larger Laya, all topics at once | 108 |
| MiniLM | 118 |
| Gemma | 120 |

- **Search beats Laya at its best limits:** by +7.5 to +17.4 points with MiniLM and +9.4 to +19.1 with Gemma.
- **Laya's follow-up check didn't help:** -2.9 to -0.1 points with MiniLM and 0.0 to +0.9 with Gemma.
- **Laya is slow:** 3.3 seconds per message with topics scored one at a time, or 1.1 seconds for the larger model.

## Result 4: what can be told apart at all
This doesn't depend on any limit. 0.5 is guessing and 1 is perfect.

| | MiniLM | Gemma | Laya | Larger Laya |
|---|---|---|---|---|
| Return to an old topic, or not | 0.829 | **0.875** | 0.640 | 0.708 |
| Same topic, or new | 0.569 | 0.544 | 0.430 | 0.564 |

**No method could tell "same" from "new" here.** New topics in TopiOCQA usually grow out of the current one, like a film and then its director. So the limit for staying on a topic can't be chosen from this data, and averages that include it move a lot with small changes.

## Result 5: limits for returning to an old topic

| Model | Limit | Right returns | Correctly doesn't return | Returns made that were right |
|---|---|---|---|---|
| MiniLM | 0.06 | 63% | 91% | 79 of 261 |
| MiniLM | 0.30 | 40% | 96% | 51 of 129 |
| Gemma | 0.19 | 76% | 91% | 96 of 274 |
| Gemma | 0.30 | 52% | 97% | 66 of 136 |

Returns are rare, so many of the returns made are wrong even when 91% of other messages are handled correctly. A higher limit makes fewer wrong returns but misses more real ones. `data/results.txt` has the full tables, including Laya's results at each limit.

## Conclusion
1. **Use Gemma for search.** It is clearly better at finding all the needed chats, and better at deciding when to return to a topic. It took about three times as long as MiniLM on long texts in a speed check.
2. **Laya isn't justified for picking topics.** Search was better in every comparison.
3. **Laya's follow-up check isn't justified by this data.** Experiment 01 found a small gain (5 of 124) on hand-written messages, which didn't appear here.
4. **Start Gemma's return limit at 0.25.** 0.19 finds the most real returns, and 0.30 is safer. Start the limit for staying on a topic at 0.10, a choice made after seeing these results.
5. **Detecting new topics is unsolved.** It needs a different test: see [the options](../why-gemma-search.md#6-tests-for-same-or-new-topic).

## Weaknesses
- TopiOCQA is quiz-like with narrow topics. Everyday chats may differ, especially for new topics.
- **Labels were corrected.** Unanswerable questions have a blank topic, which was first counted as a topic. They are now left out, and results from before the fix were thrown away.
- The range of limits tried was widened after seeing first test results, because MiniLM's best limits were at the edge.
- Only 126 returns and 40 LongMemEval questions, so small gaps mean little.
- LongMemEval checks whether the right chat is found, not whether an answer is correct. Only user messages were searched, cut to 1,000 characters. Questions about assistant replies and questions with no answer were left out.
- Real topic cards written by a language model were not used.

## Files
- `analyse.py` recalculates every result above except the timings, which were recorded during the runs.
- `data/`: scores for each message with the dataset text removed, and `results.txt`, the full output.
- `scripts/`: the scripts that made the scores. `small_test.py` and `small_test_output.txt` are an earlier Gemma and MiniLM comparison on experiment 01's messages, which was a tie (108 and 109 of 124 with 76 extra topics).

## Sources
- Adlakha et al., 2022. TopiOCQA: Open-domain Conversational Question Answering with Topic Switching. https://arxiv.org/abs/2110.00768
- LongMemEval: Benchmarking Chat Assistants on Long-Term Interactive Memory, 2025. https://arxiv.org/abs/2410.10813
