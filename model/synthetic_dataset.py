"""
Genera un dataset sintético de "contenedores" usando parches procedurales
de color/textura que mapean a los 5 niveles de llenado.

Esto NO sustituye a un dataset real (TACO re-etiquetado). Sirve únicamente
para que la pipeline de entrenamiento + cuantización + inferencia corra
end-to-end durante la demo.

Genera ~500 imágenes por clase = 2.500 totales. Tiempo: ~1 min.

Uso:
    python model/synthetic_dataset.py --out ./synthetic_data
"""
import argparse
import random
from pathlib import Path

import numpy as np
from PIL import Image


def make_image(state: int, size: int = 224) -> Image.Image:
    """Genera una imagen sintética: rectángulo gris (contenedor) lleno hasta state/4."""
    img = np.full((size, size, 3), 230, dtype=np.uint8)  # fondo claro

    # Marco del contenedor
    cx, cy = size // 2, size // 2
    w, h = int(size * 0.55), int(size * 0.65)
    x0, y0 = cx - w // 2, cy - h // 2
    x1, y1 = cx + w // 2, cy + h // 2

    # Borde
    img[y0:y0+3, x0:x1] = 60
    img[y1-3:y1, x0:x1] = 60
    img[y0:y1, x0:x0+3] = 60
    img[y0:y1, x1-3:x1] = 60

    # "Basura" desde abajo, llena hasta state/4 de la altura
    fill_frac = state / 4.0
    fill_h = int((y1 - y0 - 6) * fill_frac)
    if fill_h > 0:
        # Color de basura: marrones/verdes random
        for _ in range(8):
            yy0 = y1 - 3 - fill_h + random.randint(0, max(1, fill_h // 3))
            yy1 = min(y1 - 3, yy0 + random.randint(8, 30))
            xx0 = x0 + 3 + random.randint(0, w - 30)
            xx1 = min(x1 - 3, xx0 + random.randint(15, 50))
            color = np.array([
                random.randint(80, 160),
                random.randint(70, 140),
                random.randint(50, 100),
            ], dtype=np.uint8)
            img[yy0:yy1, xx0:xx1] = color

    # Si está desbordado (state=4), añadir basura por encima del borde
    if state == 4:
        for _ in range(10):
            yy0 = max(0, y0 - random.randint(5, 30))
            yy1 = y0 + random.randint(0, 15)
            xx0 = x0 - random.randint(-5, 25)
            xx1 = x0 + random.randint(20, w - 5)
            color = np.array([
                random.randint(80, 160),
                random.randint(70, 140),
                random.randint(50, 100),
            ], dtype=np.uint8)
            img[max(0,yy0):min(size, yy1), max(0,xx0):min(size, xx1)] = color

    # Ruido gaussiano
    noise = np.random.normal(0, 8, img.shape).astype(np.int16)
    img = np.clip(img.astype(np.int16) + noise, 0, 255).astype(np.uint8)

    return Image.fromarray(img)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--out", default="synthetic_data")
    p.add_argument("--per-class", type=int, default=500)
    p.add_argument("--seed", type=int, default=42)
    args = p.parse_args()

    random.seed(args.seed)
    np.random.seed(args.seed)

    classes = ["vacio", "bajo", "medio", "alto", "desbordado"]
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    for state, name in enumerate(classes):
        cls_dir = out / name
        cls_dir.mkdir(exist_ok=True)
        for i in range(args.per_class):
            img = make_image(state)
            img.save(cls_dir / f"{name}_{i:04d}.jpg", quality=85)
        print(f"  {name}: {args.per_class} imágenes generadas")

    print(f"OK: dataset sintético en {out}")


if __name__ == "__main__":
    main()
