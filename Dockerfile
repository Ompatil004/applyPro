FROM node:22-alpine AS frontend-builder
WORKDIR /app/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM python:3.11-slim
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    AUTOAPPLY_CLOUD_MODE=true \
    AUTOAPPLY_DATA_DIR=/data

WORKDIR /app

RUN apt-get update && \
    DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
      libatomic1 \
      ca-certificates \
      lmodern \
      texlive-latex-base \
      texlive-latex-recommended \
      texlive-latex-extra \
      texlive-fonts-recommended && \
    rm -rf /var/lib/apt/lists/* && \
    printf '\\documentclass[10pt,a4paper]{article}\n\\usepackage[top=0.5in,bottom=0.5in,left=0.6in,right=0.6in]{geometry}\n\\usepackage[T1]{fontenc}\n\\usepackage{lmodern}\n\\usepackage{enumitem}\n\\usepackage{titlesec}\n\\usepackage[colorlinks=true]{hyperref}\n\\usepackage{microtype}\n\\begin{document}\nSmoke test\\end{document}\n' > /tmp/smoke.tex && \
    pdflatex -no-shell-escape -interaction=nonstopmode -halt-on-error -output-directory=/tmp /tmp/smoke.tex && \
    rm -f /tmp/smoke.*

COPY requirements.txt ./
RUN pip install --upgrade pip && \
    pip install -r requirements.txt && \
    DEBIAN_FRONTEND=noninteractive playwright install --with-deps chromium && \
    rm -rf /var/lib/apt/lists/*

COPY backend/ ./backend/
COPY --from=frontend-builder /app/frontend/dist ./frontend/dist

RUN mkdir -p /data
VOLUME ["/data"]

EXPOSE 8000
CMD ["sh", "-c", "uvicorn backend.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
