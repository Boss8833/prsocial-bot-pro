FROM node:22-bookworm-slim

ENV DEBIAN_FRONTEND=noninteractive \
    PLAYWRIGHT_BROWSERS_PATH=/ms-playwright \
    PYTHONUNBUFFERED=1

WORKDIR /app

# Install Python 3 + pip + libatomic1 (required by Playwright's bundled driver)
RUN apt-get update && apt-get install -y --no-install-recommends \
    python3 \
    python3-pip \
    libatomic1 \
    ca-certificates \
    curl \
    && rm -rf /var/lib/apt/lists/*

# Install Python bot dependencies and Playwright Chromium + OS shared libraries
COPY prsocial-bot/requirements.txt ./prsocial-bot/requirements.txt
RUN pip3 install --no-cache-dir --break-system-packages -r prsocial-bot/requirements.txt \
    && python3 -m playwright install chromium --with-deps

# Install Node dependencies and build the frontend bundle
COPY package.json ./
RUN npm install --legacy-peer-deps --no-audit --no-fund

COPY . .
RUN npm run build && npm prune --omit=dev --legacy-peer-deps && mkdir -p /app/prsocial-bot/state

ENV NODE_ENV=production \
    PORT=3000

EXPOSE 3000

CMD ["node", "--max-old-space-size=128", "--experimental-strip-types", "server.ts"]
