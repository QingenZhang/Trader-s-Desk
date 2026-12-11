# Trader's desk docs

These Markdown files are the source of truth for the design. Change them through pull requests, so every design change is reviewed and versioned next to the code it affects. The original Claude Docs remain useful for comment discussions; once a discussion settles, the result lands here.

| Doc | What it covers |
| --- | --- |
| [spec.md](spec.md) | v0.1 spec: scope, information dimensions, the eight modules and how they connect |
| [macro-cycle-classifier.md](macro-cycle-classifier.md) | Rules for the cycle phase and rate regime (the dashboard headline) |
| [investor-profile-weights.md](investor-profile-weights.md) | Numbers for the three investor profiles |
| [build-plan.md](build-plan.md) | Stack, architecture and the seven build phases |

Per-module design docs go in [design/](design/), one per module, in build order. First: [M1 Macro and data layer](design/m1-macro-and-data-layer.md). [M5 Portfolio constructor](design/m5-portfolio-constructor.md) is designed ahead of M2 to M4 (build order unchanged), with its inputs from those modules written as proposed interfaces for their designs to confirm.

Visual demos live in [demo/](demo/). The [M1 Macro page preview](demo/m1-macro-preview.html) is a static mockup with dummy numbers of the page in section 6.8 of the M1 design (open the HTML file in a browser, or see the [screenshot](demo/m1-macro-preview.png)).

## Decisions made after these docs were exported (2026-12-10)

These settle open items in the docs above. The docs themselves will be updated as each module's design touches them.

- **Claude API** is used for the written parts (theme proposals, moat and thesis drafts, weekly digest). This settles the build plan's "Claude API cost" question.
- **Profile numbers** in [investor-profile-weights.md](investor-profile-weights.md) are accepted as drafted. The TBD placeholders in the spec's profile table refer to those numbers.
- **CNN Fear & Greed** stays a placeholder for now; the access method is decided later.
