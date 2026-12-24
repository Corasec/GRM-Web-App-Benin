FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1

RUN pip install --no-cache-dir --upgrade pip

# create app directory and the account the application runs as (not root)
RUN mkdir -p /usr/appserver \
    && groupadd --system --gid 10001 app \
    && useradd --system --uid 10001 --gid app --home-dir /home/app --create-home app
WORKDIR /usr/appserver

# install production requirements (dev/test tools are in requirements.dev.txt)
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# copy all the code; the folders the application writes to belong to its account
COPY . .
RUN mkdir -p media staticfiles && chown app:app media staticfiles

EXPOSE 9000

ENTRYPOINT [ "./run.sh" ]

CMD [ "serve" ]
