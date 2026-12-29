FROM node:24-bookworm-slim

RUN apt-get update && \
    apt-get install -y --no-install-recommends ca-certificates git && \
    rm -rf /var/lib/apt/lists/* && \
    npm install --global \
      @deepseek-ai/dsh@0.2.2-rc.3 \
      pnpm@11.28.5 && \
    npm cache clean --force

WORKDIR /app
COPY lib.mjs index.mjs ./
RUN mkdir -p /dsh-home /workspace && chown -R node:node /app /dsh-home /workspace

USER node
ENV DSH_HOME=/dsh-home \
    HOME=/dsh-home \
    XDG_CACHE_HOME=/dsh-home/.cache \
    WORKSPACE=/workspace \
    HUB_BASE_URL=http://hub:8000

CMD ["node", "index.mjs"]
