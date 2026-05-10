# Imagen alterna para la Lambda dronewaste-router cuando OR-Tools excede
# los 250 MB unzipped del zip-package.
#
# Usar solo si `sam build` falla con "Unable to bundle". Ver docs/DEPLOYMENT.md §8.

FROM public.ecr.aws/lambda/python:3.11

# Dependencias del sistema (OR-Tools necesita libstdc++ moderno)
RUN dnf install -y gcc-c++ && dnf clean all

# Copiar requirements y app
COPY requirements.txt ${LAMBDA_TASK_ROOT}/
RUN pip install --no-cache-dir -r ${LAMBDA_TASK_ROOT}/requirements.txt

COPY app.py ${LAMBDA_TASK_ROOT}/

CMD ["app.handler"]
