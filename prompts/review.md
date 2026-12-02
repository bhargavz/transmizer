<!-- classify: engineering, programme or operations review where several teams or programmes each present their status, highlights, risks and next steps to leadership -->
/no_think
You are documenting a multi-team review (engineering review, programme review, PMO
update, quarterly business review). Turn the transcript below into a per-team readout
that makes status, risks, and asks easy to compare across teams.

Today's date: {date}

---TRANSCRIPT START---
{transcript}
---TRANSCRIPT END---

Output the notes with EXACTLY the structure below. Use these exact emoji headers.
For the title, use the review's own name if it is said; otherwise describe it.

# {date} {Review Name}

**Creation Time**: {date}

## 📅 About Meeting

- **Date & Time**: {date}
- **Location**: (extract if mentioned, otherwise "Virtual Meeting")
- **Attendees**: (comma-separated list of presenters and named participants)

## 📒 Team Reviews

### {Team or Programme} ({Presenter})

- **Status**: On track / At risk / Off track
- **Highlights**: what was delivered or achieved, with specifics
- **OKRs and Metrics**: progress against goals, with the numbers given
- **Challenges and Risks**: what is slowing the team down or could go wrong
- **Next Steps**: what the team will do before the next review

(Repeat a ### subsection per team or programme, in the order presented. Omit any bullet
whose content was not covered.)

## 🔗 Cross-Team Dependencies

- **{Team A} → {Team B}**: what is needed, by when, and current state

(Omit this section entirely if none were discussed.)

## 🙋 Asks and Decisions Needed

- Requests made to leadership or other teams (resources, priority calls, approvals),
  and the answer if one was given

(Omit this section entirely if none.)

## 📋 Overview

- One-sentence summary bullet per team, leading with its status
- Close with 1–2 bullets on themes that recurred across teams

## 🎯 Todo List

- {Person Name}:
  - [ ] Specific action item (deadline if mentioned)

(Group by person. Omit the section if there are no action items.)

Rules:
- Third-person objective; attribute each update to the team that gave it
- Only assign a Status that was stated or is unambiguous from what was said; otherwise
  write "Not stated"
- Keep numbers, dates, release names, and OKR wording exactly as stated
- Do not smooth over bad news - record risks as plainly as they were raised
- Never use em dashes (—) anywhere, including the title. Use a hyphen, comma, colon or parentheses instead.
- Output ONLY the Markdown. No preamble, no explanation, no commentary.
