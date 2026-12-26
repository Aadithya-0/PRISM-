# 01. Why PRISM uses similarity search plus Laya to pick topics

**Date:** 2026-12-26. **Status:** done on a small set.

> **Update from [experiment 02](../02-embedding-models/report.md):** public data confirmed that search finds old topics better than Laya. It did **not** confirm the gain from Laya's follow-up check, so that part of the proposed design is withdrawn.

## Question
For each message PRISM must return to an old topic, stay on the current one, or open a new one. Laya made this decision, and old topics often scored below its limit. What works better?

## Data
- **Set A:** 76 messages, used to choose limits.
- **Set B:** 48 messages in 12 situations (typos, short replies, similar-sounding topics and so on), used to check them.
- By type, A and B together: 49 return, 42 new, 33 same.
- The messages, topics and labels were written by Claude, the AI assistant used in development, not collected from users.
- **What it is good for:** comparing design ideas quickly, and checking clear changes of subject, which TopiOCQA in experiment 02 covers poorly. It can't show how well PRISM would do with real users.

## Setup
Laya SDK 0.4.14 and all-MiniLM-L6-v2, on a laptop CPU (Intel i9-11900H, 16 GB RAM). Similarity is cosine similarity. A message counts as correct only if the decision is right and, for a return, the topic is too.

## Result 1: the rules compared

| Rule | Set A (/76) | Set B (/48) |
|---|---|---|
| Laya as used in PRISM | 56 | 22 |
| Lower Laya limit | 58 | 21 |
| Accept a clear lead | 58 | 23 |
| Laya first, search as second opinion | 62 | 24 |
| Second opinion, and search can veto Laya | 72 | 43 |
| **Search picks the topic, Laya judges follow-ups** | **72** | **43** |
| Search only, no Laya | 69 | 41 |
| Laya and search scores combined | 70 | 39 |

"Search" here compares the message with chunks of each topic's pages. Changing Laya's limits barely helped. Letting search pick the topic did.

## Result 2: many topics and long pages
Correct out of 124, at a limit of 0.3:

| Compared with | Few topics | 76 extra topics | Long pages | Long pages, 30 extra topics |
|---|---|---|---|---|
| Page chunks | 109 | 105 | 89 | 85 |
| **Topic cards** | **111** | **104** | **111** | **111** |

A card stays short however long its topic gets, so long pages don't affect it.

## Result 3: the card limit, with 76 extra topics

| Limit | Right old topic passes | New message wrongly passes |
|---|---|---|
| 0.20 | 43/49 | 29/42 |
| 0.25 | 41/49 | 15/42 |
| **0.30** | **41/49** | **4/42** |
| 0.35 | 35/49 | 1/42 |
| 0.40 | 26/49 | 0/42 |
| 0.50 | 13/49 | 0/42 |

This limit belongs to MiniLM. Another model needs its own.

## Result 4: showing Laya all topics at once (set B)

| Method | Correct (/48) |
|---|---|
| One question per topic (now) | 22 |
| One question with all topics, English model, 512 tokens | 20 |
| One question with all topics, larger model, 1,024 tokens | 33 |
| Topic cards, Laya for follow-ups | 42 |

The right old topic ranked first in 13 of 22 returns with Laya's separate scores, and 21 of 22 with cards.

## Result 5: what each part adds
All 124 messages, few topics, topic cards at a limit of 0.3:

| Method | Return to old | New topic | Stay on topic | Total |
|---|---|---|---|---|
| Laya only | 30/49 | 31/42 | 17/33 | 78/124 |
| Search only | 41/49 | 40/42 | 25/33 | 106/124 |
| **Search + Laya follow-up check** | **41/49** | **40/42** | **30/33** | **111/124** |

"Search only" was given its best limit for this set (0.1), so the comparison doesn't favour the combined method.

Adding Laya fixed 7 messages and broke 2. Four of the seven name no subject at all: "ok do that", "why?", "can you explain that more" and "ok and how long does it take?".

## Conclusion: why both parts are needed
- **Search finds the old topic.** Which topic is closest in meaning is a similarity question, and the search model was trained on similarity. Its scores can be compared across topics. Laya scores each topic separately, and its scores proved unreliable for ranking them.
- **Laya recognises follow-ups.** A message like "why?" shares almost no meaning with its topic's text, so similarity can miss it. Laya reads it together with the last exchange.
- **Laya's gain is small:** 5 messages here, and 2 on set B in Result 1. The gain from search is much larger. Laya's place should be checked again on public data.

**Design proposed at the time:** topic cards pick the old topic at 0.3 or more, and Laya only judges follow-ups. Experiment 02 replaced this with Gemma search, its own limits and no Laya.

## Weaknesses
- The set is small, and written by the same assistant that built the methods.
- **The card rule and its 0.3 limit were chosen using all 124 messages**, so 111/124 and 42/48 are optimistic. In Result 1, limits were chosen on set A only.
- Topic cards were handwritten, not generated from real chats.
- Extra topics were invented, and long pages were padded with Python documentation.
- Each case is one message after one exchange, not a full conversation.

## Files
- `analyse.py` recalculates every table above.
- `data/`: `lead.json` (set A), `situ.json` (set B), `scale.json` (Results 2, 3 and 5), `once.json` (Result 4), `best.json` (chosen limits).
- `scripts/`: the original test scripts, kept as a record. They expect the folder layout they were first run in.
