import os
import cv2
import supervision as sv
from inference_sdk import InferenceHTTPClient

client = InferenceHTTPClient(
    api_url="https://serverless.roboflow.com",
    api_key=os.environ["ROBOFLOW_API_KEY"],
)

MODEL_ID = "your-project/1"   # replace with yours
image_path = "test_images/leaf.jpg"

result = client.infer(image_path, model_id=MODEL_ID)
print(result)  # raw JSON: predictions with x, y, width, height, class, confidence

# Draw boxes
image = cv2.imread(image_path)
detections = sv.Detections.from_inference(result)
labels = [f"{c} {p:.2f}" for c, p in zip(detections.data["class_name"], detections.confidence)]

image = sv.BoxAnnotator().annotate(image, detections)
image = sv.LabelAnnotator().annotate(image, detections, labels=labels)

cv2.imwrite("output.jpg", image)