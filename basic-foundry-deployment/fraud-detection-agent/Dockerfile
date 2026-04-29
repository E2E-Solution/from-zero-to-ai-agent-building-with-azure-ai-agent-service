FROM python:3.12-slim

WORKDIR /app

COPY requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

COPY agent.py tools.py main.py ./

# Foundry's hosted-agent runtime expects the protocol library on port 8088.
EXPOSE 8088

CMD ["python", "main.py"]
