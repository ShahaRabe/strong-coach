# Official multi-arch Python image; the Supervisor builds it for this machine's platform.
FROM python:3.13-alpine

RUN apk add --no-cache tzdata \
 && pip install --no-cache-dir "aiohttp>=3.9,<4"

COPY app /app
WORKDIR /app

CMD [ "python3", "-u", "/app/main.py" ]
