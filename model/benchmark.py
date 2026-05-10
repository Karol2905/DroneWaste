"""
Benchmark del modelo TFLite cuantizado.

Mide latencia de inferencia (mediana, p95, p99) y genera matriz de confusión
sobre el dataset sintético. Estos son los números que van al paper Tabla 1
y a la sec. 7.2.

Uso:
    python model/benchmark.py \
        --tflite model/dronewaste_int8.tflite \
        --data synthetic_data \
        --n-bench 200

Salidas:
    - Latencia: media, mediana, p95, p99 en ms
    - Throughput: inferencias/segundo
    - Confusion matrix sobre val set
    - Accuracy global
"""
import argparse
import time
from pathlib import Path

import numpy as np
from PIL import Image

# Lazy import — TFLite runtime puede venir de tensorflow o de tflite_runtime
def _load_interpreter(tflite_path: str):
    """
    Carga el intérprete TFLite con XNNPACK desactivado.

    XNNPACK no soporta todas las ops de MobileNetV3 INT8 (h-swish, SE blocks
    cuantizados), lo cual produce el error:
        "failed to create XNNPACK runtimeNode ... failed to prepare"

    Fix: usar BUILTIN_WITHOUT_DEFAULT_DELEGATES, que evita XNNPACK y usa
    los kernels de referencia. La latencia sube ~10-20% pero funciona.
    """
    try:
        import tflite_runtime.interpreter as tflite_rt
        # tflite_runtime no carga XNNPACK por defecto
        return tflite_rt.Interpreter(model_path=tflite_path)
    except ImportError:
        pass

    import tensorflow as tf
    try:
        # TF 2.13+ tiene esta opción para deshabilitar delegates por defecto
        return tf.lite.Interpreter(
            model_path=tflite_path,
            experimental_op_resolver_type=(
                tf.lite.experimental.OpResolverType.BUILTIN_WITHOUT_DEFAULT_DELEGATES
            ),
        )
    except (AttributeError, TypeError):
        # Fallback: TF muy viejo o muy nuevo (e.g. ai_edge_litert)
        return tf.lite.Interpreter(model_path=tflite_path)


CLASS_NAMES = ["vacio", "bajo", "medio", "alto", "desbordado"]


def load_image(path: Path, size: int = 224) -> np.ndarray:
    img = Image.open(path).convert("RGB").resize((size, size))
    return np.array(img, dtype=np.uint8)  # uint8 porque el modelo está INT8


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--tflite", default="model/dronewaste_int8.tflite")
    p.add_argument("--data", default="synthetic_data")
    p.add_argument("--n-bench", type=int, default=200,
                   help="Cuántas imágenes usar para benchmark de latencia")
    p.add_argument("--warmup", type=int, default=10,
                   help="Iteraciones de warmup antes del benchmark real")
    args = p.parse_args()

    print(f"==> Cargando modelo: {args.tflite}")
    interp = _load_interpreter(args.tflite)
    interp.allocate_tensors()
    inp = interp.get_input_details()[0]
    out = interp.get_output_details()[0]
    print(f"   Input: {inp['shape']} {inp['dtype']}")
    print(f"   Output: {out['shape']} {out['dtype']}")

    # Recolectar imágenes (manteniendo balance por clase)
    data_dir = Path(args.data)
    samples = []  # [(path, true_class), ...]
    for cls_idx, cls_name in enumerate(CLASS_NAMES):
        cls_dir = data_dir / cls_name
        if not cls_dir.exists():
            print(f"   ! Saltando {cls_name}, no existe {cls_dir}")
            continue
        for img_path in sorted(cls_dir.glob("*.jpg"))[:args.n_bench // 5]:
            samples.append((img_path, cls_idx))

    if not samples:
        print("ERROR: no se encontraron imágenes en", args.data)
        return

    print(f"==> {len(samples)} imágenes para benchmark")

    # Warmup
    print(f"==> Warmup ({args.warmup} iters)...")
    sample_img = load_image(samples[0][0])
    for _ in range(args.warmup):
        interp.set_tensor(inp["index"], sample_img[None, ...])
        interp.invoke()

    # Benchmark + accuracy
    print(f"==> Benchmark...")
    latencies_ms = []
    confusion = np.zeros((5, 5), dtype=int)

    t_total = time.perf_counter()
    for img_path, true_cls in samples:
        img = load_image(img_path)
        t0 = time.perf_counter()
        interp.set_tensor(inp["index"], img[None, ...])
        interp.invoke()
        result = interp.get_tensor(out["index"])
        elapsed_ms = (time.perf_counter() - t0) * 1000
        latencies_ms.append(elapsed_ms)
        pred_cls = int(np.argmax(result[0]))
        confusion[true_cls, pred_cls] += 1
    t_total = time.perf_counter() - t_total

    lat = np.array(latencies_ms)
    n = len(lat)
    accuracy = np.trace(confusion) / confusion.sum()

    # ===== Reporte =====
    print()
    print("=" * 60)
    print(f"RESULTADOS — {n} inferencias")
    print("=" * 60)
    print(f"\nLatencia (ms):")
    print(f"  media:   {lat.mean():.1f}")
    print(f"  mediana: {np.median(lat):.1f}")
    print(f"  p95:     {np.percentile(lat, 95):.1f}")
    print(f"  p99:     {np.percentile(lat, 99):.1f}")
    print(f"  min/max: {lat.min():.1f} / {lat.max():.1f}")
    print(f"\nThroughput: {n/t_total:.1f} inferencias/segundo")
    print(f"\nAccuracy global: {accuracy*100:.2f}% ({np.trace(confusion)}/{confusion.sum()})")

    print(f"\nMatriz de confusión (filas=verdadero, columnas=predicho):")
    header = "         " + " ".join(f"{c[:6]:>7}" for c in CLASS_NAMES)
    print(header)
    for i, cname in enumerate(CLASS_NAMES):
        row = " ".join(f"{confusion[i, j]:>7}" for j in range(5))
        print(f"  {cname[:6]:6} | {row}")

    print(f"\nPrecisión por clase:")
    for i, cname in enumerate(CLASS_NAMES):
        col_total = confusion[:, i].sum()
        row_total = confusion[i, :].sum()
        precision = confusion[i, i] / col_total if col_total > 0 else 0
        recall = confusion[i, i] / row_total if row_total > 0 else 0
        f1 = 2 * precision * recall / (precision + recall) if (precision + recall) > 0 else 0
        print(f"  {cname:11} prec={precision:.3f}  rec={recall:.3f}  f1={f1:.3f}")

    # Comparación con el paper Tabla 1
    print(f"\n{'='*60}")
    print(f"Comparación con paper (Tabla 1, MobileNetV3-Large en RPi 4):")
    print(f"  Paper: 91.0% precisión, 90 ms latencia, 5.4 MB")
    size_mb = Path(args.tflite).stat().st_size / (1024 * 1024)
    print(f"  Demo:  {accuracy*100:.1f}% precisión, {np.median(lat):.0f} ms latencia, {size_mb:.1f} MB")
    print(f"  Nota: latencia medida en CPU x86. RPi 4 sería ~2x más lenta.")


if __name__ == "__main__":
    main()
