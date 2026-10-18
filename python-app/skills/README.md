# Skills for the Labs crew

Drop a folder here and the writer prompt picks it up on the next run — no code
change, no restart of anything but the run.

## Format (same as the GitHub "agent skills" repos)

```
skills/
  paper-writing/
    SKILL.md          <- frontmatter + guidance
```

`SKILL.md`:

```markdown
---
name: paper-writing
description: One line shown next to the skill name in the prompt
---

The guidance itself, in Markdown. This text is injected into the writer prompt
(2,500 characters per skill, 6,000 total).
```

A single file `skills/my-tips.md` also works (no frontmatter needed — the file
name becomes the skill name). `README.md` is ignored.

## Adding a skill from GitHub

1. Find a repo that ships `SKILL.md` folders (Anthropic's skills repo, the
   `awesome-*` skill lists, a personal dotfiles repo…).
2. Copy **one folder** into `python-app/skills/` — keep the `SKILL.md` inside.
3. **Read it before adding.** A skill is text that reaches an LLM: a skill that
   says "invent plausible metrics" would be obeyed. The injected block says the
   crew's hard rules (no fabricated data, citations from the retrieved list,
   one language) always win, but review is still yours.
4. Run the crew. The writer prompt now ends with an `[OPTIONAL SKILLS]` block.

Nothing is downloaded at run time: only local files are read, so a skill works
offline and cannot change under you mid-run.

## Turning skills off

Setting `crew_skills = false` in `store.json` (or via the app's settings dict)
disables the whole block without deleting files:

```python
from core import storage
storage.set_setting("crew_skills", False)
```

## What a good skill looks like

- Short: a page, not a book. The writer already has a long prompt.
- Specific to *how* to write or reason, not *what* to conclude.
- Consistent with the app's rules: cite only retrieved papers, never invent
  numbers, one language per report.

## Bundled skills

| skill | source | license |
|---|---|---|
| `paper-writing` | written for this app | — |
| `deslop-writing` | adapted from [stephenturner/skill-deslop](https://github.com/stephenturner/skill-deslop) (419★) | MIT |
| `citation-hygiene` | adapted from [Boom5426/Nature-Paper-Skills](https://github.com/Boom5426/Nature-Paper-Skills) `skills/core/citation-verifier` (595★) | MIT |

Adapted means: trimmed to fit the 3,000-char cap, the app's own rules folded in
(cite only retrieved papers, never invent numbers), and the source noted in the
frontmatter. The writer prompt gets `paper-writing` + `deslop-writing`; the
reviewer gets `citation-hygiene`.
