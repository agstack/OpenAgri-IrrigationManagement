ARG SOURCE_REPO=https://github.com/openagri-eu/openagri-irrigationmanagement
FROM python:3.12
LABEL org.opencontainers.image.source=${SOURCE_REPO}

# Set environment variables
ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1

ENV PIP_VERSION_TO_INSTALL="26.3"

# install essential OS libs
RUN apt-get update && \
    apt-get install -y \
    wget \
    unzip \
    git \
    cmake \
    pkg-config \
    build-essential \
    libpq-dev \
    && apt-get clean && \
    rm -rf /var/lib/apt/lists/* && \
    pip install -U pip==${PIP_VERSION_TO_INSTALL} && \
    rm -rf /tmp/pip* /root/.cache

# set working directory to /code
WORKDIR /code

COPY requirements.txt requirements-lock.txt /code/
RUN pip install --no-cache-dir --upgrade -r /code/requirements.txt -c /code/requirements-lock.txt

COPY . /code

COPY entrypoint.sh /usr/local/bin/

RUN chmod +x /usr/local/bin/entrypoint.sh

# The commit this image is built from (the image build passes it); GET /version reports it to the GateKeeper.
# Last, so a new commit doesn't rebuild the layers above.
ARG OPENAGRI_COMMIT=""
ENV OPENAGRI_COMMIT=${OPENAGRI_COMMIT}
