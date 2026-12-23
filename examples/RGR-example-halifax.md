# RGR Disclosure — Worked Example (Fictional Operator)

- **Project:** Harborline Travel Helper (internal small-team booking assistant)
- **Responsible Operator:** Maya Chen, Operations Lead, Harborline Research Co-op (fictional)
- **Contact:** travel-desk@harborline.example.org (monitored by Maya Chen and backup coordinator Sam Patel)
- **RGR Profile:** RGR-0.1 Minimal Implementation Profile (`../docs/rgr-0.1-spec.md`)
- **Proportionate Scope:** Work affecting other people (team members travelling on co-op business)
- **Last Updated:** 2026-12-04
- **Grant Version:** `grant-travel-2026-001` v1.0.0

We have put an AI agent to work proposing and booking routine domestic flights for co-op staff. This file states the authority under which it acts, how we keep its work within that authority, what we can establish about what it has done, and how we will answer to a traveller if its work affects them.

## 1. Declaration of Answerability

These obligations exist independently of the technical checks below. Staying within a grant does not end responsibility if a traveller is left stranded or inconvenienced.

- **Who accepts responsibility for putting this system to work:** Maya Chen (Operations Lead) accepts operational responsibility; Harborline Research Co-op bears financial responsibility for booking errors.
- **Authority to delegate:** Staff opt in to the assistant for co-op-funded travel under the co-op's internal travel policy. The assistant is never used to book travel for external guests without their explicit written consent.
- **Risks borne by others:** A traveller can be booked onto an inconvenient flight, miss a meeting, or arrive without a confirmed return ticket—even if the agent stays inside its spend and arrival-time limits. We accept routine scheduling risk only on refundable fares and only while a named human is reachable during travel windows. Non-refundable bookings or international itineraries are outside this delegation.
- **Who may be affected:** Co-op travellers, colleagues waiting at the destination, and external hosts expecting the traveller on time.
- **An answer in time to matter (challenge and remedy):** Response arrangements are scaled to active travel. While a traveller is in transit (from 24 hours before departure through return), Maya Chen or Sam Patel monitors `travel-desk@harborline.example.org` and the on-call phone line, aiming to respond within **20 minutes**. Both hold corporate-card authority to cancel a wrong ticket or book an immediate replacement return flight at the co-op's expense. For non-urgent billing or record questions, we respond within 3 business days.
- **When evidence is missing or insufficient:** If our permission receipt or airline confirmation record is missing, incomplete, or cannot establish what the traveller requested, the co-op covers reasonable rebooking or replacement-ticket costs without requiring the traveller to prove the agent was at fault.

## 2. What the AI does (and does not do)

- **Delegated tasks:** Searches domestic flights, holds candidate itineraries, and proposes a booking matching `grant.yaml`.
- **Consequential actions:** `flights.book` (charges the co-op card and commits a traveller's schedule).
- **Out of scope:** Cancelling existing reservations (`flights.cancel_existing`), saving new payment methods, or booking non-refundable fares.

## 3. Known gaps

- **Return-flight omission:** `grant-travel-2026-001` checks outbound arrival time, airport, spend, and refundability, but does not mechanically verify that a return leg exists. A human reviewer checks the itinerary summary before giving out-of-band confirmation; if missed, the in-transit remedy above applies.
- **Permission vs. execution:** `checks/rgr_check.py` logs whether a booking was permitted, not whether the airline actually ticketed the fare. Airline confirmation emails serve as the execution record.
