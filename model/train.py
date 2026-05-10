"""
Fine-tuning rápido de MobileNetV3-Large para clasificación del nivel de
llenado de contenedores (5 clases: Vacío, Bajo, Medio, Alto, Desbordado).

NOTA para la demo MVP:
- Si NO tienes tiempo de etiquetar imágenes reales, este script puede
  trabajar sobre un dataset sintético generado por `synthetic_dataset.py`
  (parches de color que mapean a niveles de llenado). El modelo así
  entrenado no es útil para campo, pero SÍ sirve para demostrar el flujo:
    drone -> CNN -> cuantización INT8 -> TFLite -> resultado en MQTT
- Si tienes el dataset TACO re-etiquetado, apunta --data al directorio
  con estructura ImageFolder: data_dir/{vacio,bajo,medio,alto,desbordado}/

Uso:
    python model/train.py --data ./synthetic_data --epochs 8

Tiempo estimado en CPU: ~15 min para dataset sintético de 2k imágenes.
En GPU (Colab T4): ~3 min.
"""
import argparse
import os
from pathlib import Path

# Imports lazy para que el script no falle si TF no está instalado
def _import_tf():
    import tensorflow as tf
    return tf


CLASS_NAMES = ["vacio", "bajo", "medio", "alto", "desbordado"]
IMG_SIZE = (224, 224)


def build_model(num_classes: int):
    tf = _import_tf()
    base = tf.keras.applications.MobileNetV3Large(
        input_shape=(*IMG_SIZE, 3),
        include_top=False,
        weights="imagenet",
        minimalistic=False,
    )
    base.trainable = False  # primero entrenamos la cabeza

    inputs = tf.keras.Input(shape=(*IMG_SIZE, 3))
    x = tf.keras.applications.mobilenet_v3.preprocess_input(inputs)
    x = base(x, training=False)
    x = tf.keras.layers.GlobalAveragePooling2D()(x)
    x = tf.keras.layers.Dropout(0.3)(x)
    outputs = tf.keras.layers.Dense(num_classes, activation="softmax")(x)
    model = tf.keras.Model(inputs, outputs)
    return model, base


def train(data_dir: str, out_path: str, epochs: int = 8, batch_size: int = 32):
    tf = _import_tf()

    train_ds = tf.keras.utils.image_dataset_from_directory(
        data_dir, validation_split=0.2, subset="training", seed=42,
        image_size=IMG_SIZE, batch_size=batch_size, class_names=CLASS_NAMES,
    )
    val_ds = tf.keras.utils.image_dataset_from_directory(
        data_dir, validation_split=0.2, subset="validation", seed=42,
        image_size=IMG_SIZE, batch_size=batch_size, class_names=CLASS_NAMES,
    )

    # Augmentation (sec. 7.2 del paper)
    aug = tf.keras.Sequential([
        tf.keras.layers.RandomFlip("horizontal"),
        tf.keras.layers.RandomRotation(15 / 360.0),
        tf.keras.layers.RandomBrightness(0.2),
        tf.keras.layers.RandomContrast(0.2),
    ])
    train_ds = train_ds.map(lambda x, y: (aug(x, training=True), y),
                            num_parallel_calls=tf.data.AUTOTUNE).prefetch(tf.data.AUTOTUNE)
    val_ds = val_ds.prefetch(tf.data.AUTOTUNE)

    model, base = build_model(len(CLASS_NAMES))
    model.compile(
        optimizer=tf.keras.optimizers.Adam(1e-3),
        loss="sparse_categorical_crossentropy",
        metrics=["accuracy"],
    )

    print("==> Fase 1: entrenamiento de la cabeza...")
    model.fit(train_ds, validation_data=val_ds, epochs=epochs)

    # Fase 2: fine-tuning de las últimas capas
    print("==> Fase 2: fine-tuning...")
    base.trainable = True
    for layer in base.layers[:-30]:
        layer.trainable = False
    model.compile(
        optimizer=tf.keras.optimizers.Adam(1e-5),
        loss="sparse_categorical_crossentropy",
        metrics=["accuracy"],
    )
    model.fit(train_ds, validation_data=val_ds, epochs=max(2, epochs // 2))

    # Guardar
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    model.save(out_path)
    print(f"OK: modelo guardado en {out_path}")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--data", required=True, help="Directorio ImageFolder")
    p.add_argument("--out", default="model/dronewaste_keras.keras")
    p.add_argument("--epochs", type=int, default=8)
    p.add_argument("--batch-size", type=int, default=32)
    args = p.parse_args()

    train(args.data, args.out, args.epochs, args.batch_size)


if __name__ == "__main__":
    main()
