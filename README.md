# magicpin AI Challenge Submission

## Approach

This submission uses a deterministic Python bot with an in-memory context store and trigger-specific message composition. The bot accepts context pushes, decides what to send on each tick, and handles simple multi-turn replies (`send` / `wait` / `end`) without requiring any external dependencies.

The core design choice was to prioritize:

- trigger relevance over generic marketing language
- merchant/category fit over broad reusable copy
- deterministic behavior over model-based variability

For each trigger, the bot combines:

- `CategoryContext` for tone, vocabulary, peer/trend/digest facts
- `MerchantContext` for identity, performance, offers, history, and signals
- `TriggerContext` for the exact reason to message now
- `CustomerContext` when the message is customer-facing

This produces WhatsApp messages that aim to be concise, fact-anchored, and easy to reply to.

## What I Optimized For

- Strong specificity on common trigger families in the test set
- Clean handling of merchant-facing vs customer-facing messages
- Simple replay-safe reply behavior:
  - detect repeated auto-replies
  - move directly to action on positive intent
  - end cleanly on explicit no/stop

## Tradeoffs

- I chose rules/templates instead of an LLM so the system stays deterministic, fast, and easy to reason about.
- Coverage is strongest for the trigger families present in the canonical test set; rarer trigger kinds fall back to a safe generic structure.
- Reply handling is intentionally lightweight rather than fully conversational.

## Additional Context That Would Help Most

- More examples of high-scoring real merchant conversations by trigger family
- Ground-truth labels for which messages historically got replies
- Better history/state signals on what the merchant already accepted, rejected, or acted on
- More explicit trigger schemas for generated trigger families

## Files

- `bot.py` — HTTP bot with `/v1/*` endpoints
- `generate_submission.py` — builds `submission.jsonl` from the 30 canonical test pairs
- `submission.jsonl` — generated output for submission
