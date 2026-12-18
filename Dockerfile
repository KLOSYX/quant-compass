# Stage 1: Build the React frontend
FROM node:24-alpine AS build

WORKDIR /app/frontend

COPY frontend/package.json frontend/package-lock.json ./

RUN npm ci

COPY frontend/index.html frontend/vite.config.mjs frontend/.oxlintrc.json ./
COPY frontend/src ./src
COPY frontend/public ./public

RUN npm run build

# Stage 2: Build the Python backend
FROM python:3.12-slim

WORKDIR /app/backend

# Use the same locked Python dependencies as the local server.
COPY --from=ghcr.io/astral-sh/uv:0.7.20 /uv /usr/local/bin/uv
COPY backend/pyproject.toml backend/uv.lock ./
RUN uv sync --locked --no-install-project --no-dev
ENV PATH="/app/backend/.venv/bin:$PATH"

COPY backend/main.py ./
COPY backend/api ./api
COPY backend/agent ./agent
COPY backend/core ./core

# Copy the built frontend from the build stage
COPY --from=build /app/frontend/build static

# Expose the port the app runs on
EXPOSE 8666

# Command to run the application
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8666"]
