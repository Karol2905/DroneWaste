"""
Inferencia sobre una sola imagen — útil para demo en vivo.

Carga el modelo TFLite, predice el estado de un contenedor, imprime
predicción + confianza + latencia. Ideal para mostrar en presentación.

Uso:
    python model/infer.py --image synthetic_data/desbordado/desbordado_0042.jpg
    python model/infer.py --image cualquier_foto_de_contenedor.jpg
"""
import argparse
import time
from pathlib import Path

import numpy as np
from PIL import Image


CLASS_NAMES = ["VACIO", "BAJO", "MEDIO", "ALTO", "DESBORDADO"]
CLASS_PRIORITIES = ["Omitir", "Baja", "Normal", "Alta", "URGENTE"]


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--tflite", default="model/dronewaste_int8.tflite")
    p.add_argument("--image", required=True, help="Path a la imagen a clasificar")
    args = p.parse_args()

    # Cargar modelo (con XNNPACK deshabilitado — no soporta MobileNetV3 INT8)
    try:
        import tflite_runtime.interpreter as tflite_rt
        interp = tflite_rt.Interpreter(model_path=args.tflite)
    except ImportError:
        import tensorflow as tf
        try:
            interp = tf.lite.Interpreter(
                model_path=args.tflite,
                experimental_op_resolver_type=(
                    tf.lite.experimental.OpResolverType.BUILTIN_WITHOUT_DEFAULT_DELEGATES
                ),
            )
        except (AttributeError, TypeError):
            interp = tf.lite.Interpreter(model_path=args.tflite)

    interp.allocate_tensors()
    inp = interp.get_input_details()[0]
    out = interp.get_output_details()[0]

    # Cargar imagen
    img_path = Path(args.image)
    if not img_path.exists():
        print(f"ERROR: no existe {img_path}")
        return
    img = Image.open(img_path).convert("RGB").resize((224, 224))
    img_array = np.array(img, dtype=np.uint8)[None, ...]

    # Inferir (con warmup para no contar la primera invocación que es más lenta)
    interp.set_tensor(inp["index"], img_array)
    interp.invoke()

    # Medición real
    t0 = time.perf_counter()
    interp.set_tensor(inp["index"], img_array)
    interp.invoke()
    result = interp.get_tensor(out["index"])
    latency_ms = (time.perf_counter() - t0) * 1000

    # Procesar resultado (output viene en uint8, hay que de-cuantizar a probabilidad)
    output_scale, output_zero_point = out["quantization"]
    if output_scale > 0:
        probs = (result[0].astype(np.float32) - output_zero_point) * output_scale
    else:
        probs = result[0].astype(np.float32) / 255.0
    probs = probs / probs.sum() if probs.sum() > 0 else probs

    pred_cls = int(np.argmax(probs))
    confidence = float(probs[pred_cls])

    # Imprimir
    print(f"\n{'='*50}")
    print(f"Imagen:    {img_path.name}")
    print(f"Modelo:    {Path(args.tflite).name} ({Path(args.tflite).stat().st_size/1024/1024:.1f} MB)")
    print(f"{'='*50}")
    print(f"Predicción:    estado={pred_cls} → {CLASS_NAMES[pred_cls]}")
    print(f"Prioridad:     {CLASS_PRIORITIES[pred_cls]}")
    print(f"Confianza:     {confidence*100:.1f}%")
    print(f"Latencia:      {latency_ms:.1f} ms")
    print(f"\nDistribución completa:")
    for i, name in enumerate(CLASS_NAMES):
        bar = "█" * int(probs[i] * 30)
        print(f"  {i} {name:11} {probs[i]*100:5.1f}%  {bar}")
    print()


if __name__ == "__main__":
    main()
