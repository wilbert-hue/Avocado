"""
Convert Excel dataset to value.json, volume.json, and segmentation_analysis.json.

Reads hierarchical Value / Volume sheets (indent-based) from:
  Copy of Dataset-Global Avocado Oil Market.xlsx

Hierarchy:
  indent 0: Geography (Global, North America, U.S., ...)
  indent 1: Segment type (By Product Type, By Region, ...) — may include year totals
  indent 2+: Sub-segments (nested up to 4 levels for B2C distribution)

Parent nodes with children keep year totals at the same level as child keys so the
json-processor can mark them as aggregated and avoid double counting.
"""
from __future__ import annotations

import json
from pathlib import Path

import openpyxl

ROOT = Path(__file__).resolve().parent
EXCEL_FILE = ROOT / "Copy of Dataset-Global Avocado Oil Market.xlsx"
DATA_DIR = ROOT / "public" / "data"
YEARS = list(range(2021, 2034))  # 2021-2033


def find_header_row(ws) -> int:
    for row_idx in range(1, min(ws.max_row, 50) + 1):
        label = ws.cell(row=row_idx, column=1).value
        if label and str(label).strip() == "Row Labels":
            return row_idx
    raise ValueError("Could not find 'Row Labels' header row")


def read_sheet(sheet_name: str, *, as_int: bool) -> list[dict]:
    wb = openpyxl.load_workbook(EXCEL_FILE, data_only=True)
    ws = wb[sheet_name]
    header_row = find_header_row(ws)
    start_row = header_row + 1

    rows: list[dict] = []
    for row_idx in range(start_row, ws.max_row + 1):
        label = ws.cell(row=row_idx, column=1).value
        if label is None:
            continue

        cell = ws.cell(row=row_idx, column=1)
        indent = (
            int(cell.alignment.indent)
            if cell.alignment and cell.alignment.indent
            else 0
        )

        year_data: dict[str, float] = {}
        has_data = False
        for i, year in enumerate(YEARS):
            val = ws.cell(row=row_idx, column=2 + i).value
            if val is not None:
                if as_int:
                    year_data[str(year)] = int(round(float(val)))
                else:
                    year_data[str(year)] = round(float(val), 1)
                has_data = True
            else:
                year_data[str(year)] = 0

        label = label.strip() if isinstance(label, str) else str(label)
        if label == "Row Labels":
            continue

        rows.append(
            {
                "label": label,
                "indent": indent,
                "year_data": year_data if has_data else None,
            }
        )

    wb.close()
    return rows


def row_has_children(rows: list[dict], index: int) -> bool:
    if index >= len(rows) - 1:
        return False
    current_indent = rows[index]["indent"]
    for j in range(index + 1, len(rows)):
        next_indent = rows[j]["indent"]
        if next_indent <= current_indent:
            return False
        if next_indent == current_indent + 1:
            return True
    return False


def build_json_from_rows(rows: list[dict]) -> dict:
    """
    Build nested JSON: geography -> segment type -> nested segments.
    Parents with children store year keys alongside child segment objects.
    """
    result: dict = {}
    parent_chain: list[dict] = []
    depth_stack: list[int] = []
    current_geo: str | None = None

    for i, row in enumerate(rows):
        label = row["label"]
        indent = row["indent"]
        year_data = row["year_data"]

        if indent == 0:
            current_geo = label
            if label not in result:
                result[label] = {}
            parent_chain = [result[label]]
            depth_stack = [0]
            continue

        if current_geo is None:
            continue

        while len(depth_stack) > 1 and depth_stack[-1] >= indent:
            parent_chain.pop()
            depth_stack.pop()

        parent = parent_chain[-1]
        has_children = row_has_children(rows, i)

        if has_children:
            if label not in parent:
                parent[label] = {}
            node = parent[label]
            if year_data:
                for year_key, year_val in year_data.items():
                    node[year_key] = year_val
            parent_chain.append(node)
            depth_stack.append(indent)
        else:
            if year_data:
                parent[label] = year_data
            elif label not in parent:
                parent[label] = {}

    return result


def _is_year_key(key: str) -> bool:
    return str(key).isdigit() or key == "CAGR"


def rollup_all_geographies(data: dict, *, as_int: bool) -> None:
    """Roll up container segments (e.g. B2C) within each geography/segment-type block."""
    for geo_block in data.values():
        if not isinstance(geo_block, dict):
            continue
        for seg_block in geo_block.values():
            if isinstance(seg_block, dict):
                rollup_parent_totals(seg_block, as_int=as_int)


def rollup_parent_totals(node: dict, *, as_int: bool) -> None:
    """
    For container nodes without year data (e.g. B2C), sum direct children's year
    series so charts can show them alongside siblings like B2B.
    """
    if not isinstance(node, dict):
        return

    child_keys = [
        k for k, v in node.items() if isinstance(v, dict) and not _is_year_key(k)
    ]

    for ck in child_keys:
        rollup_parent_totals(node[ck], as_int=as_int)

    has_year_data = any(_is_year_key(k) for k in node)
    if not child_keys or has_year_data:
        return

    for year in YEARS:
        y = str(year)
        total = 0.0
        found = False
        for ck in child_keys:
            child = node[ck]
            if y in child and isinstance(child[y], (int, float)):
                total += float(child[y])
                found = True
        if found:
            node[y] = int(round(total)) if as_int else round(total, 1)


