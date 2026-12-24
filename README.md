# Muse Token Quota Dashboard

A small, offline dashboard that shows where Muse quota and recorded tokens
go. It uses only the Python standard library, makes no network calls, uses
no credentials, and renders one self contained static HTML page from a
snapshot JSON file you supply.

Recorded tokens show where work went. They are not quota debit. Official
quota stays separate from recorded shares, every share names its
denominator, and a missing split is shown as not available, never as zero
usage.

![Muse Token Quota Dashboard sample](docs/social-preview.svg)

Sample data only in the image above.

## Install with Muse

Copy this prompt and send it to your Muse:

```text
Install the Muse Token Quota Dashboard from https://github.com/katochvikas/Muse-token-quota-dashboard
First inspect and vet the repository code and documentation before running anything, then run its tests.
If it is safe, build my private dashboard from my own verified usage snapshot only.
Invent no token counts, quota limits, percentages or category splits.
Label missing splits as not available, never as zero usage.
Recorded tokens show where work went. They are not quota debit.
Keep my snapshot and generated page private and unpublished.
Use no credentials and make no network calls.
Ask me before any external write or publication.
```

## Quick start

Render the synthetic sample:

```bash
python3 muse_token_quota_dashboard.py --sample --output token-quota-dashboard.html
```

Render your own snapshot:

```bash
python3 muse_token_quota_dashboard.py --input snapshot.json --output token-quota-dashboard.html
```

Write the synthetic sample snapshot to edit as a starting point:

```bash
python3 muse_token_quota_dashboard.py --write-sample snapshot.json
```

The sample in `examples/sample-snapshot.json` is synthetic. Its labels and
numbers are invented for demonstration and the rendered page carries a
Sample data badge. Your own snapshot and generated page are personal
outputs. Keep them private and review before sharing anything.

## What it shows

- Official quota percent, plan label, reset time and additional token
  label, kept separate from recorded token shares.
- A window toggle between the current weekly window and all recorded
  rows. Hero totals, tiles, breakdowns, scheduled totals and explore rows
  follow the chosen window.
- Toggle stat tiles for quota used, recorded total, main chat share, side
  chats share, not linked share, Feed share, browser share and scheduled
  direct worker total. Selecting a tile filters the explore list.
  Selecting it again clears the filter. Tiles overlap and must not be
  added together.
- Breakdown bar panels by conversation, by work type and by day. Exact
  value first, percent second, denominator named. Conversation and work
  type bars filter the explore list. The two views overlap and must not
  be added together.
- A definition disclosure. Its first line states that recorded tokens
  show where work went and are not quota debit.
- Coverage tiles for recorded rows, scheduled coverage, phone ledger
  entries, caller token status, cached rows checked, reasoning rows
  checked, browser tasks and Feed runs.
- Split out panels for scheduled work direct worker rows by job with run
  coverage, phone and voice rows, and cached input and reasoning status.
  These panels overlap the main views. Scheduled direct worker totals are
  a floor, because delegated work spawned by a run may not link back.
- Preset pills for top consumers, side chats, not linked, browser and
  Feed, scheduled jobs, phone and voice, and not available splits.
- An explore list that unifies conversation, work type, scheduled job,
  phone and voice, cached input and reasoning rows. Search supports
  qualifiers `type:chat`, `type:work`, `type:job`, `is:weekly`, `is:all`
  and `is:missing`. Multiple words narrow results.
- Sort, rows per page, type and availability filters, a sticky toolbar
  with Cards Compact Minimal Table density, Group by None Type
  Availability, Fields toggles for Share Rows Notes, and Clear all.
- Pagination with First, Previous, numbered pages, Next and Last. The N
  and P keys change page when you are not typing.
- A Details dialog for every row and Compare for two rows with a sticky
  tray and a compare dialog. No score or recommendation is shown.
- A workspace bar with section links, Quick jump, System Light Dark theme
  in page memory, and a Shortcuts dialog. Control K or Command K opens
  Quick jump. Slash focuses search. Question mark opens shortcuts.
  Escape closes a dialog.
- Responsive phone stacking, dark theme, visible focus rings, reduced
  motion support, forced colors support, an empty state with recovery,
  and print output with every matching row.
