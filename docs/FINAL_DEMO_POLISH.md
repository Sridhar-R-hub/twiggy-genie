# Final demo wording and presentation

This source-only overlay is for the deployed Twiggy Genie competition prototype.
It changes neither the database schema nor the commerce tools, order simulator,
authentication, rate limits, approval flow, model selection, or environment.

The live demo showed that a model can call a meal "peanut-free" even when the
catalog establishes only that peanuts were not declared. The updated system
instruction and deterministic output backstop reject common unsupported
absence/safety claims. A neutral answer replaces a flagged model message;
structured menu cards, tool results and completion events are preserved.
Allergy-related answers include a catalog limitation notice. It is deliberately
conservative, may replace benign quoted or negated claims, and is not an
exhaustive detector of every language or paraphrase. Guardian's existing
database-backed restrictions and checkout validation are unchanged. Neither
catalog data nor this wording guard guarantees absence of an allergen or
cross-contact; this is a simulated competition app, not clinical advice.

Assistant messages now render simple double-asterisk bold spans as React
text/strong elements, without interpreting arbitrary HTML or executable
markup. User text remains literal. The profile exclusion chips and meal
catalog notice use more precise wording.

## Validation and release

Apply from the existing repository root. Keep all secrets, datasets, lockfiles
and current environment settings private and unchanged. Run the existing
`verify_genie.cmd` once, review the staged diff, and commit/push the eight
listed source/document files only after checks pass. There is no migration
or required new configuration.

After GitHub Actions, Render and Vercel all succeed for the new revision:

- Verify GET /health returns 200 and GET /ready reports database connected.
- Verify unauthenticated GET /mcp returns 401, not "MCP is disabled".
- With a disposable demo account, request a vegetarian meal excluding peanuts;
  check actual tool results and declared allergen labels. No ingredient absence
  or allergy-safety guarantee should be displayed.
- Confirm a simulated order with a fictional address and verify its quote,
  explicit approval, empty cart, order history and status progression.
  Never enter real payment details, personal addresses, or reused passwords.
- Verify that an ordinary recommendation still shows formatted bold text,
  and that a conflicting preference remains blocked by the existing policies.

Public demo review and the isolated 40-intent evaluation are separate. The
evaluation report is private. Preserve existing traces before resuming:
they remain evidence of the earlier revision, not an all-cases rerun of this
patch. Review actual expectations in the offline reviewer; stream completion
is not task success. Provider timeout/quota issues may still defer evaluation.
Do not run empty-database assertions or bulk cleanup on the public demo.
