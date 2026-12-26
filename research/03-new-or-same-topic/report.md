# Experiment 03: can PRISM tell a new topic from the same one?

**Date:** 2026-12-26. **Data:** TopiOCQA, with unrelated conversations joined together.

## Answer
Yes, when the subject clearly changes. Gemma search does it best, and Laya adds nothing.

- **Gemma with a stay limit of 0.14** kept 95% of same-topic messages together and spotted 82% of new topics.
- **Laya alone** was worse at its own best limits: 84% and 71%. The larger Laya got 66% and 71%.
- **Adding Laya to Gemma** changed no average score at the best limits.
- **Small steps to a related subject** are still mostly treated as the same topic.

## Why this test was needed
In [experiment 02](../02-embedding-models/report.md) every method was close to guessing at same or new. There, "new" often meant a closely related article, such as a film and then its director. This test uses topic changes that are certain.

## How it was built
A script picks everything at random with fixed seeds. Nothing was chosen by hand.

| Type | How it is made | Training | Test |
|---|---|---|---|
| New | Cut a conversation at a random point and join the first question of another. The two share no Wikipedia article | 150 | 205 |
| Same | A random message about the same article as the one before it | 150 | 205 |
| Related | A random message that moves to an article not seen before in that conversation. Reported, not graded | - | 193 |

- Limits were chosen on training conversations. The results come from separate test conversations.
- The rules and the analysis were written before any scores were seen. One check was added afterwards and is marked below.
- "Same" is wrong if the method opens a new topic or goes back to an old one.
- Closeness to the current topic is measured as PRISM does: the better of the last exchange and the first 60 characters of the topic.
- For going back to an old topic, Gemma used PRISM's limit (0.25) and MiniLM its limit from experiment 02 (0.06). Laya alone was not given that option, so it couldn't make that mistake.

## Results

### How well the scores separate same from new
Whatever limit is used. 0.5 is guessing and 1 is perfect.

| Gemma | MiniLM | Small Laya | Larger Laya |
|---|---|---|---|
| **0.972** | 0.945 | 0.850 | 0.768 |

### With each method's best limits from training

| Method | Same | New | Average | F1 for new |
|---|---|---|---|---|
| **Gemma** (0.16) | 89% | 88% | **88.5** | 0.900 |
| Gemma + pointing-word rule (0.22) | 90% | 91% | 90.7 | 0.923 |
| Gemma + Laya when unsure, either size | 89% | 88% | 88.5 | not calculated |
| Small Laya only (0.06) | 84% | 71% | 77.3 | 0.757 |
| MiniLM (0.14) | 84% | 68% | 75.9 | 0.760 |
| Larger Laya only (0.30) | 66% | 71% | 68.5 | 0.692 |

Gemma's lead in the average, with 95% ranges:
- over small Laya: +6.6 to +15.9 points
- over larger Laya: +14.9 to +25.4
- over MiniLM: +8.3 to +16.8. Part of this is MiniLM's low return limit, which sent 36 of 205 new topics to an old one. Gemma sent none

### Each limit, same / new

| Gemma | | Small Laya | | Larger Laya | | MiniLM | |
|---|---|---|---|---|---|---|---|
| 0.05 | 97 / 17 | 0.02 | 96 / 41 | 0.10 | 100 / 9 | 0.05 | 94 / 40 |
| 0.10 | 97 / 58 | 0.04 | 89 / 59 | 0.20 | 94 / 38 | 0.10 | 89 / 60 |
| **0.14** | **95 / 82** | 0.06 | 84 / 71 | 0.30 | 66 / 71 | 0.14 | 84 / 68 |
| 0.16 | 89 / 88 | 0.10 | 49 / 91 | 0.40 | 39 / 88 | 0.20 | 75 / 78 |
| 0.20 | 77 / 95 | 0.20 | 22 / 99 | 0.50 | 13 / 98 | 0.30 | 52 / 81 |
| 0.30 | 39 / 100 | 0.30 | 13 / 99 | 0.70 | 0 / 100 | 0.40 | 32 / 82 |

### Moves to a related subject
At 0.14, Gemma stayed on the topic for 91% of these, opened a new one for 5% and went back to an old one for 5% (rounded).

For PRISM this is mostly acceptable: a film and its director can share one topic. It does mean a chat that drifts slowly can become one large topic.

## Two ideas that were not adopted

- **Laya when unsure.** Laya was asked only when Gemma was about to open a new topic. Training chose limits so strict that Laya didn't change the average. With the "split at most 10%" rule, the small Laya still added nothing meaningful and the larger one lowered the average from 88.3 to 84.6.
- **Simple word rules.** Staying on the topic for short messages with words like "it" or "they" gave +2.2 points, but the range is -1.0 to +5.4, so it may be chance. It could also mislead here, because opening questions rarely use such words. A rule for messages that name no subject ("why?") matched only 1 of 150 training messages of each type, so this data can't test it.

## Which limit PRISM uses
**0.14**, up from 0.10. Training picked it under a rule set beforehand: split at most 10% of same-topic messages. At 0.10, only 58% of new topics were spotted.

0.16 had the best average in training. It spots more new topics (88%) but splits more conversations (11% of same-topic messages handled wrongly, against 5%).

## Second check: our own 124 messages
The hand-written messages from experiment 01, scored with Gemma:

| Stay limit | Right old topic | New | Same | Total |
|---|---|---|---|---|
| 0.10 | 46 of 49 | 26 of 42 | 29 of 33 | 101 |
| **0.14** | 46 of 49 | 33 of 42 | 29 of 33 | 108 |
| 0.16 | 46 of 49 | 39 of 42 | 28 of 33 | 113 |
| 0.20 | 46 of 49 | 40 of 42 | 27 of 33 | 113 |

This small set favours a slightly higher limit. If PRISM merges unrelated subjects in real chats, try 0.16 next.

## Was the test too easy?
Opening questions rarely contain words like "it", which could give new topics away. After seeing the results, we repeated the test using only messages without such words (52 same, 192 new). Gemma's separation was 0.970, almost unchanged, and small Laya's was 0.845.

## What this doesn't show
- **The changes are sudden.** Real people often drift between subjects.
- **Not real users.** The questions are quiz-like, and the test was not run on chats with an assistant.
- **Unrelated pairs aren't guaranteed.** We read the article names of 40 random joins and none looked clearly related.
- **Old topics had an advantage:** their cards were the article title and the start of its text, not cards written by PRISM.
- **The limits fit only this Gemma model.**
- **Published F1 scores aren't comparable.** Sinha et al. (2026) also join TopiOCQA conversations, but their test is built differently.
- **TIAGE was not run.** It is the next step for gradual changes.

## Reproducing
```
python research/03-new-or-same-topic/analyse.py
```
Output: `data/results.txt`. To rebuild the scores, put TopiOCQA in `.prism/datasets/`, then run `scripts/build.py`, `scripts/search_scores.py` (MiniLM, Gemma) and `scripts/laya_scores.py` (small, large) from the project root.

**Sources:** TopiOCQA https://arxiv.org/abs/2110.00768 (CC BY-NC-SA 4.0; no dataset text is stored here). Joining method: Sinha et al., 2026, https://arxiv.org/abs/2605.09268
