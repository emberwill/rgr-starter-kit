---
title: "How to Spot a Hollow RGR Claim in 60 Seconds"
subtitle: "A quick reader's check for RGR-0.1 disclosures"
date: 2026-12-04
---

Anyone can put "Uses RGR" in a footer. The point of **RGR-0.1** is that you do not have to take their word for it—you can check six things in under a minute. Passing this checklist cannot prove a setup is sound; it only helps you spot a hollow claim.

## The 60-second check

1. **Can you find `RGR.md` (or `/rgr`) in two clicks?**
   If a project claims RGR without linking directly to its disclosure page, the claim is not inspectable.
2. **Is there a real Declaration of Answerability?**
   Look for who accepts responsibility, what gives them authority to delegate this work, what risks are borne by others, how an affected person gets an answer in time to matter and any remedy due, and what happens when evidence is missing.
3. **Is there a real mechanical check outside the prompt?**
   Prompt instructions ("please don't spend more than $500") are not mechanical checks. Look for actual code—a validator, schema check, or out-of-band approval gate—that blocks the action if the model gets it wrong.
4. **Does it fail closed on missing, ambiguous, or unenforced rules?**
   Check what happens when a rule fails, a required field is omitted, a timestamp has no time zone, a number is malformed (`NaN` or negative), or a grant declares a constraint the validator cannot enforce. If the system skips the check or executes anyway, it does not meet RGR-0.1.
5. **Is there a "Known gaps" section?**
   No DIY setup catches everything. A disclosure that lists zero limitations, or sounds like marketing copy ("guaranteed safe," "RGR certified"), is a red flag.
6. **Can an affected person actually see a receipt?**
   You do not need public logs of private user data, but there should be a clear receipt format and a named person or address where an affected user can inspect what the grant allowed and what the check saw.

## Red flags at a glance

| What you see | Why it's hollow |
| :--- | :--- |
| "RGR Certified" or "RGR Approved" | RGR-0.1 has no certification body; the wording misrepresents the spec. |
| "The agent stayed within its grant, so we can't help" | Staying inside a grant does not end answerability to affected people. |
| Guardrails described only as system-prompt rules | Prompts are advice to a model, not deterministic pre-commit checks. |
| No link to `grant.yaml` (or equivalent scope file) | You cannot compare what the agent did against what it was authorized to do. |
| Empty or missing **Known gaps** section | Signals compliance theater rather than an honest boundary map. |
| No human contact, remedy path, or missing-evidence rule | Leaves affected people with no way to challenge an action or obtain recourse. |
