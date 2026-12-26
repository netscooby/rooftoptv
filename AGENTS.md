# Rooftop TV contributor rules

## Documentation

Treat every tracked file as distributable, including files included only in the
complete source archive. End-user guides must help readers download, install,
configure, use, update or recover the released product. Contributor guides must
explain portable development, build and verification procedures. Keep source-build
instructions separate from end-user installation steps.

Preserve useful technical guidance, access requirements, compatibility constraints,
actionable limitations and required attribution. State current behavior directly.
Do not include conversational history, personal decision attribution, review
outcomes, approval records, development chronology or publication plans. Keep
internal discussions and operational evidence outside tracked and distributed files.
Apply these rules while writing each change.

Before declaring documentation complete, read each affected document and its
immediate linked guidance in full for reader purpose, consistency, duplication
and obsolete content. Searches and automated checks supplement this review.

## Privacy

Do not commit, share or distribute private information without explicit approval
of the specific content and intended disclosure. This includes source, examples,
fixtures, logs, screenshots, commit/tag metadata, CI output and release assets.

Use placeholders or clearly labeled synthetic examples for deployment hosts,
network addresses, SSH targets, identities, contact details, workstation/signing
paths and environment-specific commands. Never include credentials, tokens,
private keys, encoded keystores or actual viewing/recording history. Public
certificate fingerprints, dependency attribution, public project identifiers and
secret names without values may be documented. Public program listings are not
inherently private, but their connection to a person's activity can be.

Review staged content and generated artifacts before distribution. Review every
branch/tag, reachable history, metadata, CI log and downloadable asset before
publication. Unresolved private information blocks publication. Current-file edits
do not erase history or hosted objects. Do not rewrite history, change remote
access, replace releases or deploy without specific authorization.

Preserve the captures in `docs/images/features/` and `docs/images/web-tools/`,
including their program information and UI content. Do not substitute synthetic
content. Keep addresses masked as `192.168.x.x` and exclude browser chrome and
server addresses. Review replacement captures separately; existing captures do
not authorize other disclosures.

## Language and compatibility

Use US English in RooftopTV-authored documentation, user-facing text, comments
and synthetic examples. Preserve externally authored text, licenses, attribution
and quoted output verbatim. Preserve protocol/schema names, API routes and
persisted identifiers; editorial cleanup must not change compatibility contracts.

## Build and verification

Follow [source builds](docs/BUILD.md) and [test instructions](tools/test/README.md).
Run checks appropriate to the change. Keep tests isolated from installed services,
real tuner activity and recording data unless that access is explicitly requested.
Keep operational records and raw evidence in ignored or access-controlled storage;
verify ignored status and never force-add them.

Run `python tools/privacy_check.py` on tracked working files and
`python tools/privacy_check.py --history` before publication. Scan every
distributable with `--archive <ASSET>`, including nested source, installer and APK
contents. Supplement automated gates with manual review; do not claim universal
detection or bypass a failed check. Enable the supplied hooks with
`git config core.hooksPath .githooks`. See the build guide for privacy-gate setup.
