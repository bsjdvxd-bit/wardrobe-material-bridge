"""Compare aligned Blender and Unity renders from one or more camera views."""
import argparse
import json
from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter


def rgb(path):
    return np.asarray(Image.open(path).convert("RGB"), dtype=np.int16)


def compare(folder, view, candidates):
    reference_file = folder / f"blender-{view}.png"
    with Image.open(reference_file) as image:
        if "A" not in image.getbands():
            raise ValueError(f"{reference_file} requires a transparent background")
        source_mask = np.asarray(image.getchannel("A")) > 200
    target_mask = np.asarray(Image.open(folder / f"mask-{view}.png").convert("L")) > 200
    if source_mask.shape != target_mask.shape:
        raise ValueError(f"{view}: camera output dimensions differ")
    intersection = source_mask & target_mask
    union = source_mask | target_mask
    overlap = intersection.sum() / max(1, union.sum())
    if overlap < .95:
        raise ValueError(f"{view}: silhouette overlap {overlap:.1%}; check framing and pose")
    interior = np.asarray(Image.fromarray((intersection * 255).astype("uint8")).filter(ImageFilter.MinFilter(7))) > 0
    if not interior.any():
        raise ValueError(f"{view}: no interior garment pixels to compare")
    reference = rgb(reference_file)
    errors = {}
    for name in candidates:
        image = rgb(folder / f"{name}-{view}.png")
        if image.shape != reference.shape:
            raise ValueError(f"{view}/{name}: candidate size differs from reference")
        errors[name] = round(float(np.abs(image[interior] - reference[interior]).mean()), 4)
    return {"silhouette_iou": round(float(overlap), 4), "garment_pixels": int(interior.sum()), "rgb_mae": errors}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--views", nargs="+", required=True)
    parser.add_argument("--candidates", nargs="+", required=True)
    args = parser.parse_args()
    result = {v: compare(args.folder, v, args.candidates) for v in args.views}
    average = {s: round(float(np.mean([row["rgb_mae"][s] for row in result.values()])), 4) for s in args.candidates}
    print(json.dumps({"views": result, "mean_across_views": average, "closest": min(average, key=average.get)}, indent=2))


if __name__ == "__main__":
    main()
