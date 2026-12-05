# syntax=docker/dockerfile:1

FROM --platform=$BUILDPLATFORM node:26.14.0-alpine3.25@sha256:454d0b047f8c94058fee4e5c4c05c6ff84eb61989321c334cbb6f343f295a9eb AS build
WORKDIR /app

COPY package.json package-lock.json ./
RUN --mount=type=cache,target=/root/.npm npm ci --ignore-scripts --no-audit --no-fund

COPY index.html tsconfig*.json vite.config.ts ./
COPY src ./src
COPY public ./public
RUN npm run build

FROM nginx:1.30.8-alpine3.24-slim@sha256:e9eaa7298465eab06d618c51556fdcf3fb5061f9ff40bd28ee898fbd7ee7f900 AS runtime

# Defaults; override at runtime with --env-file .env or -e
ENV NGINX_CLIENT_MAX_BODY_SIZE=100m \
    NGINX_BACKEND_URL=https://mis.clfs.wtf \
    NGINX_PUBLIC_ORIGIN="" \
    NGINX_ENTRYPOINT_LOCAL_RESOLVERS=1

# The nginx entrypoint renders templates via envsubst on start
COPY --chmod=755 nginx-resolver.envsh /docker-entrypoint.d/19-bff-resolver.envsh
COPY --chmod=755 nginx-admin-path.sh /docker-entrypoint.d/18-admin-path.sh
COPY --from=build /app/dist/index.html /etc/nginx/portal-index.html
COPY nginx.conf.template /etc/nginx/templates/default.conf.template
COPY --from=build /app/dist /usr/share/nginx/html

EXPOSE 80

HEALTHCHECK --interval=30s --timeout=3s CMD wget -qO- http://127.0.0.1/ >/dev/null || exit 1

CMD ["nginx", "-g", "daemon off;"]
