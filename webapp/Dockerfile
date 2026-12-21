# Bibliothèque MapLibre intégrée à l'image Docker (pas de CDN JavaScript).
FROM node:22-alpine AS map_assets
WORKDIR /build
RUN npm install --no-audit --no-fund --no-save maplibre-gl@6.21.0

FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt /tmp/requirements-api.txt
RUN pip install --no-cache-dir -r /tmp/requirements-api.txt
COPY __init__.py main.py utils.py station_names.py /app/webapp/
COPY static/ /app/webapp/static/
RUN mkdir -p /app/webapp/static/vendor
COPY --from=map_assets /build/node_modules/maplibre-gl/dist/maplibre-gl.mjs /app/webapp/static/vendor/maplibre-gl.mjs
COPY --from=map_assets /build/node_modules/maplibre-gl/dist/maplibre-gl-worker.mjs /app/webapp/static/vendor/maplibre-gl-worker.mjs
COPY --from=map_assets /build/node_modules/maplibre-gl/dist/maplibre-gl.css /app/webapp/static/vendor/maplibre-gl.css
EXPOSE 8000
CMD ["uvicorn", "webapp.main:app", "--host", "0.0.0.0", "--port", "8000"]
