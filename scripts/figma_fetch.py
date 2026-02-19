#!/usr/bin/env python3
"""Fetch Figma design data from URL and output structured context for code generation."""

import json
import os
import re
import sys
import urllib.request
import urllib.error

FIGMA_API_KEY = os.environ.get("FIGMA_API_KEY", "")
FIGMA_API_BASE = "https://api.figma.com/v1"


def parse_figma_url(url: str) -> tuple[str, str | None]:
    """Extract file_key and node_id from Figma URL."""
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


def api_get(endpoint: str) -> dict:
    """Make authenticated GET request to Figma API."""
    url = f"{FIGMA_API_BASE}/{endpoint}"
    req = urllib.request.Request(url, headers={"X-Figma-Token": FIGMA_API_KEY})
    try:
        with urllib.request.urlopen(req) as resp:
            return json.loads(resp.read().decode())
    except urllib.error.HTTPError as e:
        body = e.read().decode() if e.fp else ""
        print(f"Error {e.code}: {body}", file=sys.stderr)
        sys.exit(1)


def simplify_node(node: dict, depth: int = 0) -> dict:
    """Simplify a Figma node to essential layout/style properties."""
    result = {
        "name": node.get("name"),
        "type": node.get("type"),
    }

    bbox = node.get("absoluteBoundingBox")
    if bbox:
        result["size"] = {"w": bbox.get("width"), "h": bbox.get("height")}

    layout = {}
    if node.get("layoutMode"):
        layout["mode"] = node["layoutMode"]
    if node.get("primaryAxisAlignItems"):
        layout["mainAlign"] = node["primaryAxisAlignItems"]
    if node.get("counterAxisAlignItems"):
        layout["crossAlign"] = node["counterAxisAlignItems"]
    if node.get("itemSpacing") is not None:
        layout["gap"] = node["itemSpacing"]
    for pad_key in ("paddingTop", "paddingRight", "paddingBottom", "paddingLeft"):
        if node.get(pad_key) is not None:
            layout[pad_key] = node[pad_key]
    if layout:
        result["layout"] = layout

    fills = node.get("fills", [])
    if fills:
        simplified_fills = []
        for f in fills:
            if not f.get("visible", True):
                continue
            fill_data = {"type": f.get("type")}
            if f.get("color"):
                c = f["color"]
                r, g, b = int(c["r"] * 255), int(c["g"] * 255), int(c["b"] * 255)
                a = round(c.get("a", 1), 2)
                fill_data["color"] = f"rgba({r},{g},{b},{a})"
            simplified_fills.append(fill_data)
        if simplified_fills:
            result["fills"] = simplified_fills

    strokes = node.get("strokes", [])
    if strokes:
        visible = [s for s in strokes if s.get("visible", True)]
        if visible:
            result["strokeWeight"] = node.get("strokeWeight")

    if node.get("cornerRadius") is not None:
        result["borderRadius"] = node["cornerRadius"]

    effects = node.get("effects", [])
    if effects:
        visible_fx = [e for e in effects if e.get("visible", True)]
        if visible_fx:
            result["effects"] = [
                {"type": e.get("type"), "radius": e.get("radius")}
                for e in visible_fx
            ]

    style = node.get("style", {})
    if style:
        text_style = {}
        if style.get("fontFamily"):
            text_style["font"] = style["fontFamily"]
        if style.get("fontSize"):
            text_style["size"] = style["fontSize"]
        if style.get("fontWeight"):
            text_style["weight"] = style["fontWeight"]
        if style.get("lineHeightPx"):
            text_style["lineHeight"] = style["lineHeightPx"]
        if style.get("letterSpacing"):
            text_style["letterSpacing"] = style["letterSpacing"]
        if style.get("textAlignHorizontal"):
            text_style["align"] = style["textAlignHorizontal"]
        if text_style:
            result["textStyle"] = text_style

    if node.get("characters"):
        result["text"] = node["characters"][:200]

    if node.get("opacity") is not None and node["opacity"] != 1:
        result["opacity"] = node["opacity"]

    children = node.get("children", [])
    if children and depth < 10:
        result["children"] = [simplify_node(c, depth + 1) for c in children]

    return result


def get_file_styles(file_key: str) -> dict:
    """Get file-level styles (colors, text styles)."""
    data = api_get(f"files/{file_key}/styles")
    styles = {}
    meta = data.get("meta", {}).get("styles", [])
    for s in meta[:30]:
        styles[s.get("name", "unnamed")] = {
            "type": s.get("style_type"),
            "description": s.get("description", ""),
        }
    return styles


def main():
    if len(sys.argv) < 2:
        print("Usage: figma_fetch.py <figma-url> [--styles]", file=sys.stderr)
        sys.exit(1)

    url = sys.argv[1]
    include_styles = "--styles" in sys.argv

    file_key, node_id = parse_figma_url(url)
    if not file_key:
        print(f"Could not parse Figma URL: {url}", file=sys.stderr)
        sys.exit(1)

    output = {"fileKey": file_key, "url": url}

    if node_id:
        data = api_get(f"files/{file_key}/nodes?ids={node_id}")
        nodes = data.get("nodes", {})
        node_data = nodes.get(node_id, {}).get("document")
        if node_data:
            output["node"] = simplify_node(node_data)
        else:
            print(f"Node {node_id} not found", file=sys.stderr)
            sys.exit(1)
    else:
        data = api_get(f"files/{file_key}?depth=3")
        doc = data.get("document", {})
        output["name"] = data.get("name")
        output["pages"] = []
        for page in doc.get("children", []):
            page_data = {"name": page.get("name"), "frames": []}
            for frame in page.get("children", []):
                page_data["frames"].append(simplify_node(frame))
            output["pages"].append(page_data)

    if include_styles:
        output["styles"] = get_file_styles(file_key)

    print(json.dumps(output, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
