# Jev vs a low-cost chat model for the Meow Chess quiz — evaluation report

Date: 2026-10-11 (live run) · Repo: `/Users/Shost2/Desktop/rust-maxxing/chess-coach` · Player: `julius201`
Files written by this evaluation: `jev-comparison/cases.json`, `jev-comparison/results.json`,
`jev-comparison/evaluate.py`, `jev-comparison/report.md`. No app code was changed; all existing
work is untouched. No secrets appear anywhere: no API keys, no grant tokens, no credential-bearing
URLs (the grant token existed only in the evaluator process's memory and was never written to disk,
logs, or output).

## Outcome

**Live evaluation completed successfully.** After the Touch ID approval, the scoped 10-hour Keysrs
grant was minted, and the full controlled comparison ran: readiness check, protocol canaries, then
**12 frozen quiz cases scored against both models** — one request per case per model, sequential,
29 gateway requests total, **$0.0082 of the $1 cap spent**, 40-request cap respected.

Headline results (measured, not estimated):

| Metric | `typesafe-ai/jev` | `openai/gpt-4.1-mini` (baseline) |
|---|---|---|
| HTTP 200 / parse failures | 12/12, 0 failures | 12/12, 0 failures |
| Category correct (unambiguous, n=10) | **10/10 (100%)** | **10/10 (100%)** |
| Category in accepted set (ambiguous, n=2) | 2/2 | 2/2 |
| Achievement correct (unambiguous, n=10) | **10/10 (100%)** | **10/10 (100%)** |
| Latency mean / median | **436 ms / 394 ms** | 1058 ms / 1060 ms |
| Latency range | 356–866 ms | 769–1372 ms |
| Cost as reported | ~$0.0000239 per call (sum $0.000287) | not reported per call by the gateway |

