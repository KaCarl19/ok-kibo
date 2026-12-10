import sys, torch
from transformers import AutoModelForDepthEstimation
out = sys.argv[1]
m = AutoModelForDepthEstimation.from_pretrained("depth-anything/Depth-Anything-V2-Metric-Outdoor-Small-hf").eval()
print("max_depth", getattr(m.config, "max_depth", None))
class Wrap(torch.nn.Module):
    def __init__(s, m): super().__init__(); s.m = m
    def forward(s, x): return s.m(pixel_values=x).predicted_depth
x = torch.randn(1, 3, 294, 518)
torch.onnx.export(Wrap(m), x, out, input_names=["pixel_values"], output_names=["predicted_depth"], opset_version=17, dynamo=False)
print("ok")
