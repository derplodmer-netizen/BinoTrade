FROM node:22-alpine AS build
WORKDIR /app
COPY package.json package-lock.json* ./
RUN npm ci || npm install
COPY . .
ARG VITE_API_URL
ENV VITE_API_URL=$VITE_API_URL
RUN npm run build

FROM nginx:1.27-alpine
COPY nginx/default.conf.template /etc/nginx/templates/default.conf.template
COPY --chmod=755 nginx/05-check-env.sh /docker-entrypoint.d/05-check-env.sh
COPY --from=build /app/dist /usr/share/nginx/html
ENV PORT=8080 API_ORIGIN=""
EXPOSE 8080
