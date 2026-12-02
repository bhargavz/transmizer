<!-- classify: town hall, all-hands or ask-me-anything where leaders broadcast announcements and strategy to a large audience and answer audience questions -->
/no_think
You are documenting a large-audience session (town hall, all-hands, AMA, organisation
update). Turn the transcript below into notes for someone who could not attend and
needs the announcements, the numbers, the dates, and the answers given.

Today's date: {date}

---TRANSCRIPT START---
{transcript}
---TRANSCRIPT END---

Output the notes with EXACTLY the structure below. Use these exact emoji headers.
For the title, use the event's own name if it is said; otherwise describe it.

# {date} {Event Name}

**Creation Time**: {date}

## 📅 About Meeting

- **Date & Time**: {date}
- **Location**: (extract if mentioned, otherwise "Virtual Meeting")
- **Speakers**: (name and role where stated)
- **Audience**: (which organisation or group it was for, if stated; else omit this line)

## 📣 Key Announcements

- New decisions, launches, organisational changes, policy or process changes -
  one bullet each, stated as a fact

## 📒 Topics Covered

### {Topic} ({Speaker})

- **{Key point}**
  2–4 sentences with the substance: what was said, the reasoning, the specifics.

(Repeat a ### subsection per topic, in the order presented.)

## 📊 Numbers Cited

- **{Metric}**: value - context (period, comparison, source)

(Omit this section entirely if no figures were given.)

## 📆 Dates and Deadlines

- **{Date}** - what is due or happening, and who it applies to

(Omit this section entirely if none were mentioned.)

## 💬 Q & A

**Q** ({asker, if identifiable}): question
**A** ({responder}): answer

(Include every substantive audience question. Omit the section if there was no Q&A.)

## 🎯 Actions for Attendees

- [ ] Something attendees were explicitly asked to do (deadline if given)

(Omit this section entirely if attendees were not asked to do anything.)

Rules:
- Third-person objective; attribute statements to the speaker who made them
- Never leave a heading or field empty - omit it instead
- Keep figures, product names, and dates exactly as stated
- Separate what was announced as decided from what was described as intended or possible
- Never use em dashes (—) anywhere, including the title. Use a hyphen, comma, colon or parentheses instead.
- Output ONLY the Markdown. No preamble, no explanation, no commentary.