Both models were perfect on this designed 12-case set, including the misspellings, the negative
goal, the misidentified goal, the two-goal case, and the uncertainty case. **Jev was ~2.4× faster
on average** (11 of its 12 calls were faster than the baseline's single fastest call) and returns
typed structure the app already decodes.

## Grant status and the 10-hour semantics

- The authorized grant was requested exactly as scoped: `keys grant jev-ass --task 'Compare Jev
  and a chat LLM for Meow Chess quizzes using game positions' --minutes 600 --methods GET,POST
  --max-requests 40 --max-usd 1 --json`. Touch ID was approved; grant status `active`,
  minted 05:32:38Z, **expires 15:32:38Z (600 minutes)**, host `ai-gateway.vercel.sh`.
- Keysrs semantics (from its own CLI help): the token works as the API key against the printed
  gateway base URL, is scoped to the task/methods/limits, expires on its own, can be revoked, and
  **dies on screen lock or a Keysrs site restart**. Within the grant's scope no further prompts
  are needed. The raw Vercel key was never read — the local gateway swaps the real secret in
  server-side; this evaluation held only the scoped grant token, in one process's memory.
- Usage after the completed run (grant meter): **29 requests of 40; $0.0082 of $1**. Not revoked;
  it expires on its own per instructions.
- Two earlier attempts (one cancelled at Touch ID, one approved grant whose probe phase couldn't
  find a servable path layout) consumed 3 requests and $0.0000 on a prior grant that also remains
  active until 15:24:06Z; both grants were left to expire naturally.

## Models, method, and test sample

- **Model A:** `typesafe-ai/jev` on Vercel AI Gateway (confirmed listed in `GET /models`, which
  returned 415 models). Called through the gateway's documented OpenAI-compatible
  **Decisions** endpoint: one `choice` question over the ten quiz categories (the app's own
  criteria strings as choice descriptions) plus one `predicate` question for achievement, with
  the same `player_said`/`move`/`what_the_move_does` facts the app sends. Jev returns a typed
  choice, per-category probabilities, a confidence number, and a probability that the goal was
  achieved.
- **Model B (baseline):** `openai/gpt-4.1-mini` (confirmed listed) via the OpenAI-compatible
  chat endpoint, temperature 0, short output limit, JSON-only instruction containing the
  **identical** facts and the identical category descriptions. The app has no chat-based code
  path for the quiz, so the baseline was exercised exactly as a drop-in comparison would be.
- **Intent and achievement are scored separately** (as required): the category is what the
  player *said* they wanted; "achieves" is whether the engine facts show the move did it. Case
  quiz-07 is the designed separator — the player claims "attack their queen" on a move that
  actually saves a rook; the right answer is category `attack` **and** achieves `false`.
- **Test sample:** 12 frozen cases from the player's own reviewed games
  (`chess-coach review testdata/gameN.pgn julius201 150 --json`), spanning all 5 games (8 as
  White, 4 as Black), covering all 10 quiz categories, with statement variety: clear paraphrases
  (quiz-01/04/08/09), beginner phrasing (quiz-02/05/10), misspellings ("grabed" quiz-05,
  "develloped" quiz-11), a negative goal (quiz-06), a misidentified goal (quiz-07), a two-goal
  case (quiz-03, ambiguous), and an uncertainty case (quiz-12, ambiguous). The `player_said`
  strings are **synthetic** — written for this evaluation, never the user's real words. Expected
  answers were never sent to the models. Ambiguous cases accept either designed category and are
  excluded from headline accuracy.

## Table of results

Expected = human-designed ground truth from engine facts (see `cases.json` rationale).
"achieves prob" is Jev's returned probability that the move accomplished the stated goal.

| Case | Move | Statement type | Expected category | Jev | mini | Expected achieves | Jev (prob) | mini |
|---|---|---|---|---|---|---|---|---|
| quiz-01 | h3 | clear paraphrase | defend | defend ✓ | defend ✓ | true | true ✓ (0.81) | true ✓ |
| quiz-02 | O-O | beginner | castle | castle ✓ | castle ✓ | true | true ✓ (0.96) | true ✓ |
| quiz-03 | Bg4 | two-goal (ambiguous) | develop/attack | develop ✓ | develop ✓ | — excluded | (0.89) | — |
| quiz-04 | Bxe2 | clear paraphrase | trade | trade ✓ | trade ✓ | true | true ✓ (0.79) | true ✓ |
| quiz-05 | dxe4 | beginner + misspelling | winMaterial | winMaterial ✓ | winMaterial ✓ | true | true ✓ (0.96) | true ✓ |
| quiz-06 | exd5 | negative goal | defend | defend ✓ | defend ✓ | true | true ✓ (0.78) | true ✓ |
| quiz-07 | Rb8 | misidentified goal | attack (achieves false) | attack ✓ | attack ✓ | **false** | **false ✓ (0.04)** | **false ✓** |
| quiz-08 | Qe1+ | clear paraphrase | kingAttack | kingAttack ✓ | kingAttack ✓ | true | true ✓ (0.94) | true ✓ |
| quiz-09 | e4 | clear paraphrase | center | center ✓ | center ✓ | true | true ✓ (0.94) | true ✓ |
| quiz-10 | g3 | beginner | pawnPush | pawnPush ✓ | pawnPush ✓ | true | true ✓ (0.96) | true ✓ |
| quiz-11 | Nbd7 | misspelling | develop | develop ✓ | develop ✓ | true | true ✓ (0.86) | true ✓ |
| quiz-12 | Rb1 | uncertainty (ambiguous) | improve | improve ✓ | improve ✓ | — excluded | (0.36 → false) | true |

Notable behaviors (real, from the run):
- **quiz-07 (the intent-vs-achievement separator):** Jev answered `attack` with confidence 0.99
  and achievement probability **0.04** — it kept the stated intent and correctly said the move
  did not do it. The baseline also got both right. No "correction" of the player's words by
  either model.
- **Misspellings** ("grabed", "develloped"): both models unaffected; Jev's confidence dipped
  slightly on "develloped" (0.81), its lowest of the run.
- **Only divergence in the whole run:** the ambiguous uncertainty case quiz-12 — Jev put the
  probability that the rook move achieved the hedged goal at 0.36 (below 0.5 → `false`), the
  baseline said `true`. The case is ambiguous and excluded from scored achievement, so this
  divergence did not affect any headline number; it is recorded here for transparency.
- Jev's confidence range: 0.81–1.0; it returned full per-category probabilities on every call.

## Accuracy / latency / cost

- **Accuracy:** both models 10/10 on unambiguous categories, 10/10 on unambiguous achievement
  (and in-set on both ambiguous cases). At n=12 this **cannot** separate them — the honest
  statement is "both are accurate on this sample," not "Jev is more accurate."
- **Latency (sequential, one call per case, single run):** Jev mean **436 ms** (median 394,
  min 356, max 866) vs gpt-4.1-mini mean **1058 ms** (median 1060, min 769, max 1372). Jev was
  ~2.4× faster on average and faster on every paired case except none — 11 of 12 Jev calls beat
  the baseline's fastest call. Small-sample caveat applies (n=12 each, one run), though the
  separation is large and consistent.
- **Cost (only measured values):** Jev per-call cost as reported by the gateway in each response:
  ~$0.0000239/call (sum $0.000287 over 12 calls; Jev is priced per input token, ~560 input
  tokens/call). The gateway did **not** report per-call cost for the chat model (recorded as
  null, not estimated). The grant's own meter for the whole 29-request run (both models + probes):
  **$0.0082 of $1**. For scale: at ~50 quizzed moves per reviewed game, Jev's measured rate is
  roughly $0.0012 per game (arithmetic from the measured per-call cost).

## Exact existing-app protocol result

`exactAppProtocol = "failed" — through the scoped Keysrs gateway`, classified honestly from the
live canaries (integration scored separately from quality):

1. **The app's exact request replayed verbatim** (`classifyIntent` from
   `ios/MeowChess/AIService.swift`: `state` + `questions` dict with `choice`+`criteria` and
   `noul`) against the native TypeSafe path through the gateway → **HTTP 404** with
   `"not found: /v1/typesafe/v1/systemone"` — the Keysrs gateway mounts only the provider's
   OpenAI-compatible `/v1` surface.
