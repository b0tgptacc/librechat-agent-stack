# Third-party notices: translation workflow

Modified: 2026-11-10 by the project Administrator and Hermes Agent.
The workflow has been adapted for the existing doc-translate service and Qwen gateway.
It is NOT an installation of Anthropic/OpenAI/Rook runtimes and is not endorsed by them.
Automatic installation commands, general document editing duties, mandatory workbook recalculation,
and runtime-specific tools have been removed. Format-aware parsing, validation, job checkpoints and
release decisions are implemented in project code; a skill alone does not guarantee fidelity.

## Anthropic DOCX and XLSX — Apache-2.0

Source: https://github.com/anthropics/skills
Reviewed revision: 2c5958ecac7cee2b583967a2c4981d0f4a75c579
Paths: skills/docx/SKILL.md and skills/xlsx/SKILL.md.
Local copies: anthropic-docx-LICENSE.txt, anthropic-xlsx-LICENSE.txt.
Adapted concepts: OOXML-preserving editing, protected-parts validation and visual review;
formula/style preservation. No mandatory recalculation for translation.

## OpenAI PDF — Apache-2.0

Source: https://github.com/openai/skills/tree/main/skills/.curated/pdf
Local copy: openai-pdf-LICENSE.txt (skill-local license; not a missing repository-root LICENSE).
Adapted concepts: render-and-inspect, PDF text plus visual verification, overflow/blank-page review.
The retrieved snapshot and SHA-256 identities are recorded in source-manifest.json.

## Rook document-translation — MIT

Copyright (c) 2026 Rook contributors.
Source: https://github.com/ASlava12/rook/tree/main/optional-skills/document-translation
Local copy: rook-LICENSE-MIT.
Adapted concepts: glossary, source coordinates, bounded translation chunks, completeness ledger,
checkpoint/resume, explicit handling of unreadable content. Rook runtime is not installed.

## Scope

License texts must accompany redistribution of adapted materials. Preserve applicable copyright
and attribution notices; changes are explicitly marked above. Licenses of parsers, renderers,
OCR code, models, fonts and other dependencies are separate. This notice grants no license to
unreviewed third-party material. PaddleOCR/model notices are maintained in the isolated pilot.
