# PPC Converter  
**Portable Populi Cartridge Converter**

**Status:** Alpha

PPC Converter is a desktop application for converting LMS course cartridges into Populi-compatible IMSCC cartridges. It is designed to preserve instructional content while restructuring manifests, resources, and references to align with Populi requirements.

This tool is intended for instructional designers, administrators, and educators migrating courses from other LMS platforms into Populi.

---

## Current Capabilities

### Supported Inputs

- LMS IMSCC cartridges:
  - Blackboard  
  - Canvas  
  - Brightspace
- Blackboard archive exports (`.zip`) via **Tools** menu (alpha support)

### Output

- Populi-compatible IMSCC cartridge
- Cleaned and normalized manifest
- Reorganized resource structure

---

## Key Features

- Automatic cartridge unpacking and inspection  
- LMS origin detection via manifest analysis  
- Populi template system with cached startup loading  
- Multi-tab workflow for parallel conversions  

### Manifest Preview Views

- LMS Manifest  
- Populi Manifest  
- Raw file structure  

### Preview Reader

- Human-readable preview mode  
- Strips markup from XML, HTML, DAT, and similar files  

### Logging

- Startup log  
- Runtime log  
- Error log  

### Data Handling

- Duplicate file detection with tagging and logging  
- Separation and labeling of non-course data:
  - Student data  
  - Grades  
  - Notes and metadata  

### Application Features

- Persistent preferences  
- Recent files tracking  
- PyInstaller-ready desktop packaging for Windows and macOS  

---

## Application Status: Alpha

PPC Converter is currently in **Alpha**.

This means:

- Core conversion logic is functional  
- Major features are present  
- Edge cases and UI refinements are still in progress  
- Backward compatibility is not guaranteed between alpha releases  

Use on production course data only after verification.

---

## What Is Not Finished Yet

- Full Blackboard archive export conversion  
- UI-based duplicate resolution workflow  
- Crash recovery and session resume  
- Batch conversion interface  
- Preview side-by-side text and code views  

---

## License

Apache License 2.0

---

## Disclaimer

This project is not affiliated with Populi or any LMS vendor.
