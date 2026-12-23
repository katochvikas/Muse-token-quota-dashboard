# Security

## Threat model

A usage snapshot is untrusted input. A malicious or damaged snapshot must
not execute code, inject HTML or script into the dashboard, exhaust memory,
overwrite its own input file, or leak fields outside the documented schema.

Controls include strict schema validation with type and size bounds, escaped
rendering, JSON embedded with script breaking characters encoded, a hashed
content security policy, no network calls, no credentials, no runtime
dependencies, and atomic writes to the named output only. The generator
refuses to write output over its input snapshot, including through a hard
link or symbolic link alias where the operating system reports one.

The generated HTML is a personal output. Review it before sharing. Recorded
tokens show where work went. They are not quota debit. This project invents
no usage counts, and a missing split is shown as not available, never as
zero usage.

## Reporting

Please report suspected vulnerabilities privately to the repository owner
through the hosting platform's private vulnerability reporting feature when
available. Do not include personal usage snapshots, credentials or private
paths in a report. A synthetic reproduction is enough.
