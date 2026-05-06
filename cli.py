#!/usr/bin/env python3
"""Figma Design CLI — script-based CLI for Figma REST API.

Usage:
  python cli.py --list
  python cli.py --describe figma_fetch
  python cli.py --call '{"tool": "figma_fetch", "arguments": {"url": "https://figma.com/..."}}'
"""

import io
import json
import os
import re
import sys
import urllib.request
import urllib.error

# --- Config ---

CONFIG_PATH = os.path.join(os.path.dirname(__file__), "config.json")


def load_config():
    if os.path.exists(CONFIG_PATH):
        with open(CONFIG_PATH) as f:
            return json.load(f)
    return {}


_config = load_config()

# Support multiple API keys with fallback
# Priority: config profiles (in order) -> single api_key -> env var
FIGMA_API_KEYS = []
if "profiles" in _config:
    # Multi-profile config - use order from config.json
    for profile_name, profile_data in _config["profiles"].items():
        key = profile_data.get("api_key")
        if key:
            FIGMA_API_KEYS.append(("profile:" + profile_name, key))
elif "api_key" in _config:
    # Single key in config
    FIGMA_API_KEYS.append(("config", _config["api_key"]))

# Environment variable as fallback
env_key = os.environ.get("FIGMA_API_KEY")
if env_key:
    FIGMA_API_KEYS.append(("env", env_key))

FIGMA_API_BASE = "https://api.figma.com/v1"

# --- Tool catalog ---

TOOL_CATALOG = {
    "figma_fetch": {
        "description": (
            "Fetch design data from a Figma URL. Auto-detects single node vs full file. "
            "Returns simplified JSON with layout, spacing, colors, typography, effects."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "url": {
                    "type": "string",
                    "description": (
                        "Figma URL. Can be a file URL (returns all pages/frames at depth=3) "
                        "or a URL with node-id parameter (returns that specific node/frame)."
                    ),
                },
                "include_styles": {
                    "type": "boolean",
                    "description": "Also fetch file-level style definitions (colors, text styles). Default: false",
                },
                "cache_dir": {
                    "type": "string",
                    "description": "Directory to save fetched JSON + tree file. Files: {fileKey}_{nodeId}_raw.json and _tree.txt",
                },
            },
            "required": ["url"],
        },
    },
    "figma_get_components": {
        "description": "Get list of published components in a Figma file.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "url": {"type": "string", "description": "Figma file URL"},
            },
            "required": ["url"],
        },
    },
    "figma_get_images": {
        "description": (
            "Get rendered image URLs for specific nodes in a Figma file. "
            "Useful for exporting assets or previewing components."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "url": {
                    "type": "string",
                    "description": "Figma URL with node-id parameter for a specific node",
                },
                "node_ids": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Additional node IDs to render (e.g. ['1:23', '4:56'])",
                },
                "format": {
                    "type": "string",
                    "enum": ["png", "jpg", "svg", "pdf"],
                    "description": "Image format. Default: png",
                },
                "scale": {
                    "type": "number",
                    "description": "Export scale multiplier (1–4). Default: 1",
                },
            },
            "required": ["url"],
        },
    },
    "figma_get_file_info": {
        "description": "Get basic metadata about a Figma file: name, last modified, version, thumbnail.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "url": {"type": "string", "description": "Figma file URL"},
            },
            "required": ["url"],
        },
    },
    "figma_read_local": {
        "description": "Read cached Figma JSON from a local file. Returns the same structure as figma_fetch.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "file_path": {
                    "type": "string",
                    "description": "Absolute path to a cached Figma JSON file",
                },
            },
            "required": ["file_path"],
        },
    },
    "figma_tree": {
        "description": (
            "Generate a human-readable tree view from cached Figma JSON. "
            "Shows element hierarchy with types, sizes, and text content."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "file_path": {
                    "type": "string",
                    "description": "Absolute path to a cached Figma JSON file",
                },
                "max_depth": {
                    "type": "integer",
                    "description": "Maximum tree depth to display. Default: 15",
                },
            },
            "required": ["file_path"],
        },
    },
    # --- MCP Server tools (requires Figma Desktop) ---
}

# --- API helpers ---


