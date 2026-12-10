FROM python:3.12-slim

RUN useradd -m -u 1000 user
WORKDIR /app

COPY --chown=user:user . .
RUN mkdir -p /app/data && chown -R user:user /app/data

USER user

ENV PYTHONUNBUFFERED=1
ENV HOST=0.0.0.0
ENV PORT=8788

EXPOSE 8788

CMD ["python3", "server.py"]