def strip_years_to_structure(node: dict) -> dict:
    """Convert data tree to segmentation shell (empty objects at leaves)."""
    out: dict = {}
    for key, val in node.items():
        if str(key).isdigit() or key == "CAGR":
            continue
        if isinstance(val, dict):
            if val and all(str(k).isdigit() or k == "CAGR" for k in val.keys()):
                out[key] = {}
            else:
                out[key] = strip_years_to_structure(val)
        else:
            out[key] = {}
    return out


def verify_no_double_count(value_json: dict) -> None:
    """Spot-check: parent totals should equal sum of numeric children where applicable."""
    checks = [
        ("Global", "By Product Type"),
        ("Global", "By Region"),
        ("North America", "By Product Type"),
    ]
    for geo, seg_type in checks:
        block = value_json.get(geo, {}).get(seg_type, {})
        if not block:
            continue
        # Segment-type level total lives on indent-1 row — stored only on children in JSON
        for name, node in block.items():
            if not isinstance(node, dict):
                continue
            year_keys = [k for k in node if str(k).isdigit()]
            child_keys = [k for k in node if k not in year_keys and isinstance(node[k], dict)]
            if year_keys and child_keys:
                parent_2021 = node.get("2021", 0)
                child_sum = sum(
                    node[c].get("2021", 0)
                    for c in child_keys
                    if isinstance(node[c], dict)
                )
                if abs(parent_2021 - child_sum) > 0.5:
                    print(
                        f"  WARN {geo} > {seg_type} > {name}: "
                        f"2021 parent={parent_2021:.1f} children_sum={child_sum:.1f}"
                    )


def main() -> None:
    print(f"Reading {EXCEL_FILE.name}...")

    print("  Value sheet...")
    value_rows = read_sheet("Value", as_int=False)
    print(f"    {len(value_rows)} rows")

    print("  Volume sheet...")
    volume_rows = read_sheet("Volume", as_int=True)
    print(f"    {len(volume_rows)} rows")

    geos = [r["label"] for r in value_rows if r["indent"] == 0]
    print(f"  Geographies ({len(geos)}): {geos[:8]}...")

    print("\nBuilding value.json...")
    value_json = build_json_from_rows(value_rows)
    rollup_all_geographies(value_json, as_int=False)

    print("Building volume.json...")
    volume_json = build_json_from_rows(volume_rows)
    rollup_all_geographies(volume_json, as_int=True)

    print("\nBuilding segmentation_analysis.json...")
    segmentation = {geo: strip_years_to_structure(block) for geo, block in value_json.items()}

    DATA_DIR.mkdir(parents=True, exist_ok=True)

    for name, payload in (
        ("value.json", value_json),
        ("volume.json", volume_json),
        ("segmentation_analysis.json", segmentation),
    ):
        path = DATA_DIR / name
        with path.open("w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2)
            f.write("\n")
        print(f"  Wrote {path.name}")

    print("\n=== Verification ===")
    if "Global" in value_json:
        print(f"  Global segment types: {list(value_json['Global'].keys())}")

    g_prod = value_json.get("Global", {}).get("By Product Type", {})
    extra = g_prod.get("Extra virgin Oil", {})
    print(f"  Global > Extra virgin Oil 2021: {extra.get('2021', 'N/A')}")

    g_region = value_json.get("Global", {}).get("By Region", {})
    region_sum = sum(v.get("2021", 0) for v in g_region.values() if isinstance(v, dict))
    g_total = g_prod.get("Extra virgin Oil", {})  # noqa — use segment type row
    # Segment type total is not stored at By Product Type root; check product sum
    prod_sum = sum(
        v.get("2021", 0)
        for v in g_prod.values()
        if isinstance(v, dict) and all(str(k).isdigit() or not str(k).isdigit() for k in v)
        and not any(isinstance(v.get(k), dict) for k in v if not str(k).isdigit())
    )
    prod_sum = sum(
        leaf.get("2021", 0)
        for leaf in g_prod.values()
        if isinstance(leaf, dict) and "2021" in leaf and not any(
            isinstance(leaf[k], dict) for k in leaf if not str(k).isdigit()
        )
    )
    print(f"  Global By Product Type leaf sum 2021: {prod_sum:.1f}")
    print(f"  Global By Region sum 2021: {region_sum:.1f}")

    dc = value_json.get("Global", {}).get("By Distribution Channel", {})
    b2b = dc.get("B2B", {})
    b2c = dc.get("B2C", {})
    print(f"  Global B2B 2026: {b2b.get('2026', 'N/A')}")
    print(f"  Global B2C 2026 (rolled up): {b2c.get('2026', 'N/A')}")
    b2c_children = [k for k in b2c if not str(k).isdigit()] if isinstance(b2c, dict) else []
    print(f"  Global B2C children: {b2c_children}")

    verify_no_double_count(value_json)
    print("\nConversion complete!")


if __name__ == "__main__":
    main()
