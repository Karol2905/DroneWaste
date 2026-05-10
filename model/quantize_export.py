"""
Exporta el modelo Keras a TFLite con cuantización INT8 post-entrenamiento
(como menciona el paper sec. 7.2).

Tiempo: ~1-2 min.
Tamaño esperado: ~5-6 MB (MobileNetV3-Large cuantizado).

Uso:
    python model/quantize_export.py \
        --keras model/dronewaste_keras.keras \
        --rep-data ./synthetic_data/vacio \
        --out model/dronewaste_int8.tflite
"""
import argparse
from pathlib import Path

def quantize(keras_path: str, rep_data_dir: str, out_path: str, n_calib: int = 100):
    import tensorflow as tf
    import numpy as np

    model = tf.keras.models.load_model(keras_path)

    # Generador de datos representativos para calibración
    img_paths = list(Path(rep_data_dir).glob("*.jpg")) + list(Path(rep_data_dir).glob("*.png"))
    img_paths = img_paths[:n_calib]
    if not img_paths:
        raise ValueError(f"No hay imágenes en {rep_data_dir}")

    def representative_data():
        for p in img_paths:
            img = tf.io.read_file(str(p))
            img = tf.io.decode_image(img, channels=3, expand_animations=False)
            img = tf.image.resize(img, (224, 224))
            img = tf.cast(img, tf.float32)
            yield [tf.expand_dims(img, 0)]

    converter = tf.lite.TFLiteConverter.from_keras_model(model)
    converter.optimizations = [tf.lite.Optimize.DEFAULT]
    converter.representative_dataset = representative_data
    converter.target_spec.supported_ops = [tf.lite.OpsSet.TFLITE_BUILTINS_INT8]
    converter.inference_input_type = tf.uint8
    converter.inference_output_type = tf.uint8

    tflite_bytes = converter.convert()
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    Path(out_path).write_bytes(tflite_bytes)
    size_mb = len(tflite_bytes) / (1024 * 1024)
    print(f"OK: {out_path} ({size_mb:.2f} MB)")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--keras", required=True)
    p.add_argument("--rep-data", required=True, help="Directorio con imágenes representativas")
    p.add_argument("--out", default="model/dronewaste_int8.tflite")
    p.add_argument("--n-calib", type=int, default=100)
    args = p.parse_args()
    quantize(args.keras, args.rep_data, args.out, args.n_calib)


if __name__ == "__main__":
    main()