- An Install panel with a copyable generic prompt.

Visible page text carries no hyphen or dash character. Snapshot text
fields must follow the same rule. The generator rejects a label that
contains one and names the field, instead of silently rewriting a real
label. Rephrase with words, for example a date range written with the word
to.

## Snapshot schema

The snapshot is one JSON object. Unknown fields are rejected, duplicate
keys are rejected, and non finite numbers are rejected. Counts are whole
numbers. A count that is not available is `null`, never zero. Zero means a
true recorded zero.

Top level fields:

- `schema_version`: must be `1`.
- `sample`: optional boolean. When true, the page shows a Sample data
  badge.
- `generated_at`: display text for when the snapshot was generated.
- `refresh_label`: display text for the refresh cadence.
- `quota`: object with `percent_used` from 0 to 100, `label`,
  `plan_label`, `reset_at` and `additional_label`.
- `windows`: object with `weekly` and `all`. Each window has `label`,
  `range_label`, `total`, `input`, `output` and `rows`.
- `conversations`: list of rows with `label`, `group`, `weekly`, `all`,
  `rows` and `note`. Group values such as Main, Side chats and Not linked
  drive the summary tiles.
- `work_types`: list of rows with `label`, `weekly`, `all`, `rows` and
  `note`. Labels Feed and Browser work drive their summary tiles.
- `daily`: list of rows with `label` and `total`.
- `scheduled`: object with `coverage` and `jobs`. Coverage has
  `total_runs`, `worker_runs`, `weekly_runs`, `weekly_worker_runs` and
  `note`. Each job has `label`, `worker_runs`, `weekly`, `all`, `rows`
  and `note`.
- `phone_voice`: object with `ledger_entries`, `caller_status` and
  `rows`. Each row has `label`, `weekly`, `all`, `rows` and `note`.
- `splits`: object with `cached_input` and `reasoning`. Each has
  `status`, `rows_checked`, `total` and `note`. Use a null total when the
  split is not available.
- `activity`: object with `browser_tasks`, `browser_steps`,
  `feed_succeeded` and `feed_failed`. Activity counts are never converted
  to tokens.
- `method_notes`: list of plain method and limit notes shown on the page.

Conversation rows and work type rows should each sum to the window total.
When they do not, the page shows a coverage warning instead of hiding the
gap. Scheduled job shares use the scheduled panel total as denominator.
Phone, voice, cached input and reasoning rows carry no share denominator.

See `examples/sample-snapshot.json` for a complete synthetic example.

## Safety

Snapshot text is untrusted. The generator validates types and bounds,
rejects unknown fields, encodes embedded JSON so a label cannot break out
of the data block, renders text through text nodes only, sets a hashed
content security policy, and loads no external assets. Output writes are
atomic. The generator refuses to overwrite its input snapshot, including
through a hard link alias, and refuses a symlinked output path.

## Development

Run the tests:

```bash
python3 -W error -m unittest discover -s tests -v
```

Every push to main runs the tests and creates a GitHub release whose
version comes from the major and minor version in `pyproject.toml` plus
the workflow run number.

## License

MIT. See `LICENSE`.

## Design specification

The generated page follows one professional UI design specification.
Apple guidance governs usability and accessibility.
One spacing scale only, base 4 pixels, layout gaps in multiples of 8.
Breakpoints are 600, 840, 1200, and 1600 pixels.
Wide content maximum is 1296 pixels including margins.
Type roles are Display, Headline, Title, Body, Body small, Label, and Caption.
Weights are 400 and 600 only.
Targets are at least 44 by 44 pixels.
Focus ring is 2 pixels with 2 pixel offset.
Cards use radius 12. Controls use radius 8. Chips use pill radius.
Motion uses 150 milliseconds for small state change and 250 milliseconds for panel or dialog entry.
Reduced motion removes movement. Forced colors and print views are supported.

Named exceptions: border 1 pixel, focus ring 2 pixels, focus offset 2 pixels,
optical icon shift 2 pixels, target 44 pixels, pill radius, fluid layout for
wide data regions, and user chosen compact density for data lists only.
Compact density never applies to menus, dialogs, forms, or navigation.
