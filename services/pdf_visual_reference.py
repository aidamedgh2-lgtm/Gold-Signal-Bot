"""Compose original PDF example images with live candidate charts for vision review."""
import io
from pathlib import Path

from PIL import Image, ImageDraw

REFERENCE_IMAGE = (
    Path(__file__).resolve().parents[1]
    / "golden_cases" / "reference_images" / "pdf_visual_reference_grid.png"
)


def compose_pdf_reference(candidate_image_bytes: bytes, max_width: int = 900) -> bytes:
    """Return one PNG containing the source-PDF examples and the candidate chart.

    The top panel is the PDF visual reference sheet (source pages 34, 69, 73,
    and 137); the lower panel is the current chart. No synthetic price data is
    added and the original candidate chart is retained as a separate panel.
    """
    if not isinstance(candidate_image_bytes, (bytes, bytearray)) or not candidate_image_bytes:
        raise ValueError("candidate chart image bytes are required")
    if not REFERENCE_IMAGE.is_file():
        raise RuntimeError(f"PDF visual reference image is missing: {REFERENCE_IMAGE}")

    with Image.open(REFERENCE_IMAGE) as ref:
        reference = ref.convert("RGB")
    with Image.open(io.BytesIO(candidate_image_bytes)) as candidate:
        chart = candidate.convert("RGB")

    width = min(max_width, max(reference.width, chart.width))
    def fit(image):
        scale = min(width / image.width, 1.0)
        if scale < 1.0:
            image = image.resize(
                (max(1, round(image.width * scale)), max(1, round(image.height * scale))),
                Image.Resampling.LANCZOS,
            )
        return image

    reference = fit(reference)
    chart = fit(chart)
    label_h, gap, margin = 30, 14, 12
    canvas_w = max(reference.width, chart.width) + margin * 2
    canvas_h = label_h * 2 + reference.height + chart.height + gap + margin * 2
    canvas = Image.new("RGB", (canvas_w, canvas_h), "white")
    draw = ImageDraw.Draw(canvas)
    y = margin
    draw.text((margin, y + 7), "PDF SOURCE EXAMPLES — visual calibration only", fill="black")
    y += label_h
    canvas.paste(reference, (margin, y))
    y += reference.height + gap
    draw.text((margin, y + 7), "CURRENT CANDIDATE CHART — judge independently", fill="black")
    y += label_h
    canvas.paste(chart, (margin, y))

    output = io.BytesIO()
    canvas.save(output, format="PNG", optimize=True)
    return output.getvalue()
