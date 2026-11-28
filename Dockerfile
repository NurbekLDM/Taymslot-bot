FROM python:3.13-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 HOST=0.0.0.0 PORT=8080 DATA_DIR=/data
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
VOLUME /data
EXPOSE 8080
# MUHIM: faqat BITTA nusxa ishlasin (bitta jarayon) — ikki nusxa Telegram polling va Uzum so'rovlar tezligini buzadi
CMD ["python", "-m", "app.main"]
