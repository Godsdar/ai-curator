FROM oven/bun:1.3.12 AS build
WORKDIR /app
COPY package.json bun.lock ./
RUN bun install --frozen-lockfile
COPY . .
RUN bun run build

FROM nginx:1.30-alpine
COPY --from=nginx-conf default.conf /etc/nginx/conf.d/default.conf
COPY --from=nginx-conf common.conf app.conf security-headers.conf /etc/nginx/
# Used only by compose.prod.yaml.
COPY --from=nginx-conf https.conf.template /etc/nginx/https/https.conf.template
# There Nginx is not root, and a new volume takes the owner of the folder it is mounted over.
RUN chown nginx /var/cache/nginx && install -d -o nginx -m 700 /var/lib/acme
COPY --from=build /app/dist /usr/share/nginx/html