def _api_get(endpoint: str) -> dict:
    """Make Figma REST API request with automatic fallback between API keys."""
    if not FIGMA_API_KEYS:
        raise RuntimeError(
            "No Figma API key configured. "
            "Add 'api_key' or 'profiles' to config.json, or set FIGMA_API_KEY env var."
        )

    url = f"{FIGMA_API_BASE}/{endpoint}"
    last_error = None

    for source, api_key in FIGMA_API_KEYS:
        req = urllib.request.Request(url, headers={"X-Figma-Token": api_key})
        try:
            with urllib.request.urlopen(req) as resp:
                return json.loads(resp.read().decode())
        except urllib.error.HTTPError as e:
            # 403 Forbidden or 404 Not Found - try next key
            if e.code in (403, 404):
                last_error = e
                continue
            # Other errors - fail immediately
            body = e.read().decode() if e.fp else ""
            raise RuntimeError(f"Figma API error {e.code}: {body}")

    # All keys failed with 403/404
    if last_error:
        body = last_error.read().decode() if last_error.fp else ""
        raise RuntimeError(
            f"Access denied with all API keys. Last error {last_error.code}: {body}"
        )
    raise RuntimeError("Failed to fetch from Figma API")




def _parse_figma_url(url: str) -> tuple:
    """Return (file_key, node_id | None)."""
    patterns = [
        r"figma\.com/(?:file|design)/([a-zA-Z0-9]+)",
        r"figma\.com/proto/([a-zA-Z0-9]+)",
        r"figma\.com/board/([a-zA-Z0-9]+)",
    ]
    file_key = None
    for p in patterns:
        m = re.search(p, url)
        if m:
            file_key = m.group(1)
            break
    if not file_key:
        return None, None

    node_id = None
    node_match = re.search(r"node-id=([^&]+)", url)
    if node_match:
        node_id = node_match.group(1).replace("-", ":")
    return file_key, node_id


def _simplify_node(node: dict, depth: int = 0) -> dict:
    """Reduce a Figma node to essential layout/style properties."""
    result = {"name": node.get("name"), "type": node.get("type")}

    bbox = node.get("absoluteBoundingBox")
    if bbox:
        result["size"] = {"w": bbox.get("width"), "h": bbox.get("height")}

    layout = {}
    mapping = {
        "layoutMode": "mode",
        "primaryAxisAlignItems": "mainAlign",
        "counterAxisAlignItems": "crossAlign",
        "itemSpacing": "gap",
    }
    for src, dst in mapping.items():
        if node.get(src) is not None:
            layout[dst] = node[src]
    for pad in ("paddingTop", "paddingRight", "paddingBottom", "paddingLeft"):
        if node.get(pad) is not None:
            layout[pad] = node[pad]
    if layout:
        result["layout"] = layout

    fills = [f for f in node.get("fills", []) if f.get("visible", True)]
    if fills:
        simplified = []
        for f in fills:
            fd = {"type": f.get("type")}
            if f.get("color"):
                c = f["color"]
                r, g, b = int(c["r"] * 255), int(c["g"] * 255), int(c["b"] * 255)
                fd["color"] = f"rgba({r},{g},{b},{round(c.get('a', 1), 2)})"
            simplified.append(fd)
        result["fills"] = simplified

    if node.get("cornerRadius") is not None:
        result["borderRadius"] = node["cornerRadius"]

    effects = [e for e in node.get("effects", []) if e.get("visible", True)]
    if effects:
        result["effects"] = [
            {"type": e.get("type"), "radius": e.get("radius")} for e in effects
        ]

    style = node.get("style", {})
    if style:
        ts = {}
        for src, dst in [
            ("fontFamily", "font"),
            ("fontSize", "size"),
            ("fontWeight", "weight"),
            ("lineHeightPx", "lineHeight"),
            ("letterSpacing", "letterSpacing"),
            ("textAlignHorizontal", "align"),
        ]:
            if style.get(src):
                ts[dst] = style[src]
        if ts:
            result["textStyle"] = ts

    if node.get("characters"):
        result["text"] = node["characters"][:200]
    if node.get("opacity") is not None and node["opacity"] != 1:
        result["opacity"] = node["opacity"]

    children = node.get("children", [])
    if children and depth < 10:
        result["children"] = [_simplify_node(c, depth + 1) for c in children]

    return result


