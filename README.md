# ppcs-converter
# Portable Populi Cartridge Converter (PPCs)

The **Portable Populi Cartridge Converter (PPCs)** is a utility designed to convert **Blackboard course export cartridges** into **Populi-compatible import cartridges**.

Blackboard exports courses as **`.imscc` files**, which are **ZIP archives with a specific internal structure**. PPCs treats these files as **IMS Common Cartridge packages** by unpacking them, parsing their internal manifests and content, and rebuilding the course into a new cartridge rather than passing the archive through unchanged.

Rather than attempting a direct one-to-one translation between LMS platforms, PPCs restructures Blackboard-exported content to conform to a **known, predefined Populi cartridge format**. This approach prioritizes structural correctness and import reliability over visual or behavioral parity.

The result is a cartridge that Populi can ingest consistently, with files, metadata, and directory structures placed where Populi expects them to be.

---

## What This Tool Does

- Accepts Blackboard course export cartridges (`.imscc`)
- Renames and unpacks `.imscc` files as ZIP archives
- Parses internal manifests, XML, and referenced content
- Extracts supported files, content, and metadata
- Normalizes naming, structure, and references
- Rebuilds the course to match a predefined Populi import cartridge template
- Outputs a Populi-compatible import cartridge (`.zip`)

---

## What This Tool Does Not Do

- It does not perform a direct archive-level or byte-for-byte conversion
- It does not preserve Blackboard-specific layouts, workflows, or UI behavior
- It does not replicate Blackboard navigation or course flow
- It does not modify content after it has been imported into Populi
- It is not a general-purpose LMS migration tool

This tool is intentionally scoped around **Populi’s known import expectations**, not full feature parity between platforms.

---

## Why This Exists

Blackboard and Populi are built on fundamentally different assumptions about course structure, file placement, and content references. Populi does not support direct Blackboard imports.

PPCs bridges this gap by treating **Populi’s import cartridge format as the authoritative target** and reshaping Blackboard exports at the **content and structure level** to match it as closely and predictably as possible.

This avoids brittle heuristics and reduces import failures caused by unexpected or incompatible structures.

---

## Input and Output

### Input

- Blackboard course export cartridge (`.imscc`)

### Output

- Populi-compatible import cartridge (`.zip`)

The output cartridge mirrors a **pre-prepared Populi template**, rather than attempting a raw or inferred translation.

---

## Design Philosophy

- Deterministic, repeatable output
- Explicit structure over heuristic guessing
- Template-driven conversion
- Portable execution, designed to run without system-level dependencies where possible

---

## Status

This project is under active development.

Not all Blackboard content types are currently supported. Some elements may require manual review or adjustment after import into Populi.

---

## Intended Users

- Developers
- Instructional technologists
- Institutions migrating course content from Blackboard to Populi
- Anyone needing a repeatable, inspectable conversion process

---

## Running the CLI on Windows

PPCs is designed to be portable and can be run without installation when executed from its directory. Use **PowerShell** or **Command Prompt**.

### Portable (no installation)

When running PPCs directly from a folder (for example, from a flash drive or extracted archive), invoke the module through Python:

python -m ppcs --help
python -m ppcs -v input.imscc output.imscc

arduino
Copy code

Requirements:
- Python 3.x available on the system PATH
- The `ppcs` package present in the working directory or Python module path

### Installed via pip

If PPCs has been installed using `pip`, a command-line entry point is registered automatically:

ppcs --help
ppcs -v input.imscc output.imscc

vbnet
Copy code

Requirements:
- Python installed on the system
- The Python Scripts directory available on PATH (handled automatically by pip in most cases)

### Bundled executable (optional)

If using a packaged executable build (for example, created with PyInstaller), run the executable directly:

ppcs.exe --help
ppcs.exe -v input.imscc output.imscc

csharp
Copy code

In this mode, Python is not required to be installed on the system.
```
---

## Disclaimer

Populi and Blackboard are third-party platforms. This project is not affiliated with, endorsed by, or supported by either company.

Always validate imported content inside Populi before publishing courses.
