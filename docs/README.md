# Trader's desk docs

These Markdown files are the source of truth for the design. Change them through pull requests, so every design change is reviewed and versioned next to the code it affects. The original Claude Docs remain useful for comment discussions; once a discussion settles, the result lands here.

| Doc | What it covers |
| --- | --- |
| [spec.md](spec.md) | v0.1 spec: scope, information dimensions, the eight modules and how they connect |
| [macro-cycle-classifier.md](macro-cycle-classifier.md) | Rules for the cycle phase and rate regime (the dashboard headline) |
| [investor-profile-weights.md](investor-profile-weights.md) | Numbers for the three investor profiles |
| [build-plan.md](build-plan.md) | Stack, architecture and the seven build phases |

Every module has two documents, written in build order:

- **Design doc** in [design/](design/): what the module does and why. Behavior, decisions, trade-offs, open questions and guesses. This is the one Troy reviews.
- **Implementation spec** in [specs/](specs/), same file name: how to build it. Table schemas, config files, transforms, jobs and schedule, commands and the test plan.

Behavior is described only in the design doc, and shapes and numbers only in the spec. Thresholds live only in the classifier doc, never in either. The spec links to the design section for each behavior. Once code exists, the committed config files and database migrations become the source for the shapes, and the spec points to them.

First module: M1 Macro and data layer ([design](design/m1-macro-and-data-layer.md), [spec](specs/m1-macro-and-data-layer.md)). Its code is in [`trader_desk/`](../trader_desk/); the config files and migrations there are now the source for its shapes.

M5 Portfolio constructor ([design](design/m5-portfolio-constructor.md), [spec](specs/m5-portfolio-constructor.md)) is designed ahead of M2 to M4 (build order unchanged). Its inputs from those modules are written as proposed interfaces for their designs to confirm.

Parked designs, agreed but not scheduled, have a design doc only; their spec is written when work starts, after the design is re-assessed: [M1 extension: recession probability model](design/m1-ext-recession-probability.md); [M1 extension: decision tree cross-check](design/m1-ext-decision-tree.md).

Visual demos live in [demo/](demo/). The [M1 Macro page preview](demo/m1-macro-preview.html) is a static mockup with dummy numbers of the page in section 6.8 of the M1 design (open the HTML file in a browser, or see the [screenshot](demo/m1-macro-preview.png)).

## Decisions made after these docs were exported (2026-12-10)

These settle open items in the docs above. The docs themselves will be updated as each module's design touches them.

- **Claude API** is used for the written parts (theme proposals, moat and thesis drafts, weekly digest). This settles the build plan's "Claude API cost" question.
- **Profile numbers** in [investor-profile-weights.md](investor-profile-weights.md) are accepted as drafted. The TBD placeholders in the spec's profile table refer to those numbers.
- **CNN Fear & Greed** stays a placeholder for now; the access method is decided later.
