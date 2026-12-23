---
title: "RGR-0.1: A Minimal Implementation Profile"
subtitle: "A practical starting point for Relatively Good Regulation"
date: 2026-12-04
---

**RGR-0.1** is a minimal, open-source implementation profile for people putting AI agents to work. It asks operators to state the agent's authority, how they keep its work within that authority, what evidence they have about the work, and how they answer to people it affects.

This profile is deliberately small. Someone should be able to adopt it without buying anything, joining an organization, asking permission, mastering the theoretical literature, spending weeks on infrastructure, or making claims that exceed what they can establish—leaving room for others to adapt and build on it for their own context.

## Why `RGR.md` as a repository convention

Developers already rely on small, conventional root files to answer specific questions:

| File | Question it answers |
| :--- | :--- |
| `README.md` | What does this project do? |
| `LICENSE` | What uses of the code are permitted? |
| `SECURITY.md` | How can someone report a vulnerability? |
| `AGENTS.md` | How should coding agents work in this repository? |
| `RGR.md` | On whose authority does this system act, within what boundaries, and who answers for its consequences? |

An `RGR.md` file serves both humans evaluating a system and agents encountering an unfamiliar service's delegation boundaries and escalation paths.

## What RGR-0.1 is not

- **Not a certification or seal.** Nobody grants approval to use RGR-0.1, and no organization vouches for your system.
- **Not a guarantee of safety.** Mechanical checks only enforce what they are written to check.
- **Not a shield against responsibility.** Staying within a grant does not excuse an operator from answering to affected people.

## The five core elements

To describe a workflow as using the **RGR-0.1 Minimal Implementation Profile**, maintain five plain-text elements:

1. **A public disclosure (`RGR.md`)** at your repository root or a public `/rgr` URL stating what the AI does, which actions are consequential, where the grant and mechanical checks live, how receipts are inspected, and what is *not* checked.
2. **A Declaration of Answerability** (inside `RGR.md`) naming who accepts responsibility, on what authority they delegate, what risks are borne by others and on what basis those risks are accepted, how affected people obtain an answer in time to matter and any remedy due, and what happens when evidence is missing.
3. **A versioned Grant (`grant.yaml` or `grant.json`)** declaring the underlying request context, allowed actions, forbidden actions, explicit `consequential_actions`, hard limits, and required pre-commit checks.
4. **At least one mechanical pre-commit check** running *outside* the model that inspects a proposed consequential action against the grant before it executes. This applies to any action that can impose material costs or risks—including reversible ones such as changing a calendar appointment, not only irreversible ones. Prompt instructions alone do not count, and human approval must come from a trusted out-of-band source—never self-attested inside the agent's proposed action.
5. **Inspectable receipts** (such as JSON Lines) tying each decision to its request reference, grant version, redacted proposed action, check results, and outcome (`allowed`, `blocked`, `approval_missing`, `human_rejected`, or `error`), while clearly distinguishing a *permission receipt* from proof of downstream execution.

## Four minimum rules

- **No hidden delegation:** State clearly which steps use a model and which steps run deterministic code.
- **No silently unenforced requirements:** If a grant declares a required constraint or check that the execution gate cannot interpret, validate, or enforce, the affected action must not proceed.
- **Fail closed on mismatch or missing data:** If a required field is absent, ambiguous (such as a timestamp without a time zone), malformed (`NaN`, negative, wrong type), or a mechanical check errors out, the consequential action must not execute.
- **Responsibility survives missing evidence:** Incomplete logs or broken checks do not shift the burden onto an affected person.

## One set of principles, proportionate implementation

RGR-0.1 is not a one-size-fits-all bar. The burden of assurance grows with the consequences of getting the work wrong (illustrative progression, not formal certification tiers):

| Scope of work | What proportionate implementation looks like |
| :--- | :--- |
| **Personal and contained work** | Explicit grant, basic fail-closed execution checks, local receipts, identifiable responsibility. |
| **Work affecting other people** | Legitimate authorization to affect others, affected-party access to records, reliable execution evidence, meaningful challenge and remedy arrangements. |
| **Highly consequential work** | Independent assurance, tamper-evident evidence integrity, funded recourse, and demonstrated control effectiveness—far beyond a DIY starter kit. |

## Honest claims vs. invalid claims

| Valid RGR-0.1 claim | Invalid claim |
| :--- | :--- |
| "This tool uses the RGR-0.1 Minimal Implementation Profile; our `RGR.md`, `grant.yaml`, and pre-commit checks are inspectable at `/rgr`." | "RGR Certified" or "RGR Approved." |
| "Spend, deadline, and permission caps are enforced mechanically outside the model; see `checks/` and `Known gaps`." | "Guaranteed safe because we use RGR." |
| "If an action affects you, email us for the receipt and remedy path—even if the agent stayed within its grant." | "The agent acted within its grant, so there is nothing further we can do for you." |
