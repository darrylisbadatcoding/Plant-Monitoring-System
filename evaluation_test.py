import os
import cv2
import numpy as np
import supervision as sv
from inference_sdk import InferenceHTTPClient, InferenceConfiguration

DATASET = "dataset"

client = InferenceHTTPClient(
    api_url="https://serverless.roboflow.com",
    api_key=os.environ["ROBOFLOW_API_KEY"],
).configure(InferenceConfiguration(
    api_key_transport="header"  # header-based auth (inference v1.5.0+)
))


def predict(path):
    out = client.run_workflow(
        workspace_name="darryl-chan-s-workspace",
        workflow_id="lettuce-detection-wytqj",
        images={"image": path},  # file path string, not a numpy array
        use_cache=True,
    )[0]
    # find the output holding the detections; its key depends on the workflow
    for value in out.values():
        if isinstance(value, dict) and "predictions" in value:
            return value
    raise KeyError(f"No predictions output found. Keys: {list(out.keys())}")


# Ground truth from the downloaded test split
ds = sv.DetectionDataset.from_yolo(
    images_directory_path=f"{DATASET}/test/images",
    annotations_directory_path=f"{DATASET}/test/labels",
    data_yaml_path=f"{DATASET}/data.yaml",
)
classes = ds.classes

targets, preds = [], []
for path, gt in ds.annotations.items():
    det = sv.Detections.from_inference(predict(path))

    # map predicted class names to the dataset's class indices
    names = det.data.get("class_name", [])
    det.class_id = np.array([classes.index(n) for n in names], dtype=int)

    targets.append(gt)
    preds.append(det)

# Confusion matrix
cm = sv.ConfusionMatrix.from_detections(
    predictions=preds, targets=targets, classes=classes,
    conf_threshold=0.25, iou_threshold=0.5,
)
print(cm.matrix)
cm.plot(save_path="confusion_matrix.png")

# mAP
m = sv.MeanAveragePrecision.from_detections(predictions=preds, targets=targets)
print("mAP50:", m.map50, " mAP50-95:", m.map50_95)

# Precision / recall / F1 from the matrix (last row/col = background/missed)
tp = np.diag(cm.matrix)[:-1]
fp = cm.matrix[:-1, :].sum(axis=1)[:-1] if False else cm.matrix[:, :-1].sum(axis=0)[:-1] - tp
fn = cm.matrix[:-1, :].sum(axis=1) - tp
for i, c in enumerate(classes):
    p = tp[i] / max(tp[i] + fp[i], 1)
    r = tp[i] / max(tp[i] + fn[i], 1)
    f1 = 2 * p * r / max(p + r, 1e-9)
    print(f"{c}: precision={p:.3f} recall={r:.3f} f1={f1:.3f}")