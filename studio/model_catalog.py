"""Public metadata for the factory detectors used by the ML workers."""

COCO = (
    "person|bicycle|car|motorcycle|airplane|bus|train|truck|boat|traffic light|fire hydrant|stop sign|parking meter|"
    "bench|bird|cat|dog|horse|sheep|cow|elephant|bear|zebra|giraffe|backpack|umbrella|handbag|tie|suitcase|"
    "frisbee|skis|snowboard|sports ball|kite|baseball bat|baseball glove|skateboard|surfboard|tennis racket|"
    "bottle|wine glass|cup|fork|knife|spoon|bowl|banana|apple|sandwich|orange|broccoli|carrot|hot dog|pizza|"
    "donut|cake|chair|couch|potted plant|bed|dining table|toilet|tv|laptop|mouse|remote|keyboard|cell phone|"
    "microwave|oven|toaster|sink|refrigerator|book|clock|vase|scissors|teddy bear|hair drier|toothbrush"
).split("|")
MEGAFISH_ID = "fathomnet-megafish-yolov5s-640"
BUILTIN_MODELS = [
    {
        "id": f"yolo26{size}",
        "name": f"YOLO26 {name}",
        "classes": COCO,
        "parent_model_id": None,
        "origin": "builtin",
        "group": "base",
        "format": "pt",
        "dataset_ids": [],
        "metrics": {},
    }
    for size, name in (("n", "Nano"), ("s", "Small"))
] + [
    {
        "id": MEGAFISH_ID,
        "name": "FathomNet MegaFishDetector (YOLOv5s)",
        "classes": ["fish"],
        "parent_model_id": None,
        "origin": "builtin",
        "group": "detection",
        "format": "onnx",
        "dataset_ids": [],
        "metrics": {},
    },
]
BUILTIN_IDS = frozenset(model["id"] for model in BUILTIN_MODELS)


def default_analysis_scope(model_id: str) -> str:
    return "all" if model_id in BUILTIN_IDS else "dataset"
