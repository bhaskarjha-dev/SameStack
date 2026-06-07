FROM node:25-slim AS deps
WORKDIR /app
RUN corepack enable && corepack prepare pnpm@11.4.0 --activate
COPY package.json pnpm-lock.yaml* ./
RUN pnpm install --frozen-lockfile || pnpm install

FROM node:25-slim AS builder
WORKDIR /app
RUN corepack enable && corepack prepare pnpm@11.4.0 --activate
COPY --from=deps /app/node_modules ./node_modules
COPY . .
RUN pnpm build

FROM node:25-slim AS runtime
RUN groupadd -g 10001 samestack && useradd -u 10001 -g samestack -s /usr/sbin/nologin -m samestack
WORKDIR /app
COPY --from=builder --chown=10001:10001 /app/.next/standalone ./
COPY --from=builder --chown=10001:10001 /app/.next/static ./.next/static

ENV NODE_ENV="production" \
    PORT="3000" \
    HOSTNAME="0.0.0.0"

USER 10001:10001
EXPOSE 3000

CMD ["node", "server.js"]
