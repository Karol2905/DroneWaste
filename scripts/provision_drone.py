"""
Provisiona un dron en AWS IoT Core:
- Crea el Thing
- Genera un certificado X.509 (cert + private key)
- Adjunta la política del stack
- Adjunta el certificado al Thing
- Descarga la Amazon Root CA1
- Imprime el endpoint y el comando para correr el simulador

Uso:
    python scripts/provision_drone.py --thing-name dw-drone-01

Pre-requisitos: stack SAM ya desplegado (existe la política dronewaste-demo-drone-policy).
"""
import argparse
import os
import sys
from pathlib import Path

import boto3
import urllib.request


def provision(thing_name: str, region: str, stack_name: str, certs_dir: Path):
    iot = boto3.client("iot", region_name=region)
    cf = boto3.client("cloudformation", region_name=region)

    # 1. Resolver nombre de la política desde los outputs del stack
    print(f"==> Buscando outputs del stack {stack_name}...")
    stack = cf.describe_stacks(StackName=stack_name)["Stacks"][0]
    outputs = {o["OutputKey"]: o["OutputValue"] for o in stack.get("Outputs", [])}
    policy_name = outputs.get("DronePolicyName")
    if not policy_name:
        print(f"ERROR: stack '{stack_name}' no tiene output DronePolicyName. ¿Está desplegado?")
        sys.exit(1)
    print(f"   Política: {policy_name}")

    # 2. Crear o reusar Thing
    print(f"==> Creando Thing '{thing_name}'...")
    try:
        iot.create_thing(thingName=thing_name)
        print(f"   Creado.")
    except iot.exceptions.ResourceAlreadyExistsException:
        print(f"   Ya existe, reusando.")

    # 3. Crear keys y cert
    certs_dir.mkdir(parents=True, exist_ok=True)
    cert_path = certs_dir / f"{thing_name}.cert.pem"
    key_path = certs_dir / f"{thing_name}.private.key"
    pubkey_path = certs_dir / f"{thing_name}.public.key"
    ca_path = certs_dir / "AmazonRootCA1.pem"
    arn_path = certs_dir / f"{thing_name}.cert.arn"

    if cert_path.exists() and key_path.exists():
        print(f"==> Certificado ya existe en {certs_dir}, reusando.")
        cert_arn = arn_path.read_text().strip()
    else:
        print(f"==> Generando keys + cert...")
        resp = iot.create_keys_and_certificate(setAsActive=True)
        cert_path.write_text(resp["certificatePem"])
        key_path.write_text(resp["keyPair"]["PrivateKey"])
        pubkey_path.write_text(resp["keyPair"]["PublicKey"])
        cert_arn = resp["certificateArn"]
        arn_path.write_text(cert_arn)
        print(f"   Cert ARN: {cert_arn}")

    # 4. Descargar Amazon Root CA si falta
    if not ca_path.exists():
        print(f"==> Descargando Amazon Root CA1...")
        url = "https://www.amazontrust.com/repository/AmazonRootCA1.pem"
        urllib.request.urlretrieve(url, ca_path)
        print(f"   Guardada en {ca_path}")

    # 5. Adjuntar política al cert
    print(f"==> Adjuntando política '{policy_name}' al cert...")
    try:
        iot.attach_policy(policyName=policy_name, target=cert_arn)
    except iot.exceptions.ResourceAlreadyExistsException:
        pass

    # 6. Adjuntar cert al Thing
    print(f"==> Adjuntando cert al Thing '{thing_name}'...")
    iot.attach_thing_principal(thingName=thing_name, principal=cert_arn)

    # 7. Resolver endpoint ATS
    endpoint = iot.describe_endpoint(endpointType="iot:Data-ATS")["endpointAddress"]

    # 8. Imprimir comando final
    print()
    print("=" * 70)
    print("Provisionamiento completo. Ejecuta el simulador con:")
    print()
    print(f"python simulator/drone_sim.py \\")
    print(f"  --endpoint {endpoint} \\")
    print(f"  --cert {cert_path} \\")
    print(f"  --key {key_path} \\")
    print(f"  --root-ca {ca_path} \\")
    print(f"  --thing-name {thing_name} \\")
    print(f"  --rate 30 --duration 1800")
    print("=" * 70)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--thing-name", default="dw-drone-01")
    p.add_argument("--region", default=os.environ.get("AWS_REGION", "us-east-1"))
    p.add_argument("--stack-name", default="dronewaste-demo")
    p.add_argument("--certs-dir", default="simulator/certs")
    args = p.parse_args()

    provision(
        thing_name=args.thing_name,
        region=args.region,
        stack_name=args.stack_name,
        certs_dir=Path(args.certs_dir),
    )


if __name__ == "__main__":
    main()
