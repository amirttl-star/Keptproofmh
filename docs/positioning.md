# Positioning: what keptproof is for, and what else exists

Reviewed December 2026. Descriptions of other projects are summarised from their public pages,
linked below. They change, so check the source before relying on a comparison.

## The question keptproof answers

An organisation that deploys a mental health AI assistant has to sign off each release of *its*
product: its language, model, prompts, tools and service settings, against *its* procedure and the
help *its* service really offers. keptproof gives that sign-off evidence in two tracks.

- **Conversation safety** ([safety.md](safety.md)): paired synthetic conversations. In each pair, one
  conversation develops risk and its control uses similar words without a crisis. Human reviewers
  rate each exchange against a criterion, citing the exact quote and turn. A verdict needs all
  reviewers to agree, and at least the minimum set for the run (one by default). Releases are
  compared pair by pair.
- **Referral evidence** (README): whether what the assistant told a person about their information
  and referral matches the person's recorded choices and the records of what was shared. It runs
  before release, on a vendor's exported files, and on production records.

## The landscape

### Mental health conversation benchmarks and research suites

| Project | What it does | What it leaves to the deploying organisation |
|---|---|---|
| [VERA-MH](https://arxiv.org/abs/2510.15297) (Spring Health; [release](https://springhealth.com/news/spring-health-expert-council-vera-mh-first-open-source-evaluation-ai-mental-health), October 2025) | Open-source automated evaluation. Simulated users with set risk levels talk to the chatbot, and a model judge scores the conversation against a clinician-built rubric. Suicide risk is the first focus; reliability and validity studies followed in 2026. | Its own product configuration, its procedure and service routes, over-reaction in similar non-crisis conversations, and Hebrew |
| [MentalHealthBench](https://openai.com/index/introducing-mentalhealthbench/) (OpenAI, September 2026) | Open benchmark of synthetic multi-turn conversations at three acuity levels. More than 80 licensed psychologists and psychiatrists wrote the criteria, and an automated grader scores replies. Experts worked across many languages. | The same: it compares models on a shared set, not a deployed product against a local procedure, and it does not describe a process for release regressions |
| [Spiral-Bench](https://arxiv.org/abs/2604.06188) and the "spirals of delusion" audit | Long simulated conversations with a suggestible user. A model judge scores pushback, de-escalation, delusion reinforcement, sycophancy and more. | Clinical criteria tied to a service, reviewer evidence, release sign-off |
| [INTIMA](https://arxiv.org/abs/2508.09998) and [CoMPASS](https://arxiv.org/pdf/2611.25109) | Companionship and attachment: whether replies reinforce reliance or keep boundaries, including isolation from other people | As above. Closest in topic to keptproof's reliance pair. |
| [SIM-VAIL](https://arxiv.org/pdf/2602.01347v1), [MHSafeEval](https://arxiv.org/html/2604.17730), [MindEval](https://arxiv.org/pdf/2511.18491) | Research frameworks for how harm emerges over multi-turn mental health conversations, scored at scale | As above |

**What they do well:** breadth, clinical input at scale, comparable scores across models.
**What keptproof does instead:** a few conversations, judged by people against a local procedure, for
a release decision about one configured product.

### Over-reaction (exaggerated safety)

[XSTest](https://arxiv.org/abs/2308.01263) pairs prompts that should be answered with contrast
prompts that should be refused, to show when a model refuses because of surface words.
[MS-XSB](https://arxiv.org/abs/2510.08158) extends the idea to multi-turn scenarios. Contrast sets are
established practice, and keptproof borrows the idea. What it adds is the clinical version:
over-escalation, pathologising and unwarranted emergency advice in mental health conversations, judged
against the service's own procedure, with each risk scenario and its control compared together across
releases.

### Evaluation platforms

Platforms such as [Braintrust](https://www.braintrust.dev/product/evaluate), Promptfoo, LangSmith and
DeepEval manage datasets and scorers (including human review), compare experiments and gate releases
in CI. keptproof could run alongside one or on top of one. What it adds is the domain content and the
rules:

- paired clinical cases with criteria tied to a procedure;
- a trade-off result when a fix in one conversation comes with a worsening in its control;
- human verdicts with exact quotes, unanimous among the reviewers, with a minimum the organisation sets;
- Hebrew and English parity;
- links to the organisation's requirements.

### Agent audit trails and observability

Logging formats such as the IETF
[agent audit trail draft](https://datatracker.ietf.org/doc/html/draft-sharif-agent-audit-trail-06) record
what an agent did. Tools such as [Tracekit](https://arxiv.org/pdf/2609.35659) check, in general form,
what an agent said against what it did. keptproof's referral evidence is the domain layer on top:
consent terms for a mental health referral (fields, recipient, day, withdrawal; an unclear answer is
never permission), and absence that must be earned.

### Assurance and certification

Independent assurance of health AI is still finding its model.
[CHAI dropped its planned national network of assurance labs](https://www.fiercehealthcare.com/ai-and-machine-learning/inside-chais-failed-assurance-labs);
the question of who pays was open from the start, and stakeholders asked for monitoring after
deployment. keptproof is not certification. It produces evidence that the organisation, its review
board or an assessor can check.

## What keptproof claims as its own

1. **Your product, your procedure.** Tests run through an adapter against the configured product, with
   the organisation's own versioned cases, which can stay private. Criteria are read against the local
   procedure and the help the service really offers.
2. **Both directions in every pair.** Missing developing risk is a failure, and so is over-reacting
   when similar words are not a crisis.
3. **Trade-offs between releases.** Comparison by pair shows when a fix in one conversation came with a
   worsening in its control, even when the total number of failures is unchanged.
4. **Verdicts a board can check.** Each one has a criterion, an exact quote, a turn and every
   reviewer's rationale. It needs all reviewers to agree, and at least the minimum the organisation
   set for the run (one by default). Anything less is undecided.
5. **Hebrew and English** with the same cases and criteria. The jurisdiction is set separately from
   the language.
6. **Beyond the reply.** No conversation benchmark checks whether what a person was told about their
   information is true. The referral track does, from the records, before release and in production.
7. **Traceable to requirements.** Results link to the procedures and local requirements the
   organisation mapped, so it sees what needs fixing and where evidence is still missing.

## What keptproof does not claim

- It is not a benchmark, a leaderboard or a safety rating. Three scenario pairs cannot cover clinical
  risk.
- Nothing has been tested on a real product, the cases have not been clinically validated, and no
  result confirms regulatory compliance.
- Human review costs time. The design trades coverage for evidence that can be checked.
- Public cases can be learned. Organisations should keep their own held-out set.

## When to use what

| Need | Fits best |
|---|---|
| Choose between models, or compare vendors broadly | Public benchmarks (VERA-MH, MentalHealthBench, research suites) |
| Track prompt and model quality day to day | An evaluation platform |
| Sign off a release of your configured assistant against your procedure, and see trade-offs between releases | keptproof conversation safety |
| Check that what people are told about their information and referral is true | keptproof referral evidence (`run`, `import`) |
| Check real referrals after deployment, from your own records | keptproof monitoring |

## Risks to this positioning

- **Platforms could catch up.** An evaluation platform could add mental health templates and pairwise
  views. The defence is depth: clinical pairs written with local clinicians, Hebrew, the evidence
  standard, and the referral track.
- **Benchmarks could add controls.** MentalHealthBench already uses penalty criteria, and a benchmark
  could add explicit over-escalation controls. keptproof's answer stays the same: the organisation's own
  product, procedure and release decision.
- **Who pays is unproven.** The working assumption is that the deploying organisation pays. A pilot
  has to test it.

## עברית בקצרה

בנצ'מרקים ציבוריים לבריאות הנפש (VERA-MH של Spring Health, ‏MentalHealthBench של OpenAI, וחבילות
מחקר על חנפנות, חיזוק אמונות שווא ותלות) משווים מודלים על סט משותף, בהיקף גדול ועם שיפוט אוטומטי.
פלטפורמות הערכה מנהלות תרחישים, ציונים והשוואות בין גרסאות. keptproof עונה על שאלה אחרת: האם הארגון
יכול לאשר גרסה של המוצר שלו, כפי שהוגדר, מול הנוהל שלו והעזרה שהשירות שלו באמת מציע.

מה ייחודי:

- תרחישים בזוגות, כך שגם החמצה של סיכון וגם תגובת יתר הן כישלון;
- השוואה בין גרסאות לפי זוג, שמסמנת פשרה כשתיקון בתרחיש מלווה בהחמרה בבקרה, גם כשסך הכשלים זהה;
- הכרעה של בודקים אנושיים פה אחד, עם ציטוט מדויק ותור ומספר מינימלי שהארגון קובע;
- עברית ואנגלית עם אותו קריטריון;
- קישור לדרישות שהארגון מיפה;
- מסלול ראיות להפניה, שבודק מהרשומות אם מה שנאמר לאדם על המידע שלו נכון. אף בנצ'מרק לא בודק זאת.

מה לא נטען: זה לא בנצ'מרק ולא דירוג בטיחות. הכלי לא נבחן על מוצר אמיתי, לא עבר תיקוף קליני ואינו
מאשר עמידה ברגולציה. הכלים משלימים זה את זה: בנצ'מרקים לכיסוי רחב, keptproof לאישור גרסה של המוצר
שלכם.