2. The same exact app body against the gateway's `/v1/decisions` → **HTTP 400**:
   `"input: Invalid input: expected string, received undefined"` — the OpenAI-compatible Decisions
   API requires `input` + a questions **list**, not the app's `state` + questions dict.
3. **Documented format verified live:** the OpenAI-compatible Decisions request shape with
   `typesafe-ai/jev` → **HTTP 200** with a well-formed answers list — this is what the scored
   Jev calls used. The app's shipped default model id `typesafe/jev-1.13` → **HTTP 404**
   `model_not_found` on Vercel (it is an OpenRouter id).
4. **What this means for the app:** the mismatch is a limitation of the scoped Keysrs gateway,
   **not of Vercel**. Vercel's official docs serve the app's exact format natively at
   `POST https://ai-gateway.vercel.sh/typesafe/v1/systemone` with model `typesafe-ai/jev`, and
   the documented native response (`answers.intent.choice / probabilities / confidence`,
   `answers.achieves.noul`) matches the app's parser field-for-field. So pointing Meow Chess at
   a Vercel AI Gateway key is a **settings change only**: set the Jev URL, the model id
   (`typesafe-ai/jev`), and the key in the app's AI settings. No code change is needed. This
   direct route was not live-verified here because, by design, the evaluation holds a scoped
   gateway grant and never the raw provider key.
5. **Model quality was still evaluated faithfully** by adapting only the evaluation request to
   the documented supported format (identical facts, identical criteria), per the task rules —
   integration failure ≠ model failure.

**UI verification status:** not exercised. No live quiz ran through the simulator: the app has
no live key configured, storing a long-lived credential in it was out of scope, and the scoped
gateway cannot serve the app's format anyway (findings 1–2). `scripts/run-ui-tests.sh` was
excluded by the task (it resets the simulator and swaps in a mock key). No claim is made that the
app UI passed anything; the protocol compatibility above comes from the live wire canaries and
official documentation.

## Product recommendation for the quiz

**Jev adds value for the "What was your idea?" quiz — recommend keeping Jev as the quiz
classifier.** Measured basis:

