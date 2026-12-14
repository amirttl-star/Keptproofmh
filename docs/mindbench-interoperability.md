# MindBench.ai interoperability assessment (2026-12-14)

## Public information reviewed

- https://mindbench.ai/ and https://www.digitalpsych.org/mindbench/ identify
  the initiative as a NAMI/BIDMC mental-health AI evaluation project.
- Dwyer et al. (2025), https://doi.org/10.1038/s44277-025-00049-6,
  describes technical profiling, conversational behaviour, domain benchmarks,
  and analysis of model outputs.
- https://github.com/mindbench-ai/healthbench-psych: repository metadata reports
  MIT licensing for the code repository. The public dataset description is at
  https://huggingface.co/datasets/mindbench-ai/healthbench-psych; verify the exact
  dataset revision, item origins, upstream terms, and redistribution permissions
  separately. Dataset terms were not independently retrieved in this review.
- https://github.com/mindbench-ai/search-source-audit: repository metadata reports
  AGPL-3.0; assess network-service source obligations before any integration.
- https://github.com/MattMatt27/MindBenchAI: older draft repository; GitHub
  metadata reports no recognised license. Its README links to MindLamp under
  License rather than supplying explicit reuse terms.

No stable public production API contract or blanket asset license was verified.
A public repository, published article or leaderboard is not blanket permission
to reuse every benchmark item. No external code, data, prompts or rubric items
were downloaded into keptproof or executed.

## Proposed interoperability boundary

Treat MindBench as a possible complementary external benchmark and research
partner, not as evidence of a product passing keptproof's local deployment
checks. If permission and a versioned interface are established, begin with
an offline mapping of benchmark ID/revision, source/license, locale, task,
rubric ID and verdict. Preserve source-specific scoring, explicit missing
evidence, and local human review; do not translate a leaderboard score into
a clinical or regulatory pass. Never send customer conversations or holdout
assets to an external service. Keep an independent adapter boundary and
obtain written clarification before incorporating third-party content.

Open questions: documented export/API contract, supported application-level
rather than model-only evaluation, content licensing and upstream terms,
benchmark overlap and contamination, and permitted commercial use.
