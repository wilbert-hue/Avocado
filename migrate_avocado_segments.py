"""
One-time migration: replace perfusion/organ-transplant segment labels with avocado-oil
taxonomy from product specs. Rewrites public/data/value.json, volume.json,
and public/data/segmentation_analysis.json.

Distribution channel is a flat list of sub-segments (no B2B/B2C UI split).
"""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "public" / "data"

PRODUCT_LABELS = [
    "Extra virgin Oil",
    "Virgin Oil",
    "Pure or Refined Oil",
    "Blends",
    "Others (Oil Spray, etc.)",
]
PRODUCT_WEIGHTS = [0.28, 0.22, 0.24, 0.14, 0.12]

PACKAGING_LABELS = ["Bottles", "Pouches", "Tins", "Others (Jars, etc.)"]
PACKAGING_WEIGHTS = [0.35, 0.25, 0.22, 0.18]

# Flat channel list (image 3) — no nested B2B/B2C tabs
CHANNEL_LABELS = [
    "B2B",
    "Supermarkets or Hypermarkets",
    "Convenience Stores",
    "Others (Specialty Stores, etc.)",
    "E commerce Platforms",
    "Company Owned Websites",
]
CHANNEL_WEIGHTS = [0.35, 0.18, 0.12, 0.08, 0.15, 0.12]

ORGAN_RENAME = {
    "Liver": "Hass",
    "Heart": "Fuerte",
    "Lung": "Pinkerton",
    "Kidney": "Bacon",
    "Others (Pancreas, Small bowel / Intestine, Composite Tissues / Limb Perfusion (emerging use cases))": "Others (Varieties)",
}

APPLICATION_RENAME = {
    "Organ Preservation": "Cooking & Culinary",
    "Viability Assessment": "Food Processing & Ingredients",
    "Physiologic Transport": "Topical & Skincare Applications",
    "Reconditioning Marginal Organs": "Pharmaceuticals & Nutraceuticals",
    "Others (Research Use / Protocol development)": "Others (Industrial, Animal Feed, etc.)",
}

END_USER_RENAME = {
    "Hospitals & Clinics": "Cosmetics & Personal Care",
    "Specialty Clinic/Centers": "Food & Beverages",
    "Transplant Centers": "Pharmaceuticals",
    "Others (Research Institutes/Centers, Organ Procurement Organizations, etc.)": "Others (Nutraceuticals, etc.)",
}


def is_year_dict(d: dict) -> bool:
    if not d or not isinstance(d, dict):
        return False
    return all(isinstance(k, str) and k.isdigit() for k in d.keys())


def sum_by_type_years(by_type: dict) -> dict[str, float]:
    """Sum numeric year series across leaves under old 'By Type'."""
    total: dict[str, float] = {}
    for _k, v in by_type.items():
        if isinstance(v, dict) and is_year_dict(v):
            for y, val in v.items():
                total[y] = total.get(y, 0.0) + float(val)
    return total


def distribute_years(
    totals: dict[str, float],
    labels: list[str],
    weights: list[float],
    *,
    as_int: bool,
) -> dict[str, dict[str, float]]:
    assert len(labels) == len(weights) and abs(sum(weights) - 1.0) < 1e-6
    out: dict[str, dict[str, float]] = {lb: {} for lb in labels}
    for year, t in totals.items():
        raw = [t * w for w in weights]
        if as_int:
            ints = [int(round(x)) for x in raw]
            diff = int(round(t)) - sum(ints)
            if diff != 0:
                mx = max(range(len(ints)), key=lambda i: ints[i])
                ints[mx] += diff
            for lb, vi in zip(labels, ints):
                out[lb][year] = float(vi)
        else:
            vals = [round(x, 1) for x in raw]
            diff = round(t, 1) - round(sum(vals), 1)
            if abs(diff) >= 0.05:
                vals[-1] = round(vals[-1] + diff, 1)
            for lb, vf in zip(labels, vals):
                out[lb][year] = vf
    return out


def rename_keys_inplace(d: dict, mapping: dict[str, str]) -> None:
    for old, new in mapping.items():
        if old in d:
            d[new] = d.pop(old)


