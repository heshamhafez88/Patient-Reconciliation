from pathlib import Path
from PIL import Image, ImageDraw

OUT_PATH = Path(__file__).resolve().parent / "app_icon.ico"

def make_icon():
    size = 256
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # Rounded navy-teal badge background
    draw.rounded_rectangle([12, 12, size - 12, size - 12], radius=56, fill=(15, 76, 129, 255))
    # Subtle inner teal accent bar
    draw.rounded_rectangle([28, 28, size - 28, size - 28], radius=44, outline=(20, 184, 166, 255), width=8)

    # White medical cross in center-upper area
    cx, cy = size // 2, size // 2
    arm = 64
    thick = 28
    draw.rounded_rectangle([cx - thick, cy - arm, cx + thick, cy + arm], radius=10, fill=(255, 255, 255, 255))
    draw.rounded_rectangle([cx - arm, cy - thick, cx + arm, cy + thick], radius=10, fill=(255, 255, 255, 255))

    # Small teal check dot accent
    draw.ellipse([size - 82, size - 82, size - 26, size - 26], fill=(13, 148, 136, 255), outline=(255, 255, 255, 255), width=6)

    img.save(OUT_PATH, format="ICO", sizes=[(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (16, 16)])
    print(f"Saved icon: {OUT_PATH}")

if __name__ == "__main__":
    make_icon()
