FROM python:3.12-slim
WORKDIR /srv
COPY app.py /srv/app.py
USER 65534:65534
CMD ["python3", "-B", "/srv/app.py"]
