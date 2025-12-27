# Portable Populi Cartridge Converter (PPCs)

The **Portable Populi Cartridge Converter** is a utility designed to convert Blackboard course export cartridges into Populi-compatible import cartridges.

Rather than attempting a direct one-to-one translation, PPC restructures Blackboard-exported content to mirror a predefined Populi cartridge template. This ensures that Populi receives files, metadata, and directory structures in a form it can reliably ingest.

The goal of this project is portability, repeatability, and structural accuracy.

---

## What This Tool Does

- Reads Blackboard course export cartridges
- Extracts supported content, files, and metadata
- Normalizes naming, structure, and references
- Repackages content to match a predefined Populi import cartridge template
- Outputs a Populi-ready cartridge suitable for upload

---

## What This Tool Does Not Do

- It does not attempt to perfectly preserve Blackboard-specific behaviors or layouts
- It does not replicate Blackboard UI or course flow
- It does not modify or manage content inside Populi after import
- It is not a general LMS migration tool

This tool is specifically designed around known Populi import expectations.

---

## Why This Exists

Blackboard and Populi use fundamentally different assumptions about course structure and content organization. Direct imports are not supported between the two platforms.

PPC bridges that gap by treating Populi import cartridges as a known target format and reshaping Blackboard exports to match that format as closely as possible.

---

## Input and Output

### Input

- Blackboard course export cartridge  
  File type: `.imscc` (ZIP-based)

### Output

- Populi-compatible import cartridge  
  File type: `.imscc` (ZIP-based)

The output cartridge mirrors a pre-prepared Populi template rather than attempting a raw structural translation.

---

## Design Philosophy

- Deterministic output
- Explicit structure over heuristic guessing
- Template-driven conversion
- Portable execution without external system dependencies where possible

---

## Status

This project is under active development.

Not all Blackboard content types are supported yet, and some elements may require manual review after import.

---

## Intended Users

- Developers
- Instructional technologists
- Institutions migrating content from Blackboard to Populi
- Anyone needing a repeatable, inspectable conversion process

---

## Disclaimer

Populi and Blackboard are third-party platforms.

This project is not affiliated with, endorsed by, or supported by either company.

Use at your own discretion and always validate imported content inside Populi before publishing courses.