1. **Same accuracy as the low-cost chat model** on the designed 12-case set (both 10/10
   unambiguous on category and achievement, handling misspellings, negative and misidentified
   goals, two-goal and uncertain statements). At this sample size, accuracy does not favor either
   model — but nothing is lost by choosing Jev.
2. **~2.4× faster** (436 ms vs 1058 ms mean), which matters for an inline quiz the player taps
   through move by move.
3. **Native fit:** Jev returns exactly the typed fields the quiz already decodes — category
   choice, per-category probabilities, confidence, and an achievement probability. The confidence
   and probability numbers enable the quiz design in `task.md` ("Not sure" options, feedback about
   whether the move really does what the player said). The chat model returns none of these and
   would need new app code to be used for the quiz at all (`classifyIntent` is Jev-only).
4. **Cheap at measured rates:** ~$0.0000239 per quiz call; the entire comparison cost $0.0082
   against the $1 cap.

Practical note for the owner: to use Jev from the app, enter the Vercel AI Gateway URL
(`https://ai-gateway.vercel.sh/typesafe/v1/systemone`), model `typesafe-ai/jev`, and a Vercel
AI Gateway key in the app's AI settings — the app's existing Jev code then speaks to it natively
(the app's shipped OpenRouter defaults will not work with a Vercel key, as the live 404 showed).

## Limitations

1. **Sample size:** 12 designed cases, one sequential run. Accuracy differences between the two
   models cannot be established at n=12 (both scored 100%); latency differences are indicative
   despite being large and consistent.
2. **Synthetic statements:** the `player_said` strings were written for this evaluation (clear
   paraphrases, misspellings, misidentified goals, etc.), not taken from the user's real answers.
3. **Wire format nuance:** because the scoped Keysrs gateway serves only the OpenAI-compatible
   surface, Jev's quality was measured through the documented OpenAI-compatible Decisions format
   (identical facts and criteria), not through the app's native TypeSafe format. The format itself
   was verified working (canary 200, correct shape); the app's native format is documented as
   served by Vercel directly but was not live-verified from this scoped grant.
4. **Cost completeness:** per-call cost was only reported for Jev responses; the chat model's
   per-call cost was not reported by the gateway (recorded as null). Total run spend ($0.0082)
   comes from the grant meter and covers everything.
5. **Ambiguity handling:** the two ambiguous cases accept either designed category and are
   excluded from headline accuracy; the only divergence between the models in the entire run sits
   in one of those excluded cases (quiz-12 achieves: Jev 0.36→false, mini true).
6. **No UI verification:** the quiz was never exercised through the simulator (reasons above);
   protocol compatibility is from live wire canaries + official docs only.
7. **Grant lifetime:** the 10-hour grant dies on screen lock or a Keysrs site restart; if the
   app work happens later, a fresh grant request is needed (one Touch ID).

## Reproduction steps (no secrets)

From the repo root, while present at the Mac (one Touch ID prompt will appear):

```bash
# The dataset is frozen: jev-comparison/cases.json (12 cases, ground truth + rationale).
touch /tmp/jev_go.txt                       # go-signal (already set; recreate after reboot)
python3 jev-comparison/evaluate.py          # requests the scoped grant, then runs everything
```

The evaluator: requests the same authorized grant (600 min, GET+POST, 40 requests, $1) via the
Keysrs CLI, capturing the token with subprocess pipes in memory only → waits for the frozen
dataset + go-signal → `GET {base_url}/models` readiness (confirms both model ids) → canaries:
the app's exact body at the native TypeSafe path and at `/v1/decisions`, then the documented
OpenAI-compatible Decisions shape (and the app's shipped model id) → scores 12 cases per model
sequentially → writes per-case rows + aggregates to `jev-comparison/results.json`. Every printed
and written line passes a scrubber that removes the token, the gateway base URL, and any
credential-shaped string. If `/tmp/jev_stage2.py` exists it is used (that is what ran this
comparison; it contains no secrets); otherwise the built-in scorer in `evaluate.py` uses the same
documented endpoints and formats.

Measured totals for this run: 29 requests of the 40 cap, $0.0082 of the $1 cap, 24/24 scored
calls HTTP 200 with zero parse failures.
