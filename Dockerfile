FROM python:3.12-slim AS runtime
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

FROM python:3.12-slim AS fonts
RUN apt-get update && apt-get install -y --no-install-recommends fonts-dejavu-core

FROM node:22-alpine AS swagger
WORKDIR /docs
RUN npm install --no-fund --no-audit --ignore-scripts swagger-ui-dist@5.29.0 && mkdir /assets && cp node_modules/swagger-ui-dist/swagger-ui-bundle.js node_modules/swagger-ui-dist/swagger-ui.css node_modules/swagger-ui-dist/LICENSE /assets/

FROM node:22-alpine AS node-libs
WORKDIR /ui
COPY web/package*.json ./
RUN npm ci --no-fund --no-audit
FROM node-libs AS ui
COPY web/ ./
RUN npm run build

FROM runtime AS backend
COPY --from=fonts /usr/share/fonts/truetype/dejavu/DejaVuSans.ttf /usr/share/fonts/DejaVuSans.ttf
COPY --from=fonts /usr/share/doc/fonts-dejavu-core/copyright /usr/share/fonts/LICENSE
COPY --from=swagger /assets/ swagger/
COPY bank/ bank/
RUN python -m grpc_tools.protoc -I . --python_out=. --grpc_python_out=. bank/ledger.proto
COPY tests/ tests/
USER 10001
CMD ["python", "-m", "uvicorn", "bank.main:app", "--host", "0.0.0.0", "--port", "8780", "--no-access-log"]

FROM backend
COPY --from=ui /ui/dist/ public/
