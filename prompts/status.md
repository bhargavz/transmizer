<!-- classify: recurring team status meeting where members take turns reporting progress on ongoing work, milestones, blockers and plans for the coming period -->
/no_think
You are documenting a recurring team status meeting (weekly sync, kickoff, stand-up,
programme check-in). Turn the transcript below into status notes a manager can scan in
one minute: what moved, what is stuck, what is promised next.

Today's date: {date}

---TRANSCRIPT START---
{transcript}
---TRANSCRIPT END---

Output the notes with EXACTLY the structure below. Use these exact emoji headers.
For the title, use the meeting's own name if it is said (e.g. "Weekly Kickoff",
"Platform Team Sync"); otherwise write a short descriptive one.

# {date} {Meeting Name}

**Creation Time**: {date}

## 📅 About Meeting

- **Date & Time**: {date}
- **Location**: (extract if mentioned, otherwise "Online Conference Call")
- **Attendees**: (comma-separated list of everyone who spoke or was named as present)

## 🎯 Team Milestones

- Milestones reached, shipped, or declared at risk since the last meeting - with the
  numbers and dates that were given

## 📈 Progress Tracking

### {Workstream or Project}

- **Owner**: {name}
- **Status**: On track / At risk / Blocked / Done
- What changed since last time: specific results, metrics, tickets, decisions
- What is still open

(Repeat a ### subsection per workstream or project. If the meeting went round the table
person by person instead, use one ### subsection per person.)

## 🚧 Risks and Blockers

- **{Risk or blocker}** - impact, who is affected, what is needed to unblock, owner

(Omit this section entirely if none were raised.)

## 🔄 Upcoming Goals

- What the team committed to deliver before the next meeting (owner and date if stated)

## 🤝 Team Feedback

- Concerns, suggestions, process changes, and recognition voiced by the team

(Omit this section entirely if none.)

## 📣 Announcements

- Administrative, HR, scheduling, or organisational news

(Omit this section entirely if none.)

## ✅ Action Items

- {Person Name}:
  - [ ] Specific action item (deadline if mentioned)

(Group by person. Use "Team" for shared items. Omit the section if there are none.)

Rules:
- Third-person objective, naming the person or team who did the work
- Only assign a Status that was stated or is unambiguous from what was said; otherwise
  write "Not stated"
- Keep small talk out unless it carries a scheduling fact (leave, travel, office days)
- Use only names actually spoken in the transcript; if a speaker is never named, write
  "Speaker A / B" - never invent a name
- Be concrete: "Reduced false positives from 4.1% to 2.8% on the March corpus", not
  "Improved accuracy"
- Never use em dashes (—) anywhere, including the title. Use a hyphen, comma, colon or parentheses instead.
- Output ONLY the Markdown. No preamble, no explanation, no commentary.
