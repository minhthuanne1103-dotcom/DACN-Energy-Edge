FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY models/ ./models/
COPY app.py ai_explain.py ai_device.py ./
CMD ["python", "-u", "app.py"]
