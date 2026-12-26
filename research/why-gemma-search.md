# Why PRISM should use Gemma search instead of Laya or MiniLM

**Date:** 2026-12-26. Based on experiments [01](01-topic-picking/report.md), [02](02-embedding-models/report.md) and [03](03-new-or-same-topic/report.md).

## Summary
PRISM's main task here is to recognise when a message needs an earlier, closed topic, and to find the right one.

- **Search is better than Laya at this.** Gemma ranked the right old topic first in 120 of 126 cases, against 91 for Laya as PRISM uses it.
- **Gemma is better than MiniLM,** mainly when a question needs several old chats: it found all of them in its top 5 for 38 of 40 questions, against 31.
- **Gemma also spots clear changes of topic best.** It kept 95% of same-topic messages together and spotted 82% of new topics.
- **Laya is not needed for picking topics.** It stays useful as a comparison method in this research.

## What was compared

| Method | What it does |
|---|---|
| Laya | A decision model. Answers a yes/no question about each old topic separately |
| Larger Laya | Picks from all topics in one question |
| MiniLM (all-MiniLM-L6-v2) | An embedding model. Scores how close two texts are in meaning |
| Gemma (embeddinggemma-300m, 8-bit) | A larger embedding model, used with its search prompts |

| Data | Amount | Who wrote it |
|---|---|---|
| TopiOCQA | 205 test conversations, 2,135 messages, 126 of them returning to an old topic | People, for research |
| LongMemEval-S | 40 questions, each searching about 240 user messages | A public benchmark |
| Our own set | 124 messages | Claude, the AI assistant used in development |

On TopiOCQA, each method's limits were chosen on separate training conversations. LongMemEval only ranks chats, so it uses no limits. Ranges in brackets are 95% ranges.

## What each test can and can't tell us

| Test | Old topic | Same topic | New topic | Why |
|---|---|---|---|---|
| **TopiOCQA** | **Good** | Weak | Weak | People often return to an earlier article without naming it. But "new" often means a closely related article |
| **LongMemEval** | **Good**, in long histories | Not tested | Not tested | It marks which old chats hold the answer, among about 50. It has no labels for topic changes |
| **Joined TopiOCQA** (experiment 03) | Not its purpose | **Good** | **Good**, for clear changes | Unrelated conversations are joined, so each join is a certain new topic |
| **Our own set** | Fair | Fair | Fair | It covers all three with clearly different topics, but it is small and written by an AI assistant |

