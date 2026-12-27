FROM python:3.12-alpine

COPY requirements.txt /srv/corvee/requirements.txt

RUN apk add --no-cache nginx mariadb-dev zlib-dev gcc musl-dev sqlite tzdata && \
    pip3 install --no-cache-dir -r /srv/corvee/requirements.txt && \
    apk del gcc musl-dev && \
    addgroup -S corvee && \
    adduser -S -G corvee corvee && \
    mkdir -p /srv/static /tmp/nginx/client_body /tmp/nginx/proxy \
        /tmp/nginx/fastcgi /tmp/nginx/uwsgi /tmp/nginx/scgi && \
    chown -R corvee:corvee /srv /tmp/nginx

COPY deploy/nginx.conf /etc/nginx/nginx.conf
COPY --chown=root:root corvee /srv/corvee/corvee
COPY --chown=root:root manage.py /srv/corvee/manage.py
COPY deploy/start.sh /start.sh
COPY deploy/jobs.sh /jobs.sh

WORKDIR /srv/corvee
EXPOSE 8080
ENV TZ=Europe/Amsterdam
USER corvee
ENTRYPOINT ["/start.sh"]
