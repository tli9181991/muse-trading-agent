FROM python:3.13-slim
WORKDIR /opt/agent
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app app
COPY dashboard dashboard
COPY .streamlit .streamlit
COPY scripts scripts
RUN mkdir -p /opt/agent/data
CMD ["python","-m","uvicorn","app.api.main:app","--host","0.0.0.0","--port","8000"]