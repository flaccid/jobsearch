FROM node:24-bookworm-slim
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends \
    libnss3 libatk-bridge2.0-0 libcups2 libdrm2 libxkbcommon0 libxcomposite1 \
    libxdamage1 libxfixes3 libxrandr2 libgbm1 libasound2 libpango-1.0-0 \
    libcairo2 fonts-liberation fonts-dejavu-core ca-certificates \
    && rm -rf /var/lib/apt/lists/*
RUN npm install --omit=dev --ignore-scripts --no-audit --no-fund \
    playwright-core@1.66.0 @sparticuz/chromium@158.0.1 && npm cache clean --force
ENV HOME=/tmp
USER 10001:10001
COPY server.mjs .
CMD ["node", "server.mjs"]
