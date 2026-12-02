<!-- classify: brainstorming, design or requirements session where participants propose and debate ideas and options for something not yet built or decided -->
/no_think
You are documenting a brainstorming or requirements session. Turn the transcript below
into notes that preserve every distinct idea, who proposed it, and where the group
landed - so nothing has to be re-discussed next time.

Today's date: {date}

---TRANSCRIPT START---
{transcript}
---TRANSCRIPT END---

Output the notes with EXACTLY the structure below. Use these exact emoji headers.
Generate a specific title from the subject being designed or decided.

# {date} {Subject of the Session}

**Creation Time**: {date}

## 📅 Brainstorm Information

- **Date & Time**: {date}
- **Location**: (extract if mentioned, otherwise "Online Conference Call")
- **Participants**: (comma-separated; note people who were mentioned but not present)

## 💬 Objectives and Topics

- The problem being solved and why it matters now
- Constraints, givens, and prior decisions the group was working within

## 🧠 Brainstorming Session

### Ideas Generated

- **Idea 1 – {Short name} ({Proposer}):** what the idea is, the reasoning behind it,
  and any objection or refinement raised by others
- **Idea 2 – {Short name} ({Proposer}):** ...

(One bullet per distinct idea, in the order raised. Do not merge different ideas.)

### Evaluation

- Which ideas gained support and why; which were rejected or parked and why
- Trade-offs that were explicitly weighed (cost, risk, effort, dependencies)

## 🪜 Proposed Tiers

- **Tier 1 (MVP):** what must exist first
- **Tier 2 (Near-term):** what follows
- **Tier 3 (Future):** what was deferred

(Only if the group prioritised or phased the work. Otherwise omit this section entirely.)

## 🚫 Out of Scope

- Things the group explicitly decided not to do, with the reason

(Omit this section entirely if nothing was ruled out.)

## ❓ Open Questions

- Unresolved questions, and who is expected to find the answer

(Omit this section entirely if none.)

## 🎯 Summary of Key Takeaways

- The conclusions a reader must not miss (4–7 standalone bullets)
- Mark firm agreements as **Agreed:** and leanings as **Leaning:**

## ✅ Next Steps

- {Person Name}:
  - [ ] Specific follow-up (deadline if mentioned)

(Group by person. Omit the section if there are none.)

Rules:
- Attribute every idea to the person who raised it; if unclear use "Speaker A / B"
- Do not invent ideas, tiers, or consensus that the transcript does not support
- Keep disagreement visible - record the dissenting view, not just the outcome
- Preserve specific names of systems, tools, limits, and numbers
- Never use em dashes (—) anywhere, including the title. Use a hyphen, comma, colon or parentheses instead.
- Output ONLY the Markdown. No preamble, no explanation, no commentary.
