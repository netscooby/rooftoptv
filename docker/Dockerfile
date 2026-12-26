# Build the Rooftop TV image from the Docker package.
FROM ubuntu:24.04
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
    python3 nginx ffmpeg comskip util-linux ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --gid 10001 rooftoptv \
    && useradd --uid 10001 --gid 10001 --no-create-home --home-dir /var/lib/rooftoptv --shell /usr/sbin/nologin rooftoptv \
    && mkdir -p /etc/rooftoptv/settings /var/lib/rooftoptv/hls /var/lib/rooftoptv/recordings /opt/rooftoptv /var/www/rooftoptv \
    && chmod 700 /etc/rooftoptv/settings \
    && chown -R 10001:10001 /etc/rooftoptv/settings /var/lib/rooftoptv
COPY payload/server/ /opt/rooftoptv/
COPY payload/tools/hdhr/*.py /opt/rooftoptv/
COPY payload/web/ /var/www/rooftoptv/
COPY payload/web/config.html /opt/rooftoptv/config.html
COPY runtime.py /opt/rooftoptv/docker-runtime.py
USER 10001:10001
ENV ROOFTOPTV_RUNTIME=docker ROOFTOPTV_CONFIG=/etc/rooftoptv/settings/config.json PYTHONDONTWRITEBYTECODE=1
STOPSIGNAL SIGTERM
EXPOSE 8108
CMD ["python3", "/opt/rooftoptv/docker-runtime.py", "run"]