def _generate_tree(node: dict, indent: int = 0, max_depth: int = 15) -> str:
    """Generate a human-readable tree from a simplified Figma node."""
    if indent > max_depth:
        return ""

    lines = []
    prefix = "  " * indent + ("├─ " if indent > 0 else "")

    name = node.get("name", "?")
    ntype = node.get("type", "?")

    # Size — handle both simplified {w, h} and raw absoluteBoundingBox
    size_str = ""
    size = node.get("size")
    if size:
        size_str = f" {size['w']:.0f}x{size['h']:.0f}"
    else:
        bbox = node.get("absoluteBoundingBox")
        if bbox:
            size_str = f" {bbox['width']:.0f}x{bbox['height']:.0f}"

    # Text content — handle both simplified 'text' and raw 'characters'
    text = node.get("text") or node.get("characters") or ""
    text_str = ""
    if text:
        truncated = text[:80].replace("\n", "\\n")
        text_str = f' = "{truncated}"'

    lines.append(f"{prefix}{name} ({ntype}){size_str}{text_str}")

    for child in node.get("children", []):
        child_tree = _generate_tree(child, indent + 1, max_depth)
        if child_tree:
            lines.append(child_tree)

    return "\n".join(lines)


# --- Tool implementations ---


def _tool_figma_fetch(args: dict) -> dict:
    url = args["url"]
    include_styles = args.get("include_styles", False)

    file_key, node_id = _parse_figma_url(url)
    if not file_key:
        raise ValueError(f"Could not parse Figma URL: {url}")

    output = {"fileKey": file_key, "url": url}

    if node_id:
        data = _api_get(f"files/{file_key}/nodes?ids={node_id}")
        nodes = data.get("nodes", {})
        node_data = nodes.get(node_id, {}).get("document")
        if not node_data:
            raise ValueError(f"Node {node_id} not found in file {file_key}")
        output["node"] = _simplify_node(node_data)
    else:
        data = _api_get(f"files/{file_key}?depth=3")
        doc = data.get("document", {})
        output["name"] = data.get("name")
        output["pages"] = []
        for page in doc.get("children", []):
            page_data = {"name": page.get("name"), "frames": []}
            for frame in page.get("children", []):
                page_data["frames"].append(_simplify_node(frame))
            output["pages"].append(page_data)

    if include_styles:
        styles_data = _api_get(f"files/{file_key}/styles")
        styles = {}
        for s in styles_data.get("meta", {}).get("styles", [])[:30]:
            styles[s.get("name", "unnamed")] = {
                "type": s.get("style_type"),
                "description": s.get("description", ""),
            }
        output["styles"] = styles

    # Save cache if cache_dir is provided
    cache_dir = args.get("cache_dir")
    if cache_dir:
        os.makedirs(cache_dir, exist_ok=True)

        # Build filename: {fileKey}_{nodeId}_raw.json or {fileKey}_full_raw.json
        if node_id:
            safe_node_id = node_id.replace(":", "-")
            base_name = f"{file_key}_{safe_node_id}"
        else:
            base_name = f"{file_key}_full"

        json_path = os.path.join(cache_dir, f"{base_name}_raw.json")
        tree_path = os.path.join(cache_dir, f"{base_name}_tree.txt")

        # Save JSON
        with open(json_path, "w", encoding="utf-8") as f:
            json.dump(output, f, indent=2, ensure_ascii=False)

        # Generate and save tree
        root = output.get("node") or output
        tree_text = _generate_tree(root, max_depth=15)
        with open(tree_path, "w", encoding="utf-8") as f:
            f.write(tree_text)

        output["cached"] = {"json": json_path, "tree": tree_path}

    return output


def _tool_figma_get_components(args: dict) -> dict:
    url = args["url"]
    file_key, _ = _parse_figma_url(url)
    if not file_key:
        raise ValueError(f"Could not parse Figma URL: {url}")

    data = _api_get(f"files/{file_key}/components")
    components = []
    for key, comp in data.get("meta", {}).get("components", {}).items():
        components.append(
            {
                "key": key,
                "name": comp.get("name"),
                "description": comp.get("description", ""),
                "nodeId": comp.get("node_id"),
            }
        )
    return {"fileKey": file_key, "components": components, "count": len(components)}


