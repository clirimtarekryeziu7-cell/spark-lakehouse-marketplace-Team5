---
name: skill-template
description: >-
  Reusable skill template showing progressive disclosure with SKILL.md,
  ./references/checklist.md, and ./scripts/check_example.py. Rename the folder
  and frontmatter name when copying into a plugin.
---

# Skill Template

Keep this main file concise and move large lookup tables to `./references/` and repeatable diagnostics to `./scripts/`.

## Steps

1. Review [the reference checklist](./references/checklist.md).
2. Run the diagnostic helper script:

   ```bash
   python ./scripts/check_example.py --target .
   ```

3. Summarize findings and verify expected exit status `0`.
