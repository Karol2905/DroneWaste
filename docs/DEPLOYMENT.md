# Guía completa de despliegue — DroneWaste

Esta guía cubre desde **cero absoluto** (sin cuenta AWS) hasta tener el sistema desplegado, validado y consumiendo eventos en vivo. Tiempo estimado: **45-90 minutos** la primera vez, ~10 minutos en despliegues subsecuentes.

## Tabla de contenidos

1. [Prerrequisitos one-time](#1-prerrequisitos-one-time)
2. [Configuración de credenciales AWS](#2-configuración-de-credenciales-aws)
3. [Preflight check](#3-preflight-check)
4. [Despliegue del stack](#4-despliegue-del-stack)
5. [Validación post-despliegue](#5-validación-post-despliegue)
6. [Conexión del simulador](#6-conexión-del-simulador)
7. [Troubleshooting](#7-troubleshooting)
8. [Despliegue alterno: Lambda Container Image](#8-despliegue-alterno-lambda-container-image)
9. [Monitoreo de costos](#9-monitoreo-de-costos)

---

## 1. Prerrequisitos one-time

### 1.1 Cuenta AWS

Si no tienes: ve a https://aws.amazon.com → "Create an AWS Account". Necesitas tarjeta de crédito (no la cobran si te quedas en Free Tier). La activación toma 2-10 minutos.

### 1.2 Crear un usuario IAM con permisos para la demo

**Nunca uses la cuenta root para desplegar.** Crea un usuario IAM:

1. Consola AWS → IAM → Users → Create user
2. Nombre: `dronewaste-deployer`
3. **Marca** "Provide user access to AWS Management Console" (opcional, útil para debug)
4. Attach policies directly:
   - `IAMFullAccess` (para crear roles de Lambda)
   - `AWSCloudFormationFullAccess`
   - `AWSLambda_FullAccess`
   - `AmazonAPIGatewayAdministrator`
   - `AmazonDynamoDBFullAccess`
   - `AmazonS3FullAccess`
   - `AWSIoTFullAccess`
   - `CloudWatchLogsFullAccess`
   - `AmazonEventBridgeFullAccess`

> **Para producción** estos permisos son demasiado amplios. Para una demo de 2 días son aceptables.

5. Después de crear el usuario → pestaña "Security credentials" → "Create access key" → tipo "Command Line Interface (CLI)" → guarda **Access Key ID** y **Secret Access Key**.

### 1.3 Instalar AWS CLI v2

**macOS:**
```bash
curl "https://awscli.amazonaws.com/AWSCLIV2.pkg" -o "AWSCLIV2.pkg"
sudo installer -pkg AWSCLIV2.pkg -target /
aws --version  # debe imprimir aws-cli/2.x.x
```

**Linux:**
```bash
curl "https://awscli.amazonaws.com/awscli-exe-linux-x86_64.zip" -o "awscliv2.zip"
unzip awscliv2.zip && sudo ./aws/install
aws --version
```

**Windows:** descarga el MSI desde https://awscli.amazonaws.com/AWSCLIV2.msi

### 1.4 Instalar AWS SAM CLI

```bash
# Cualquier OS, vía pip
pip install aws-sam-cli
sam --version  # debe imprimir SAM CLI, version 1.x.x
```

### 1.5 Instalar Docker

SAM lo necesita para `sam build --use-container` (compila las dependencias de Lambda en una imagen igual al runtime de AWS, evitando errores de "tu numpy es x86 pero Lambda corre arm64" o cosas similares).

- **macOS / Windows:** Docker Desktop (https://www.docker.com/products/docker-desktop)
- **Linux:** `sudo apt install docker.io && sudo usermod -aG docker $USER` (relogin)

Verifica:
```bash
docker run --rm hello-world
```

### 1.6 Python 3.11

```bash
python --version  # debe imprimir 3.11.x o 3.12.x
```

Si no tienes 3.11+, usa `pyenv` (Linux/Mac) o el instalador de python.org.

---

## 2. Configuración de credenciales AWS

```bash
aws configure
```

Te pedirá:
```
AWS Access Key ID:     <pega el Access Key ID del paso 1.2>
AWS Secret Access Key: <pega el Secret>
Default region name:   us-east-1
Default output format: json
```

> **¿Por qué `us-east-1`?** Es la región con menor latencia desde Bogotá entre las que tienen todos los servicios (IoT Core + SAM + Lambda runtime nuevo). `us-east-2` también funciona. Evita `sa-east-1` (São Paulo) — tiene IoT pero costos más altos y algunos features con retraso.

Verifica que la credencial funcione:

```bash
aws sts get-caller-identity
```

Debe imprimir:
```json
{
    "UserId": "AIDAxxx...",
    "Account": "123456789012",
    "Arn": "arn:aws:iam::123456789012:user/dronewaste-deployer"
}
```

Si ves `Unable to locate credentials` o `InvalidClientTokenId`, repite `aws configure`.

---

## 3. Preflight check

Ejecuta este script antes del despliegue. Detecta el 90% de los problemas comunes:

```bash
cd dronewaste-demo
./scripts/preflight.sh
```

Si todo está OK verás `✓ Preflight OK, listo para desplegar`. Si algo falla, el script te dice qué arreglar.

---

## 4. Despliegue del stack

### 4.1 Generar los datos de Chapinero (si no lo hiciste antes)

```bash
python simulator/generate_containers.py
# Genera data/chapinero_containers.geojson con 2.000 contenedores
```

### 4.2 Desplegar

```bash
cd infra
./deploy.sh
```

Lo que pasa internamente, paso a paso:

**Paso A: `sam validate`** (~2s)
Valida sintaxis YAML y referencias del template. Si falla, hay un typo en `template.yaml`.

**Paso B: `sam build --use-container`** (~3-5 min la primera vez, ~30s después)
- Lanza un contenedor Docker con la imagen oficial `public.ecr.aws/sam/build-python3.11`
- Por cada Lambda copia el código y corre `pip install -r requirements.txt`
- Para `dronewaste-router`, instala OR-Tools (~80MB compilado)
- Output en `.aws-sam/build/`

> **Si ves `Build Failed` con OR-Tools**, el zip de la Lambda excede los 250 MB unzipped que permite Lambda. Salta a la sección [8. Despliegue alterno: Lambda Container Image](#8-despliegue-alterno-lambda-container-image).

**Paso C: `sam deploy`** (~3-5 min)
- Sube los artefactos a un bucket S3 administrado por SAM (lo crea automáticamente con `--resolve-s3`)
- Crea/actualiza el stack `dronewaste-demo` en CloudFormation
- En el log verás cada recurso pasar por `CREATE_IN_PROGRESS` → `CREATE_COMPLETE`

Recursos que crea (12 en total):
1. `IngestFunction` — Lambda dronewaste-demo-ingest
2. `RouterFunction` — Lambda dronewaste-demo-router
3. `IngestFunctionRole` + `RouterFunctionRole` — IAM roles
4. `ContainerStateTable` — DynamoDB
5. `RoutesTable` — DynamoDB
6. `EventsBucket` — S3
7. `IoTRule` — Topic rule que enruta MQTT a Lambda
8. `IngestFromIoTPermission` — Lambda permission
9. `DronePolicy` — IoT policy

**Paso D: outputs del stack**
Al final imprime una tabla con los nombres/ARNs y el endpoint IoT. Cópialos.

### 4.3 Salida exitosa esperada

```
==> Stack desplegado. Endpoints clave:
-----------------------------------------------------------------
|                       DescribeStacks                          |
+-----------------------------+---------------------------------+
| OutputKey                   | OutputValue                     |
+-----------------------------+---------------------------------+
| StateTableName              | dronewaste-demo-state           |
| RoutesTableName             | dronewaste-demo-routes          |
| EventsBucketName            | dronewaste-demo-events-12345... |
| DronePolicyName             | dronewaste-demo-drone-policy    |
| IngestFunctionArn           | arn:aws:lambda:us-east-1:...    |
| RouterFunctionArn           | arn:aws:lambda:us-east-1:...    |
+-----------------------------+---------------------------------+

==> IoT endpoint:
abc123def456-ats.iot.us-east-1.amazonaws.com
```

---

## 5. Validación post-despliegue

### 5.1 Lambdas existen y tienen código

```bash
aws lambda get-function --function-name dronewaste-demo-ingest \
  --query "Configuration.[FunctionName,Runtime,Handler,CodeSize]"
```

`CodeSize` debe ser > 0.

### 5.2 IoT Rule está activa

```bash
aws iot get-topic-rule --rule-name dronewaste_demo_ingest \
  --query "rule.[ruleName,ruleDisabled,sql]"
```

`ruleDisabled` debe ser `false`.

### 5.3 Tablas existen

```bash
aws dynamodb describe-table --table-name dronewaste-demo-state \
  --query "Table.[TableName,TableStatus,ItemCount]"
```

`TableStatus` debe ser `ACTIVE`.

### 5.4 Test manual de la Lambda router

Mejor verificación: invoca la Lambda directamente. La tabla `state` está vacía así que retornará `no_candidates`, pero confirma que las dependencias están bien.

```bash
aws lambda invoke --function-name dronewaste-demo-router \
  --payload '{"trigger":"test"}' \
  --cli-binary-format raw-in-base64-out \
  /tmp/router-out.json && cat /tmp/router-out.json
```

Esperado:
```json
{"status": "no_candidates", "candidates": 0}
```

Si ves `Errno: ImportError: ortools` → el zip se desplegó pero las dependencias no se incluyeron. Ve a la sección [8](#8-despliegue-alterno-lambda-container-image).

---

## 6. Conexión del simulador

### 6.1 Provisionar el dron

```bash
cd ..  # de vuelta a dronewaste-demo/
python scripts/provision_drone.py --thing-name dw-drone-01
```

Output esperado:
```
==> Buscando outputs del stack dronewaste-demo...
   Política: dronewaste-demo-drone-policy
==> Creando Thing 'dw-drone-01'...
   Creado.
==> Generando keys + cert...
   Cert ARN: arn:aws:iot:us-east-1:123456789012:cert/abc...
==> Descargando Amazon Root CA1...
==> Adjuntando política 'dronewaste-demo-drone-policy' al cert...
==> Adjuntando cert al Thing 'dw-drone-01'...

======================================================================
Provisionamiento completo. Ejecuta el simulador con:
python simulator/drone_sim.py \
  --endpoint abc123-ats.iot.us-east-1.amazonaws.com \
  --cert simulator/certs/dw-drone-01.cert.pem \
  --key simulator/certs/dw-drone-01.private.key \
  --root-ca simulator/certs/AmazonRootCA1.pem \
  --thing-name dw-drone-01 \
  --rate 30 --duration 1800
======================================================================
```

### 6.2 Pre-cargar estado para el dashboard

```bash
python scripts/seed_history.py
```

### 6.3 Smoke test: 30 segundos de simulador

Antes de la demo, lanza el simulador con duración corta para validar end-to-end:

```bash
# Pega el comando que imprimió provision_drone.py, pero con --duration 30
python simulator/drone_sim.py \
  --endpoint <TU-ENDPOINT> \
  --cert simulator/certs/dw-drone-01.cert.pem \
  --key simulator/certs/dw-drone-01.private.key \
  --root-ca simulator/certs/AmazonRootCA1.pem \
  --thing-name dw-drone-01 \
  --rate 5 --duration 30
```

Logs esperados:
```
INFO Cargados 2000 contenedores
INFO Conectando a abc123-ats.iot.us-east-1.amazonaws.com ...
INFO Conectado como dw-drone-01
INFO Iniciando simulación: rate=5 ev/s objetivo, duration=30s
INFO Publicados 50 eventos (5.0 ev/s, 18000 ev/h)
...
INFO Simulación finalizada
INFO   Publicados:    150
INFO   Fallidos:      0
```

### 6.4 Verificar que los eventos llegaron a Lambda

```bash
aws logs tail /aws/lambda/dronewaste-demo-ingest --since 2m
```

Debes ver líneas tipo:
```
ingest done | processed=1 errors=0 latency=87.3ms overflow=False
```

Si no ves nada, salta a [7. Troubleshooting](#7-troubleshooting), sección "no llegan eventos".

### 6.5 Verificar DynamoDB

```bash
aws dynamodb scan --table-name dronewaste-demo-state --limit 5 \
  --query "Items[].[container_id.S,state.N,last_seen.S]" --output table
```

Debes ver al menos 5 contenedores con su estado y timestamp.

---

## 7. Troubleshooting

### "User is not authorized to perform: cloudformation:CreateStack"
Tu usuario IAM no tiene permisos. Vuelve al paso 1.2 y agrega `AWSCloudFormationFullAccess`.

### "An error occurred (ResourceNotFoundException) when calling DescribeStacks"
Estás consultando un stack en una región distinta a la del despliegue. Verifica:
```bash
aws configure get region
```

### "Build Failed" con OR-Tools
El zip excede 250 MB. Ve a la sección [8](#8-despliegue-alterno-lambda-container-image).

### "Docker is not running"
Inicia Docker Desktop o `sudo systemctl start docker`. Verifica con `docker ps`.

### El simulador conecta pero no llegan eventos a Lambda

1. Verifica la IoT Rule:
   ```bash
   aws iot get-topic-rule --rule-name dronewaste_demo_ingest
   ```
   Debe estar `ruleDisabled: false`.

2. Verifica que el simulador esté publicando al topic correcto: el topic debe ser `dronewaste/{thing_name}/observations`. El código del simulador lo construye automáticamente desde `--thing-name`.

3. **Test rápido desde la consola IoT Core:**
   - AWS Console → IoT Core → Test client → Subscribe a `dronewaste/+/observations`
   - Si en el cliente ves los mensajes pero no llegan a la Lambda → la IoT Rule no está enrutando. Revisa `template.yaml` línea `Sql:`.

### "Connection refused" o "Time out" al conectar el simulador
- Verifica el endpoint con `aws iot describe-endpoint --endpoint-type iot:Data-ATS`
- Verifica que el cert esté ACTIVE: `aws iot describe-certificate --certificate-id <id>`
- Firewall corporativo puede bloquear puerto 8883 (MQTT/TLS). Prueba desde otra red.

### La Lambda router timeoutea
Aumenta el `Timeout` en `template.yaml` (default 60s) y/o reduce `SOLVER_TIME_LIMIT_S`. El número de candidatos también importa: si tienes >500 contenedores en estado >=3, baja a >=4 únicamente en `fetch_candidates()`.

### "Unable to locate credentials" durante despliegue
Re-ejecuta `aws configure` o `aws configure list` para ver qué tienes cargado.

### El stack queda en `ROLLBACK_COMPLETE`
Significa que algo falló durante la creación. Para retomar, debes borrarlo:
```bash
aws cloudformation delete-stack --stack-name dronewaste-demo
aws cloudformation wait stack-delete-complete --stack-name dronewaste-demo
```
Luego mira los eventos para entender qué falló:
```bash
aws cloudformation describe-stack-events --stack-name dronewaste-demo \
  --query "StackEvents[?ResourceStatus=='CREATE_FAILED']"
```

---

## 8. Despliegue alterno: Lambda Container Image

Si OR-Tools no cabe en el zip de Lambda (límite 250MB unzipped), usamos imagen Docker (límite 10GB).

### 8.1 Crea el Dockerfile

Ya está incluido en `lambdas/router/Dockerfile`.

### 8.2 Modifica `template.yaml`

Reemplaza el bloque `RouterFunction` por:

```yaml
  RouterFunction:
    Type: AWS::Serverless::Function
    Properties:
      FunctionName: !Sub "${ProjectName}-${Environment}-router"
      PackageType: Image
      ImageUri: !Sub "${AWS::AccountId}.dkr.ecr.${AWS::Region}.amazonaws.com/${ProjectName}-router:latest"
      Timeout: 60
      MemorySize: 1024
      Policies:
        - DynamoDBCrudPolicy:
            TableName: !Ref ContainerStateTable
        - DynamoDBCrudPolicy:
            TableName: !Ref RoutesTable
    Metadata:
      Dockerfile: Dockerfile
      DockerContext: ../lambdas/router/
      DockerTag: latest
```

### 8.3 Crear repositorio ECR (una vez)

```bash
aws ecr create-repository --repository-name dronewaste-router --region us-east-1
```

### 8.4 Re-desplegar

```bash
sam build
sam deploy --resolve-image-repos
```

SAM construye la imagen, la sube a ECR, y CloudFormation actualiza la Lambda.

---

## 9. Monitoreo de costos

### 9.1 Activa alertas de billing

Consola → Billing → "Budgets" → "Create budget":
- Tipo: Monthly cost
- Threshold: $10 USD (más que suficiente para la demo)
- Alerta por email cuando llegue al 80%

### 9.2 Ver costo actual

```bash
aws ce get-cost-and-usage \
  --time-period Start=$(date -u +%Y-%m-01),End=$(date -u +%Y-%m-%d) \
  --granularity DAILY \
  --metrics UnblendedCost \
  --query "ResultsByTime[].[TimePeriod.Start,Total.UnblendedCost.Amount]" \
  --output table
```

### 9.3 Apaga el simulador cuando no demuestres

Cada hora de simulador a 30 ev/s = ~108k mensajes IoT + 108k invocaciones Lambda. Sigue siendo barato (<$0.50/h) pero acumula.

### 9.4 Limpieza completa al terminar

```bash
./scripts/teardown.sh
```

Borra el stack, vacía el bucket de eventos, elimina certificados y Things. Después verifica en consola que no quedó nada.
