FROM python:3.12-slim

ARG AGENT_NAME
WORKDIR /app

COPY ${AGENT_NAME}/requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

COPY _shared ./_shared
COPY ${AGENT_NAME}/main.py ./main.py

EXPOSE 8088

CMD ["python", "main.py"]
