# What a host of the platform runs the product's code with: Debian 13's own
# Python and libraries, older than those this repository locks. The tests of
# that code run here too (`make test-hosts`).
FROM debian:13@sha256:3cda3ca472ce45507a5109c6a3907093e24d9ae67d55954c9a07a45665dafba2

RUN apt-get update \
    && apt-get install --yes --no-install-recommends \
        python3 \
        python3-aiosmtpd \
        python3-cryptography \
        python3-httpx \
        python3-jinja2 \
        python3-jwt \
        python3-psycopg \
        python3-pydantic \
        python3-pytest \
        python3-starlette \
        python3-uvicorn \
        python3-yaml

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=/product/src:/product
WORKDIR /product
USER nobody
CMD ["python3", "-m", "pytest", "-q", "-p", "no:cacheprovider", \
     "tests/intake", "tests/nominative", "tests/projects", "tests/reidentification", "tests/warehouse", \
     "tests/test_database.py", "tests/test_zones.py"]
