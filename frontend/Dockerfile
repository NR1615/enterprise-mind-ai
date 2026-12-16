# Stage 1: compile the React app with Node.
FROM node:26-alpine AS build
WORKDIR /src

# Install from the lockfile first so this layer stays cached between code edits.
COPY package.json package-lock.json ./
RUN npm ci

COPY . .
# Vite inlines VITE_* variables into the JavaScript at build time, not at run
# time. It reads them from .env.local here. They are public by design (anyone
# can read them in the browser), so never put a real secret in a VITE_* variable.
RUN npm run build

# Stage 2: serve only the static files. Node, node_modules and the source
# stay behind in stage 1, so the final image is small.
FROM nginx:1.29-alpine
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /src/dist /usr/share/nginx/html
EXPOSE 80