def transform_geography_node(node: dict, *, as_int: bool) -> None:
    if not isinstance(node, dict):
        return

    # By Type -> By Product Type + packaging + channel; remove By Type
    if "By Type" in node:
        by_type = node.pop("By Type")
        totals = sum_by_type_years(by_type)
        node["By Product Type"] = distribute_years(
            totals, PRODUCT_LABELS, PRODUCT_WEIGHTS, as_int=as_int
        )
        node["By Packaging"] = distribute_years(
            totals, PACKAGING_LABELS, PACKAGING_WEIGHTS, as_int=as_int
        )
        node["By Distribution Channel"] = distribute_years(
            totals, CHANNEL_LABELS, CHANNEL_WEIGHTS, as_int=as_int
        )

    if "By Organ Type" in node and isinstance(node["By Organ Type"], dict):
        rename_keys_inplace(node["By Organ Type"], ORGAN_RENAME)

    if "Application / Use Case" in node and isinstance(
        node["Application / Use Case"], dict
    ):
        rename_keys_inplace(node["Application / Use Case"], APPLICATION_RENAME)

    if "By End User" in node and isinstance(node["By End User"], dict):
        rename_keys_inplace(node["By End User"], END_USER_RENAME)

    # Re-order top-level segment keys for stable UX (By Country last)
    preferred = [
        "By Product Type",
        "By Organ Type",
        "Application / Use Case",
        "By End User",
        "By Packaging",
        "By Distribution Channel",
        "By Country",
    ]
    rest = [k for k in node.keys() if k not in preferred]
    ordered = {k: node[k] for k in preferred if k in node}
    for k in rest:
        ordered[k] = node[k]
    node.clear()
    node.update(ordered)


def walk_and_transform(data: dict, *, as_int: bool) -> None:
    """Each top-level key is a geography; transform segment blocks under it."""
    for _geo, block in data.items():
        if isinstance(block, dict):
            transform_geography_node(block, as_int=as_int)


def build_segmentation_shell() -> dict:
    """Minimal structure matching value.json segment keys (leaves empty)."""
    return {
        "Global": {
            "By Product Type": {k: {} for k in PRODUCT_LABELS},
            "By Organ Type": {v: {} for v in ORGAN_RENAME.values()},
            "Application / Use Case": {v: {} for v in APPLICATION_RENAME.values()},
            "By End User": {v: {} for v in END_USER_RENAME.values()},
            "By Packaging": {k: {} for k in PACKAGING_LABELS},
            "By Distribution Channel": {k: {} for k in CHANNEL_LABELS},
            "By Region": {
                "North America": {"U.S.": {}, "Canada": {}},
                "Europe": {
                    "U.K.": {},
                    "Germany": {},
                    "Italy": {},
                    "France": {},
                    "Spain": {},
                    "Russia": {},
                    "Rest of Europe": {},
                },
                "Asia Pacific": {
                    "China": {},
                    "India": {},
                    "Japan": {},
                    "South Korea": {},
                    "ASEAN": {},
                    "Australia": {},
                    "Rest of Asia Pacific": {},
                },
                "Latin America": {
                    "Brazil": {},
                    "Argentina": {},
                    "Mexico": {},
                    "Rest of Latin America": {},
                },
                "Middle East & Africa": {
                    "GCC": {},
                    "South Africa": {},
                    "Rest of Middle East & Africa": {},
                },
            },
        }
    }


def main() -> None:
    for name, as_int in (("value.json", False), ("volume.json", True)):
        path = DATA / name
        with path.open(encoding="utf-8") as f:
            payload = json.load(f)
        walk_and_transform(payload, as_int=as_int)
        with path.open("w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2)
            f.write("\n")
        print(f"Updated {path.name}")

    seg_path = DATA / "segmentation_analysis.json"
    shell = build_segmentation_shell()
    with seg_path.open("w", encoding="utf-8") as f:
        json.dump(shell, f, indent=2)
        f.write("\n")
    print(f"Updated {seg_path.name}")


if __name__ == "__main__":
    main()
