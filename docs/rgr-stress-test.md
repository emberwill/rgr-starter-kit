---
title: "Where DIY Inspectability Breaks Down"
subtitle: "A stress-test of the RGR-0.1 Minimal Implementation Profile"
date: 2026-12-04
---

A cheap, open-source disclosure kit only works if it stays honest under pressure. If anyone can paste an `RGR.md` into a repository and claim credit without doing the work, the label becomes noise.

Below are the seven main ways a DIY **RGR-0.1** setup fails—and how to keep the claims grounded in what an outsider can actually verify.

## 1. Inspectable theater (repo vs. production drift)

Publishing a clean `grant.yaml` and `checks/` folder in a public repo proves what the code *could* do, not what is actually running on a hosted server. An operator can quietly bypass a check in production, deploy a different branch, or let `RGR.md` go stale while keeping the link in the footer.

- **What holds up:** On local, self-hosted, or open-source CLI tools, a user can run the exact code they inspect. On hosted services, repo inspection alone cannot prove runtime enforcement.
- **Cheap mitigation:** Include the exact commit hash and `grant_version` in every receipt, and frame `RGR.md` around *"inspectable artifacts"* rather than *"verified runtime."*

## 2. The grant-versus-request gap

An agent can obey its `grant.yaml` to the letter and still produce a bad outcome if the grant omitted a crucial condition from the human's request (for example, capping ticket price while leaving out the arrival deadline or refundability). Mechanical checks only enforce the boundary as written—they cannot catch a poorly translated grant.

- **What holds up:** Inspecting the grant makes omissions visible *before* or *after* the fact, rather than hiding them inside an opaque prompt.
- **Cheap mitigation:** Require `request_context` inside `grant.yaml` so any reviewer can lay the original request directly beside the mechanical limits and spot what was left out.

## 3. Self-reported receipts and the permission-vs.-execution gap

A JSONL receipt file written by the operator's own server is easy to edit, truncate, or withhold when something goes wrong. Without an external witness, receipts are **self-attested records**, not cryptographic proof. Equally important, a validator receipt only establishes that an action was *permitted*—not that it was actually performed, or that its real-world effects matched what was permitted.

- **What holds up:** Receipts still force structured logging, make accidental bugs reproducible, and give an affected person something concrete to ask for when disputing an action.
- **Cheap mitigation:** Label validator outputs explicitly as `permission_decision` receipts, pair them with downstream execution records (e.g., confirmation emails or transaction IDs), and hand a copy of the receipt to the user or counterparty at commit time for higher-stakes workflows.

## 4. The semantic boundary problem

Deterministic code is great at checking numbers (`max_spend <= 650`), dates (`arrival_latest`), schemas, and allowlists. It is bad at checking judgment calls: *"Did the agent pick the right Saturday from an ambiguous email?"* or *"Does this drafted message misrepresent our policy?"*

- **What holds up:** Mechanical checks can still catch **ambiguity triggers** (e.g., multiple matching calendar events, missing required fields, or non-finite values) and force a human stop.
- **Cheap mitigation:** Make the **Known gaps** section of `RGR.md` mandatory. Admitting *"prose quality and ambiguous dates are not mechanically verified; ambiguous matches halt for human confirmation"* is far more credible than pretending code solves semantics.

## 5. Privacy versus transparency

If receipts contain real user requests, travel itineraries, emails, or third-party details, publishing them openly on the web is a privacy breach. Yet keeping them completely private makes "inspectable" sound hollow.

- **What holds up:** **Scoped inspectability.** The grant schema, check code, and redacted replay fixtures can be public; individual run receipts should be inspectable by the **affected parties** (the principal and anyone whose record was touched), not the general internet.
- **Cheap mitigation:** Separate public artifacts (`RGR.md`, `grant.yaml` template, `checks/`, synthetic test cases) from private, affected-party receipts with explicit redaction rules.

## 6. Label dilution and badge inflation

If RGR catches on, some builders will treat "Uses RGR" as a marketing badge—linking to a thin `RGR.md` with no real mechanical check, or citing RGR to deflect blame after an incident.

- **What holds up:** Making RGR-0.1 claims **falsifiable** rather than reputational. A valid claim always points to a concrete URL (`RGR.md` + `grant.yaml` + check code) so any skeptical reader can verify in a minute whether the setup is real or hollow.
- **Cheap mitigation:** Explicitly forbid "RGR Certified" or "RGR Approved" wording in the spec, and publish a 60-second **"How to spot a hollow RGR claim"** checklist alongside the profile.

## 7. The perfectly documented injustice

A system can have an accurate grant, flawless mechanical enforcement, and complete receipts—and still undertake work that its operator had no legitimate authority to authorize in the first place. **Transparency is not legitimacy.** Worse, an operator could point to clean logs and tell an affected person: *"The agent stayed within its grant; there is nothing further we can do for you."*

- **What holds up:** Technical inspectability can surface *who* authorized an action and *what* rules were applied, which makes illegitimate delegation harder to hide behind an opaque algorithm.
- **Cheap mitigation:** Require a **Declaration of Answerability** inside `RGR.md` that states the operator's authority to delegate, names who may be affected, commits to timely answers and real remedies, and explicitly accepts responsibility when evidence is missing—independent of whether the agent stayed inside its grant.

## Summary: What is verifiable vs. self-reported on a $0 setup

| Element | Genuinely verifiable by an outsider? | Remains self-reported / trust-based? |
| :--- | :--- | :--- |
| **Declaration of Answerability** | Yes—anyone can read who claims responsibility, on what authority, and what remedy is offered. | Whether the operator honors that commitment when a real dispute arises. |
| **`RGR.md` disclosure** | Yes—anyone can read scope, contacts, and admitted gaps. | Whether the maintainer keeps it current after changes. |
| **`grant.yaml` schema** | Yes—anyone can spot missing limits or overly broad allowlists. | Whether production enforces this exact file (on hosted apps). |
| **Mechanical check code** | Yes—if open-source, anyone can read and run adversarial tests against it. | Whether the hosted server actually calls the check on every path. |
| **Permission receipts** | Partially—affected users can check receipts handed to them at commit time. | Completeness of operator-held logs and proof of downstream execution. |

The takeaway is not that DIY inspectability is useless—it is that **inspectability works best when it stays modest about what it proves**. A $0 setup cannot replace independent assurance for high-hazard systems, nor can it substitute for legitimate authority and real answerability. What it can do is raise the floor for everyday AI tools by making authority, boundaries, evidence, and recourse explicit, testable, and challengeable.