**Why these tests matter for PRISM**
- **Old topics matter most.** If PRISM misses one, the model answers without information the user already gave. Both public tests cover this.
- **TopiOCQA tests the topic decision;** LongMemEval tests the search behind it, at a scale closer to a long chat.
- **Same or new** is tested separately with joined conversations. See [section 6](#6-same-or-new-topic).

### How TopiOCQA is labelled
The dataset names the Wikipedia article behind each answer. Our script turns those names into old, same or new by comparing them in order. From one conversation:

| Question | Article (from the dataset) | Our label |
|---|---|---|
| who are the members of the band u2 | U2 | (first) |
| where is this band from ? | U2 | Same |
| when was the above album released ? | Boy (album) | New |
| who is the lead singer of the band ? | U2 | Old |
| what is he's full name ? | Bono | New |

Rows in between are left out. Most people would call all of this one topic, which is why the "new" and "same" scores below look so poor.

## 1. Does it find the right closed topic?
TopiOCQA, all 126 messages that return to an old topic:

| Method | Ranked first | In the top 2 |
|---|---|---|
| Laya | 91 (72%) | 117 (93%) |
| Larger Laya, all topics at once | 108 (86%) | 120 (95%) |
| MiniLM | 118 (94%) | 126 (100%) |
| **Gemma** | **120 (95%)** | **126 (100%)** |

With three or more old topics to choose from (32 cases), the right one ranked first 13 times with Laya, 25 with the larger Laya, and 27 with both MiniLM and Gemma.

Gemma's lead for ranking first:
- over Laya: 23 points (+15 to +32)
- over the larger Laya: 10 points (+2 to +17)
- over MiniLM: 2 points (-3 to +6), too small to count

## 2. Does it know when to go back?
How well each score separates "needs an old topic" from "doesn't", whatever limit is used. 0.5 is guessing and 1 is perfect. TopiOCQA, 366 sampled messages, counting only those with an old topic to choose:

| Laya | Larger Laya | MiniLM | Gemma |
|---|---|---|---|
| 0.640 | 0.708 | 0.829 | **0.875** |

On all 2,135 messages, with limits chosen in training:

| | MiniLM (0.06) | Gemma (0.19) |
|---|---|---|
| Returned to the right old topic | 63% | **76%** |
| Correctly didn't return | 91% | 91% |

## 3. Does it find old chats in a very long history?
LongMemEval, 40 questions with about 50 old chats each. Laya was not run here.

| | MiniLM | Gemma |
|---|---|---|
| A needed chat ranked first | 35 | 37 |
| All needed chats in the top 3 | 28 | **35** |
| All needed chats in the top 5 | 31 | **38** |
| All needed chats in the top 10 | 37 | **40** |

Gemma's lead for all needed chats in the top 5 is 17.5 points (+7.5 to +30).

## 4. Old, same and new topics, all together
Every TopiOCQA message is one of three types, worked out from the dataset's article names:

| Type | Meaning | Correct if the method |
|---|---|---|
| Old | Goes back to a closed topic | Returns to that exact topic |
| Same | Stays on the current topic | Stays |
| New | Starts a topic not seen before | Opens a new one |

366 test messages: 126 old, 120 same, 120 new. Each method used its best limits from the same 240 training messages.

| Method | Old | Same | New | Average |
|---|---|---|---|---|
| Always answer "same" (baseline) | 0% | 100% | 0% | 33.3% |
| Laya, limits PRISM uses now | 21% | 72% | 12% | 35.2% |
| Laya, best limits | 50% | 68% | 2% | 40.3% |
| Larger Laya, all topics at once | 58% | 19% | 62% | 46.3% |
| Larger Laya, best weights | 70% | 64% | 7% | 46.9% |
| MiniLM search | 63% | 94% | 1% | 52.6% |
| MiniLM search + Laya follow-up check | 63% | 90% | 1% | 51.2% |
| Gemma search | **78%** | 2% | 84% | 54.5% |
| Gemma search + Laya follow-up check | **78%** | 2% | 85% | 54.8% |

"Average" is the plain average of the three columns, so each type counts equally. **Don't read it alone.** Gemma's 54.5% comes from calling almost everything new, and MiniLM's 52.6% from calling almost everything the same.

### Same or new depends almost entirely on the limit
A second limit decides between same and new: how close the message must be to the current topic to stay on it. Gemma on all 2,135 test messages:

| Stay limit | Old | Same | New | Average | Overall correct |
|---|---|---|---|---|---|
| 0.10 | 78% | 90% | 3% | 56.9% | 67.0% |
| 0.20 | 78% | 70% | 21% | 56.0% | 57.6% |
| 0.30 | 78% | 35% | 56% | 56.4% | 43.0% |
| 0.40 | 78% | 12% | 77% | 55.8% | 32.8% |
| 0.50 | 78% | 3% | 84% | 54.9% | 28.1% |

"Old" stays at 78%, while "same" and "new" just trade places. The scores barely separate those two: 0.544 for Gemma, 0.569 for MiniLM, 0.430 for Laya and 0.564 for the larger Laya, where 0.5 is guessing. MiniLM shows the same pattern.

The likely reason is that new topics in TopiOCQA usually grow out of the current one, like a film and then its director. **When topics are clearly unrelated, it is much easier:** on our own 124 messages, MiniLM with topic cards and no Laya spotted 40 of 42 new topics and kept 25 of 33 on the same topic. That set is small and written by an AI assistant.

### What the mistakes were
Of the 126 old-topic messages:

| Method | Right old topic | Wrong old topic | Stayed on the current one | Opened a new one |
|---|---|---|---|---|
| Laya, limits PRISM uses now | 27 | 12 | 56 | 31 |
| Laya, best limits | 63 | 26 | 34 | 3 |
| Larger Laya, best weights | 88 | 17 | 21 | 0 |
| MiniLM search | 79 | 5 | 42 | 0 |
| **Gemma search** | **98** | **3** | 1 | 24 |

When search goes back to a topic, it rarely picks the wrong one. Laya does so much more often.

### Does adding Laya to search help?
Its follow-up check changed Gemma's average by 0.0 to +0.9 points, and MiniLM's by -2.9 to -0.1. No useful gain.

### Which stay limit to use
This data can't settle it. Experiment 03 can: see [section 6](#6-same-or-new-topic).

## 5. Cost

| | Time | Memory seen during the runs |
|---|---|---|
| Laya | 3.3 s per message, one topic at a time | About 5 GB as PRISM loads it, 2.9 GB with one model |
| Larger Laya | 1.1 s per message | About 2 GB |
| MiniLM | 0.04 s per text | Not measured alone |
| Gemma | 0.03 s for a short question, about 0.1 s for longer text | About 1.5 GB |

Measured on a laptop CPU (Intel i9-11900H). Search times are for texts processed in batches; a single message on its own takes longer. Memory is approximate.

## 6. Same or new topic
[Experiment 03](03-new-or-same-topic/report.md) joined unrelated TopiOCQA conversations at random: 205 new and 205 same-topic test messages. Each method used its best limits from training.

| Method | Same | New | Average |
|---|---|---|---|
| **Gemma** (0.16) | 89% | 88% | **88.5** |
| Gemma + Laya when unsure | 89% | 88% | 88.5 |
| Small Laya only | 84% | 71% | 77.3 |
| MiniLM | 84% | 68% | 75.9 |
| Larger Laya only | 66% | 71% | 68.5 |

**PRISM uses 0.14**, which splits fewer conversations: 95% same, 82% new. When a message moved to a *related* subject, Gemma stayed on the topic 91% of the time.

### Tests that could follow
Only the first has been run. Licences are as given on the dataset pages.

| Test | What it has | Good for | Weak point |
|---|---|---|---|
| **Joined TopiOCQA** (done) | Unrelated TopiOCQA conversations joined together, so each join is a certain new topic. The method comes from Sinha et al., 2026 | Clear changes of subject. We already have the data | The joins are artificial and sudden |
| **TIAGE** | 500 everyday chats with topic changes marked by people (MIT) | Natural, gradual changes | Chats between two people, not with an assistant. Its annotators agreed only moderately (0.479) |
| **DialSeg711** | 711 conversations made by joining single-topic dialogues (MIT) | A second set of clear changes | Artificial, and mostly task requests such as bookings |
| **SuperDialseg** | About 9,500 conversations based on documents (Apache 2.0) | Size | Topics come from document sections, so they may be narrow like TopiOCQA's |
| **The team's own chats** | Not collected yet | Closest to real use | Needs 5 to 10 chats, labelled by hand |

**Next:** TIAGE for natural changes, then the team's own chats.

**This is hard for large models too.** On joined TopiOCQA, Sinha et al. report a score for spotting new topics (F1, where 1 is perfect) of 0.695 for GPT-4o, 0.546 for a 12B Gemma 3 chat model and 0.973 for o3. That Gemma is a different model from the embedding model used here. Our test is built differently, so the scores can't be compared directly.

## Limits to start with

| Limit | Decides | Value | If it is too high |
|---|---|---|---|
| Return limit | Go back to the best old topic? It must also beat the current topic | 0.25 | Misses old topics: at 0.50 only about 2% of returns are right |
| Stay limit | If not, stay on the current topic? | 0.14 | Calls follow-ups "new": at 0.50 only 3% of "same" messages stay |

If neither is met, PRISM opens a new topic. These are for Gemma only. At a return limit of 0.25, Gemma went back to the right old topic about 67% of the time. The most similar old topic's pages are brought in whatever its score, as long as they fit.

## Why Laya isn't needed
- **It answers a different kind of question.** Finding the closest topic is about similarity. Laya judges each topic alone, so its scores don't compare well between topics. Showing it all topics at once helped (91 to 108 of 126), but search still did better.
- **Better limits don't fix it.** Even at its best limits it stayed behind search.
- **It costs more** time and memory.

**Where Laya did help:** on our own 124 messages, its follow-up check raised "stay on the topic" from 25 to 30 of 33, mostly on replies like "why?" and "ok do that". Experiments 02 and 03 didn't confirm this.

## Why Gemma over MiniLM
- **It finds more of what is needed** when an answer is spread over several chats, which is L3's job in PRISM.
- **It separates relevant from irrelevant topics better,** so its limit is more useful.
- **It accepts longer text:** up to about 2,000 tokens, against about 256 for MiniLM.

Likely reasons are its larger size and its separate prompts for questions and documents. We didn't test these reasons.

MiniLM is still a good choice where speed or memory matters most. The two are about equal at ranking a single topic.

## Conclusion
Use Gemma both to find the closest closed topic and to search old pages in L3. Always bring in the most similar topic, so a low score can't hide it. Start the limit for going back to a topic at 0.25: 0.19 finds more real returns, and 0.30 makes fewer wrong ones. Set the limit for staying on a topic to 0.14.

## What this doesn't show
- **Not tested on real users.** TopiOCQA conversations are quiz-like and have few old topics each.
- **Gradual topic changes are unsolved.** Clear changes work, but every method was close to guessing when the new subject was related (0.43 to 0.57).
- **Many returns made are wrong.** At 0.19, 96 of Gemma's 274 returns were right; at 0.30, 66 of 136.
- **Answers weren't checked,** only whether the right topic or chat was found.
- **Topic cards were stand-ins:** the article title and the start of its text.
- **The 0.25 starting limit is a compromise,** and must be checked on real chats.

## Reproducing the numbers
```
python research/01-topic-picking/analyse.py
python research/02-embedding-models/analyse.py
python research/03-new-or-same-topic/analyse.py
```
Times and memory were recorded during the runs and aren't recalculated.

## Sources
- TopiOCQA: https://arxiv.org/abs/2110.00768
- LongMemEval: https://arxiv.org/abs/2410.10813
- EmbeddingGemma: https://huggingface.co/google/embeddinggemma-300m
- Sinha et al., 2026. Beyond Continuity: Challenges of Context Switching in Multi-Turn Dialogue with LLMs: https://arxiv.org/abs/2605.09268
- TIAGE: https://arxiv.org/abs/2109.04562
- SuperDialseg, which also describes DialSeg711: https://arxiv.org/abs/2305.08371
