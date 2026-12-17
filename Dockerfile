FROM python:3.11-slim
WORKDIR /app
COPY requirements.txt .
# Keep scientific Python layers small enough for registry uploads.
RUN pip install --no-cache-dir 'numpy<3'
RUN pip install --no-cache-dir 'pandas<3'
RUN pip install --no-cache-dir "$(grep '^Django' requirements.txt)"
RUN pip install --no-cache-dir "$(grep '^Authlib' requirements.txt)"
RUN pip install --no-cache-dir -r requirements.txt
COPY manage.py .
COPY tracker tracker
# Docker initializes a new named volume with the mount point's ownership.
RUN chmod -R a+rX /app && install -d -m 0700 -o 10001 -g 10001 /data
ENV JOB_SEARCH_DATA=/data PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
USER 10001:10001
EXPOSE 8731
CMD ["sh", "-ec", "umask 077; python manage.py migrate --noinput && python manage.py collectstatic --noinput && exec waitress-serve --listen=0.0.0.0:8731 tracker.wsgi:application"]
