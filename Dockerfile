# Runtime for the qbank pipeline + app/ webapp. Exists mainly to sidestep
# WeasyPrint's GTK/Pango/Cairo dependency on Windows (no system installer,
# no conda). Bake only the OS + Python deps here; the repo root is bind-
# mounted at run time (qbank/, app/, mvp/, data/) so code edits show up
# without a rebuild.
FROM python:3.11-slim

RUN apt-get update && apt-get install -y --no-install-recommends \
    libpango-1.0-0 libpangocairo-1.0-0 libpangoft2-1.0-0 \
    libcairo2 libgdk-pixbuf-2.0-0 libffi8 shared-mime-info \
    fonts-dejavu-core fontconfig \
    libgl1 libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

CMD ["bash"]
