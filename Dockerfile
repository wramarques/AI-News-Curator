FROM python:3.12-slim

WORKDIR /app

# Runtime navigateur pour Selenium en conteneur Linux
RUN apt-get update && apt-get install -y --no-install-recommends \
    chromium \
    chromium-driver \
    ca-certificates \
    fonts-liberation \
    libasound2 \
    libatk-bridge2.0-0 \
    libatk1.0-0 \
    libc6 \
    libcairo2 \
    libcups2 \
    libdbus-1-3 \
    libexpat1 \
    libfontconfig1 \
    libgbm1 \
    libgcc1 \
    libglib2.0-0 \
    libgtk-3-0 \
    libnspr4 \
    libnss3 \
    libpango-1.0-0 \
    libpangocairo-1.0-0 \
    libstdc++6 \
    libx11-6 \
    libx11-xcb1 \
    libxcb1 \
    libxcomposite1 \
    libxcursor1 \
    libxdamage1 \
    libxext6 \
    libxfixes3 \
    libxi6 \
    libxrandr2 \
    libxrender1 \
    libxss1 \
    libxtst6 \
    wget \
    xdg-utils \
    && rm -rf /var/lib/apt/lists/*

# Sélection du fichier de dépendances via build arg
# Par défaut : requirements.txt (versions == épinglées)
# Pour l'API légère : --build-arg REQUIREMENTS=requirements-api.txt
ARG REQUIREMENTS=requirements.txt
COPY requirements*.txt ./

RUN pip install --upgrade pip && \
    pip install --no-cache-dir -r ${REQUIREMENTS}

# Copie du code source après les dépendances
COPY src/ ./src/
COPY templates/ ./templates/
COPY local-dash/ ./local-dash/


ENV PYTHONUNBUFFERED=1
ENV PYTHONPATH=/app/src
ENV CHROME_BIN=/usr/bin/chromium
ENV CHROMEDRIVER=/usr/bin/chromedriver

EXPOSE 8004

CMD ["python", "-m", "uvicorn", "api.main:app", "--host", "0.0.0.0", "--port", "8004"]
