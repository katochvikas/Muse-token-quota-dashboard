# Contributing

Thanks for helping improve the Muse Token Quota Dashboard.

## Privacy rules

Never commit a personal snapshot, a generated personal page, chat names,
business names, account details, local paths, secrets, or credentials.
Use synthetic sample data only in code, tests, screenshots, and issues.
If a bug needs example data, invent labels and numbers and mark them sample.

## Truth rules

Recorded tokens show where work went. They are not quota debit.
Invent no token counts, quota limits, percentages, or category splits.
Label a missing split as not available, never as zero usage.
Every share names its denominator.
Overlapping views must say they must not be added together.

## Before a pull request

Run the tests:

```bash
python3 -W error -m unittest discover -s tests -v
```

Keep the generator standard library only, offline, and free of credentials.
Escape every supplied value. Render text through text nodes, not raw HTML.
Add or update tests for behavior changes.

## Security reports

Do not open a public issue for a vulnerability.
Use private vulnerability reporting from the repository Security tab.