def _tool_figma_get_images(args: dict) -> dict:
    url = args["url"]
    fmt = args.get("format", "png")
    scale = args.get("scale", 1)

    file_key, node_id = _parse_figma_url(url)
    if not file_key:
        raise ValueError(f"Could not parse Figma URL: {url}")

    node_ids = list(args.get("node_ids") or [])
    if node_id and node_id not in node_ids:
        node_ids.insert(0, node_id)
    if not node_ids:
        raise ValueError(
            "No node IDs found. Add node-id parameter to URL or pass node_ids array."
        )

    ids_str = ",".join(node_ids)
    data = _api_get(f"images/{file_key}?ids={ids_str}&format={fmt}&scale={scale}")
    return {
        "fileKey": file_key,
        "format": fmt,
        "scale": scale,
        "images": data.get("images", {}),
        "err": data.get("err"),
    }


def _tool_figma_get_file_info(args: dict) -> dict:
    url = args["url"]
    file_key, _ = _parse_figma_url(url)
    if not file_key:
        raise ValueError(f"Could not parse Figma URL: {url}")

    data = _api_get(f"files/{file_key}?depth=1")
    return {
        "fileKey": file_key,
        "name": data.get("name"),
        "lastModified": data.get("lastModified"),
        "version": data.get("version"),
        "thumbnailUrl": data.get("thumbnailUrl"),
        "editorType": data.get("editorType"),
        "role": data.get("role"),
    }


def _tool_figma_read_local(args: dict) -> dict:
    file_path = args["file_path"]
    if not os.path.exists(file_path):
        raise FileNotFoundError(f"File not found: {file_path}")
    with open(file_path, "r", encoding="utf-8") as f:
        return json.load(f)


def _tool_figma_tree(args: dict) -> dict:
    file_path = args["file_path"]
    max_depth = args.get("max_depth", 15)
    if not os.path.exists(file_path):
        raise FileNotFoundError(f"File not found: {file_path}")
    with open(file_path, "r", encoding="utf-8") as f:
        data = json.load(f)
    # Find the root node
    root = data.get("node") or data
    tree_text = _generate_tree(root, max_depth=max_depth)
    return {"tree": tree_text, "file": file_path}




# --- CLI dispatch ---

_TOOLS = {
    "figma_fetch": _tool_figma_fetch,
    "figma_get_components": _tool_figma_get_components,
    "figma_get_images": _tool_figma_get_images,
    "figma_get_file_info": _tool_figma_get_file_info,
    "figma_read_local": _tool_figma_read_local,
    "figma_tree": _tool_figma_tree,
}


def main():
    # Fix Windows stdout encoding for Cyrillic and Unicode support
    if sys.platform == "win32":
        sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
        sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8", errors="replace")

    args = sys.argv[1:]

    if not args or args[0] == "--list":
        tools_list = [
            {"name": name, "description": meta["description"]}
            for name, meta in TOOL_CATALOG.items()
        ]
        print(json.dumps(tools_list, indent=2, ensure_ascii=False))
        return

    if args[0] == "--describe" and len(args) >= 2:
        tool_name = args[1]
        if tool_name not in TOOL_CATALOG:
            print(
                json.dumps({"error": f"Unknown tool: {tool_name}"}),
                file=sys.stderr,
            )
            sys.exit(1)
        print(
            json.dumps(
                {"name": tool_name, **TOOL_CATALOG[tool_name]},
                indent=2,
                ensure_ascii=False,
            )
        )
        return

    if args[0] == "--call" and len(args) >= 2:
        try:
            payload = json.loads(args[1])
        except json.JSONDecodeError as e:
            print(json.dumps({"error": f"Invalid JSON: {e}"}), file=sys.stderr)
            sys.exit(1)

        tool_name = payload.get("tool")
        tool_args = payload.get("arguments", {})

        if not tool_name:
            print(json.dumps({"error": "Missing 'tool' field"}), file=sys.stderr)
            sys.exit(1)
        if tool_name not in _TOOLS:
            print(
                json.dumps(
                    {
                        "error": f"Unknown tool: {tool_name}",
                        "available": list(_TOOLS.keys()),
                    }
                ),
                file=sys.stderr,
            )
            sys.exit(1)

        try:
            result = _TOOLS[tool_name](tool_args)
            print(json.dumps(result, indent=2, ensure_ascii=False))
        except Exception as e:
            print(json.dumps({"error": str(e)}), file=sys.stderr)
            sys.exit(1)
        return

    print("Usage:")
    print("  python cli.py --list")
    print("  python cli.py --describe <tool>")
    print("  python cli.py --call '{\"tool\": \"...\", \"arguments\": {...}}'")
    sys.exit(1)


if __name__ == "__main__":
    main()
