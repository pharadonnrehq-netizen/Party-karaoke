FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app.py .
COPY public ./public
ENV PORT=8080 KARAOKE_DB=/app/data/karaoke.sqlite3
EXPOSE 8080
CMD ["python","app.py"]
