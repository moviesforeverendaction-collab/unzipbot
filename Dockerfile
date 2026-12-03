# --- build ------------------------------------------------------------------ #
# A separate stage so the toolchain needed to fetch and build dependencies — git
# for the cbgram VCS install, gcc for anything without a wheel — never reaches
# the shipped image.
FROM python:3.11-slim AS build

ENV PIP_NO_CACHE_DIR=1
RUN apt-get update && apt-get install -y --no-install-recommends git gcc \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install --prefix=/install -r requirements.txt


# --- runtime ---------------------------------------------------------------- #
FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1
ENV DEBIAN_FRONTEND=noninteractive

# unrar ships in Debian's `non-free` component, which the slim images do not
# enable — without this the build dies on "Unable to locate package unrar".
# Both source layouts are handled so the image keeps building if the base image
# moves between the classic and the deb822 format.
RUN set -eux; \
    if [ -f /etc/apt/sources.list.d/debian.sources ]; then \
        sed -i 's/^Components: main$/Components: main contrib non-free non-free-firmware/' \
            /etc/apt/sources.list.d/debian.sources; \
    else \
        sed -i 's/ main$/ main contrib non-free non-free-firmware/' /etc/apt/sources.list; \
    fi

# ffmpeg probes and splits media; unrar and p7zip open RAR archives (rarfile
# tries them in order).
RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg \
    unrar \
    p7zip-full \
    && rm -rf /var/lib/apt/lists/*

COPY --from=build /install /usr/local

WORKDIR /app
COPY . .

# Nothing is served over HTTP: the bot is a worker that only talks to Telegram,
# so it opens no port. config.ensure_dirs() creates the temp tree at startup.
CMD ["python", "main.py"]
