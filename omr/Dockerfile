# Optical music recognition: Audiveris (open source, AGPL) behind a tiny HTTP endpoint.
FROM ubuntu:24.04
ARG AUDIVERIS_VERSION=5.11.0
ENV DEBIAN_FRONTEND=noninteractive \
    TESSDATA_PREFIX=/opt/tessdata
# The .deb is unpacked rather than installed: its install script only adds a desktop menu
# entry and fails in a container. Its declared dependencies are installed separately;
# GTK is not declared but is loaded at startup even in batch mode. The Tesseract language
# data lets Audiveris read titles and other text on the page; it needs the full models
# (with the legacy engine), which the Ubuntu packages leave out.
RUN apt-get update \
 && apt-get install -y --no-install-recommends ca-certificates curl python3 \
      libgtk-3-0t64 fontconfig fonts-dejavu-core \
 && curl -fsSL -o /tmp/audiveris.deb \
    "https://github.com/Audiveris/audiveris/releases/download/${AUDIVERIS_VERSION}/Audiveris-${AUDIVERIS_VERSION}-ubuntu24.04-x86_64.deb" \
 && deps="$(dpkg-deb -f /tmp/audiveris.deb Depends | sed 's/([^)]*)//g; s/|[^,]*//g; s/,/ /g')" \
 && apt-get install -y --no-install-recommends $deps \
 && dpkg-deb -x /tmp/audiveris.deb / \
 && mkdir -p /opt/tessdata \
 && for lang in eng pol; do \
      curl -fsSL -o /opt/tessdata/$lang.traineddata \
        "https://github.com/tesseract-ocr/tessdata/raw/4.1.0/$lang.traineddata"; \
    done \
 && rm /tmp/audiveris.deb && rm -rf /var/lib/apt/lists/*
COPY omr_service.py /app/omr_service.py
EXPOSE 8080
CMD ["python3", "-u", "/app/omr_service.py"]
