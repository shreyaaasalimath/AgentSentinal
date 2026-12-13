FROM node:22-slim AS build
WORKDIR /app
COPY package.json package-lock.json ./
# Optional build secret `extra_ca` for TLS-inspecting proxies (see python.Dockerfile).
RUN --mount=type=secret,id=extra_ca,required=false sh -c 'if [ -f /run/secrets/extra_ca ]; then export NODE_EXTRA_CA_CERTS=/run/secrets/extra_ca; fi; npm ci'
COPY . .
# Rewrites are resolved at build time, so the API address is a build argument.
ARG AS_API_INTERNAL_URL=http://api:8000
ENV AS_API_INTERNAL_URL=$AS_API_INTERNAL_URL
RUN npx next build

FROM node:22-slim
WORKDIR /app
ENV NODE_ENV=production PORT=3000 HOSTNAME=0.0.0.0
COPY --from=build /app/.next/standalone ./
COPY --from=build /app/.next/static ./.next/static
USER node
EXPOSE 3000
CMD ["node", "server.js"]
