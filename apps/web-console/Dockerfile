# Derleme bağlamı: repo kökü.
FROM node:22-slim AS build
WORKDIR /src
COPY apps/web-console/package.json apps/web-console/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY apps/web-console ./
COPY apps/web-widget/widget.js ./public/widget.js
ENV NEXT_TELEMETRY_DISABLED=1 API_INTERNAL_URL=http://api:8000
RUN npm run build

FROM node:22-slim
ENV NODE_ENV=production NEXT_TELEMETRY_DISABLED=1 PORT=3000 HOSTNAME=0.0.0.0
WORKDIR /app
COPY --from=build --chown=node:node /src/.next/standalone ./
COPY --from=build --chown=node:node /src/.next/static ./.next/static
COPY --from=build --chown=node:node /src/public ./public
USER node
EXPOSE 3000
CMD ["node", "server.js"]
