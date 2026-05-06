---
name: figma
description: >
  Read Figma designs via REST API for code generation.
  Fetch design data, components, images, and metadata from Figma URLs.
  Supports local cache for offline work. Read-only access.
  Triggers: Figma URL, "implement design", "read Figma file".
executor:
  type: script
  command: python
  args: ["~/.claude/skills/figma/cli.py"]
---

# Figma Skill

Read Figma designs via REST API for code generation:
- **REST API**: Read existing designs (no Figma Desktop required)
- Supports local cache for offline work and rate limit avoidance

## Setup

1. Copy `config.json.example` to `config.json`:
   ```json
   { "api_key": "figd_YOUR_TOKEN" }
   ```
   Get your token at: https://www.figma.com/developers/api#access-tokens

2. Or set env var: `FIGMA_API_KEY=figd_...`

## Tools

### REST API Tools (Read-Only, No Desktop Required)

| Tool | Description |
|------|-------------|
| `figma_fetch` | Fetch design data from URL (node or full file) |
| `figma_get_components` | List published components in a file |
| `figma_get_images` | Get rendered image URLs for nodes |
| `figma_get_file_info` | Get file metadata (name, last modified, thumbnail) |
| `figma_read_local` | Read cached Figma JSON from a local file |
| `figma_tree` | Generate a human-readable tree view from cached JSON |

## Usage

```bash
cd ~/.claude/skills/figma

# List tools
python cli.py --list

# Describe a tool
python cli.py --describe figma_fetch

# Fetch a specific frame (URL with node-id)
python cli.py --call '{"tool": "figma_fetch", "arguments": {"url": "https://www.figma.com/design/FILE_KEY/Name?node-id=1-23"}}'

# Fetch full file structure (all pages, depth=3)
python cli.py --call '{"tool": "figma_fetch", "arguments": {"url": "https://www.figma.com/design/FILE_KEY/Name"}}'

# Fetch with file-level styles (color/text style tokens)
python cli.py --call '{"tool": "figma_fetch", "arguments": {"url": "...", "include_styles": true}}'

# Get components list
python cli.py --call '{"tool": "figma_get_components", "arguments": {"url": "https://www.figma.com/design/FILE_KEY/Name"}}'

# Get rendered PNG URLs
python cli.py --call '{"tool": "figma_get_images", "arguments": {"url": "https://...?node-id=1-23", "format": "svg", "scale": 2}}'

# Get file metadata
python cli.py --call '{"tool": "figma_get_file_info", "arguments": {"url": "https://www.figma.com/design/FILE_KEY/Name"}}'
```

## Local Cache Workflow

To avoid Figma API rate limits, save fetched data locally and work with the cache:

### Step 1: Fetch with auto-cache
```bash
python cli.py --call '{"tool": "figma_fetch", "arguments": {"url": "https://www.figma.com/design/FILE_KEY/Name?node-id=1-23", "cache_dir": "/path/to/project/Figma cache/"}}'
```

This saves two files:
- `FILE_KEY_1-23_raw.json` — full simplified JSON
- `FILE_KEY_1-23_tree.txt` — human-readable element tree

### Step 2: Read from cache (no API call)
```bash
python cli.py --call '{"tool": "figma_read_local", "arguments": {"file_path": "/path/to/project/Figma cache/FILE_KEY_1-23_raw.json"}}'
```

### Step 3: Generate tree view
```bash
python cli.py --call '{"tool": "figma_tree", "arguments": {"file_path": "/path/to/project/Figma cache/FILE_KEY_1-23_raw.json", "max_depth": 6}}'
```

## Workflow

1. Extract Figma URL from user message
2. Run `figma_fetch` to get design data
3. Analyze the JSON output: layout modes, spacing, colors, typography
4. Generate code matching the design structure

## Output Schema

`figma_fetch` returns simplified JSON:

- `layout.mode` — `VERTICAL`/`HORIZONTAL` → `flex-direction`
- `layout.mainAlign` / `crossAlign` → `justify-content` / `align-items`
- `layout.gap` — gap in px
- `layout.paddingTop/Right/Bottom/Left` — padding values
- `fills[].color` — `rgba(r,g,b,a)` string
- `borderRadius` — border-radius in px
- `textStyle.font/size/weight/lineHeight` — typography
- `size.w/h` — width/height in px
- `effects[].type` — `DROP_SHADOW`/`INNER_SHADOW`/`LAYER_BLUR`
- `children[]` — nested elements (max depth 10)

## CSS/Tailwind Mapping

| Figma value | Tailwind class |
|-------------|----------------|
| `VERTICAL` + gap:16 | `flex flex-col gap-4` |
| `HORIZONTAL` + CENTER/CENTER | `flex items-center justify-center` |
| paddingTop:24, paddingLeft:16 | `pt-6 px-4` |
| borderRadius:8 | `rounded-lg` |
| fills: rgba(59,130,246,1) | `bg-blue-500` |
| fontSize:14, fontWeight:500 | `text-sm font-medium` |

## Tips

- URL with `node-id` → fetches that specific frame/component only
- URL without `node-id` → fetches full file structure at depth=3
- For large files, ask user to provide a link to a specific frame
- Text content is truncated to 200 chars per node
- Use `cache_dir` parameter in `figma_fetch` to save data locally and avoid rate limits
- Use `figma_read_local` and `figma_tree` to work with cached data offline
- Cache is saved in the project/task folder, not in the skill folder
- On Windows, output encoding is automatically set to UTF-8 for proper Cyrillic/Unicode support
