# Prospective binary reference-class comparison

Question: does asking the researcher and the base-rate forecaster to match the
event, evidence requirement and time horizon improve the bot's spot peer score?
A historical recovery fraction with no deadline and a judgment about a release
within a few days both appeared as numerical priors in the November 16 round.
These motivated the change; that round is not evaluation data.

Use only new Fall FutureEval / MiniBench binary questions opened in
[2026-12-07 00:00, 2027-01-07 00:00) UTC. The low bit of the first SHA-256
byte of ASCII `binary-reference-class-v1:<Metaculus question ID>` assigns a
question once, even if it is retried or appears in both feeds. One means
matched, zero control. Use one normal production forecast in either arm. No
second forecast, extra model call or increase to search limits. The control's
research and all four role instructions are unchanged. The matched arm changes
only the research brief and base-rate role. Four weights and calibration remain
unchanged. After the window, the bot uses the control prompts for new questions.

Before scoring, collect the tournament publishing runs' run_metrics.json files;
take the union of binary_evidence_trial.assignments by question_id, not by run.
Include failed attempts. Cross-check against coverage to report missed eligible
questions and archive gaps. Join to the latest resolved review.json by
question_id. Exclude annulments from scores; report annulled, unresolved,
unscored, missed and missing records separately. Check verified submissions
per arm and time of forecast vs spot timestamp. Do not infer a zero from missing data.

After resolution, report n per arm, mean official spot_peer_score and the
matched-minus-control difference. These are different questions, not pairs.
Secondary: mean binary Brier loss at spot, mean difference, and breakdown by
tournament/round (assign overlapping questions only once). Report uncertainty
and coverage alongside the average; a small or mixed sample is inconclusive.
Check effective account spend and published question counts; only attribute
charges to one arm for isolated single-question runs with two balance readings.
Do not extrapolate a dollar saving from call counts. Keep the control as
default unless scores, coverage and cost support a change; do not tune or stop
early for a favorable score.
