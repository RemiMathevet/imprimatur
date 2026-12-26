FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends tzdata libreoffice-writer-nogui poppler-utils fonts-liberation fonts-dejavu-core && rm -rf /var/lib/apt/lists/*
COPY requirements.txt /app/
RUN pip install --no-cache-dir -r /app/requirements.txt
COPY . /app
WORKDIR /app
# plus aucun programme « setuid » : rien ne redonne de droits à l'intérieur (l'option no-new-privileges ferait double emploi, et le Docker du magasin snap la refuse)
RUN mkdir -m 700 /donnees && chown 1000:1000 /donnees && find / -xdev -type f -perm /6000 -exec chmod a-s {} +
ENV HOME=/tmp PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
ENV IMPRIMATUR_DB=/donnees/imprimatur.db
USER 1000:1000
EXPOSE 5103
CMD ["python", "app.py", "--ecoute", "0.0.0.0"]
